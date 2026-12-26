"""Optional LSP semantic layer (multilspy).

The existing regex/AST ``code_graph`` stays the fast default. This module adds
semantic queries through multilspy:

- definition / references
- document symbols
- workspace symbols

Language servers are spawned as child processes, so this layer is **disabled by
default**. With ``ORCSY_RUNNER_SOCKET`` configured (Docker Compose default), the
App only proxies queries to ``orcsy-runner``; servers start inside the Runner
container with only ``/projects`` mounted and never see ``/data``. Without a
Runner, the local App process starts the server (trusted local use only).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # avoid config -> transaction -> git_ops -> tools -> lsp cycle
    pass

try:  # optional at import time: tests/containers may not install it
    from multilspy import SyncLanguageServer
    from multilspy.multilspy_config import MultilspyConfig
    from multilspy.multilspy_logger import MultilspyLogger
except Exception:  # noqa: BLE001
    SyncLanguageServer = None  # type: ignore[assignment]
    MultilspyConfig = None  # type: ignore[assignment]
    MultilspyLogger = None  # type: ignore[assignment]


_LANG_BY_SUFFIX = {
    ".py": "python", ".pyi": "python",
    ".ts": "typescript", ".tsx": "typescript",
    ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript",
    ".go": "go", ".rs": "rust", ".java": "java", ".cs": "csharp",
    ".c": "cpp", ".h": "cpp", ".cc": "cpp", ".cpp": "cpp",
    ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp", ".hxx": "cpp",
    ".php": "php", ".rb": "ruby", ".kt": "kotlin", ".kts": "kotlin",
    ".dart": "dart", ".ex": "elixir", ".exs": "elixir",
}

_SYMBOL_KINDS = {
    1: "file", 2: "module", 3: "namespace", 4: "package", 5: "class",
    6: "method", 7: "property", 8: "field", 9: "constructor", 10: "enum",
    11: "interface", 12: "function", 13: "variable", 14: "constant",
    15: "string", 16: "number", 17: "boolean", 18: "array", 19: "object",
    20: "key", 21: "null", 22: "enum_member", 23: "struct", 24: "event",
    25: "operator", 26: "type_parameter",
}

_CONFIG: Any = None
_LOCK = threading.Lock()

# ---- 运行时版本矩阵（SEC-05 收尾）-----------------------------------------
#
# 每种语言需要哪个 language server、依赖什么运行时、怎么探测版本、缺失时怎么
# 装。server 名取自 multilspy 各 language_servers 实现实际启动的二进制，避免凭
# 记忆写错；`runtimes` 是启动前置条件（缺任一即不可用）。
LSP_RUNTIME_MATRIX: dict[str, dict[str, Any]] = {
    "python": {
        "server": "jedi-language-server",
        "runtimes": [],
        "hint": "multilspy 自带 jedi-language-server 依赖，装了 multilspy 即可用",
    },
    "typescript": {
        "server": "typescript-language-server",
        "runtimes": ["node", "npm"],
        "hint": "需 Node.js；multilspy 首次启动会用 npm 把 typescript-language-server 装进自身 node_modules",
    },
    "javascript": {
        "server": "typescript-language-server",
        "runtimes": ["node", "npm"],
        "hint": "与 typescript 共用 typescript-language-server，需 Node.js",
    },
    "go": {
        "server": "gopls",
        "runtimes": ["go"],
        "hint": "需 Go 工具链并安装 gopls（go install golang.org/x/tools/gopls@latest）",
    },
    "rust": {
        "server": "rust-analyzer",
        "runtimes": [],
        "hint": "需 rust-analyzer 可执行文件在 PATH（rustup component add rust-analyzer）",
    },
    "java": {
        "server": "java",
        "runtimes": ["java"],
        "hint": "multilspy 用 Eclipse JDT LS，需 JDK（java 在 PATH）",
    },
    "csharp": {
        "server": "dotnet",
        "runtimes": ["dotnet"],
        "hint": "multilspy 用 OmniSharp，需 .NET SDK（dotnet 在 PATH）",
    },
    "cpp": {
        "server": "clangd",
        "runtimes": [],
        "hint": "需 clangd 在 PATH（LLVM/Clang 工具链）",
    },
    "php": {
        "server": "intelephense",
        "runtimes": ["node"],
        "hint": "需 Node.js 与 intelephense（npm i -g intelephense）",
    },
    "ruby": {
        "server": "solargraph",
        "runtimes": ["ruby"],
        "hint": "需 Ruby 与 solargraph（gem install solargraph）",
    },
    "kotlin": {
        "server": "java",
        "runtimes": ["java"],
        "hint": "multilspy 用 kotlin-language-server，需 JDK（java 在 PATH）",
    },
    "dart": {
        "server": "dart",
        "runtimes": ["dart"],
        "hint": "需 Dart SDK（dart 在 PATH）",
    },
    "elixir": {
        "server": "elixir-ls",
        "runtimes": [],
        "hint": "需 elixir-ls 可执行文件在 PATH",
    },
}

_VERSION_RE = re.compile(r"(\d+(?:\.\d+){1,3})")


def _probe_version(binary: str, timeout: float = 3.0) -> str:
    """跑版本子命令抓版本号；探测失败返回空串（绝不抛异常）。

    参数形式各工具不一（``--version`` / ``version`` / ``-version`` / ``-v``），
    只有**退出码 0** 的输出才采信——否则会把 "unknown flag" 之类的报错当版本。
    """
    if not shutil.which(binary):
        return ""
    for args in (["--version"], ["version"], ["-version"], ["-v"]):
        try:
            proc = subprocess.run([binary, *args], capture_output=True,
                                  timeout=timeout, check=False)
        except (OSError, subprocess.SubprocessError):
            return ""
        if proc.returncode != 0:
            continue  # 该形式不被支持（报错不是版本），换下一种
        text = (proc.stdout or b"").decode("utf-8", "replace") + \
               (proc.stderr or b"").decode("utf-8", "replace")
        m = _VERSION_RE.search(text)
        if m:
            return m.group(1)
        if text.strip():
            return text.strip().splitlines()[0][:40]
    return ""


def lsp_runtime_matrix(languages: list[str] | None = None) -> list[dict[str, Any]]:
    """逐语言检测 language server / 运行时是否就绪与版本（只读探测）。

    不启动任何 server、不改环境；版本探测走 ``<bin> --version``（3s 超时）。
    返回每语言一条：available / server / server_version / runtimes（逐个
    是否在 PATH + 版本）/ missing（缺失项）/ hint（安装指引）。
    """
    keys = list(languages) if languages else list(LSP_RUNTIME_MATRIX)
    out: list[dict[str, Any]] = []
    probe_cache: dict[str, str] = {}
    for lang in keys:
        spec = LSP_RUNTIME_MATRIX.get(lang)
        if spec is None:
            out.append({"language": lang, "available": False,
                        "server": "", "server_version": "",
                        "runtimes": [], "missing": ["unsupported"],
                        "hint": f"multilspy 不支持语言 {lang}"})
            continue
        server = str(spec["server"])
        missing: list[str] = []
        runtimes: list[dict[str, Any]] = []
        for rt in spec.get("runtimes") or []:
            found = shutil.which(rt) is not None
            if rt not in probe_cache:
                probe_cache[rt] = _probe_version(rt)
            runtimes.append({"name": rt, "found": found,
                             "version": probe_cache[rt] if found else ""})
            if not found:
                missing.append(rt)
        if shutil.which(server) is None and server not in missing:
            missing.append(server)
        if server not in probe_cache:
            probe_cache[server] = _probe_version(server)
        out.append({
            "language": lang,
            "available": not missing,
            "server": server,
            "server_version": probe_cache.get(server, "") if not missing else "",
            "runtimes": runtimes,
            "missing": missing,
            "hint": str(spec.get("hint") or ""),
        })
    return out


def format_runtime_matrix(rows: list[dict[str, Any]]) -> str:
    """矩阵转可读文本（诊断输出 / Agent 提示用）。"""
    if not rows:
        return "LSP 运行时矩阵为空。"
    lines = ["LSP 运行时矩阵："]
    for row in rows:
        mark = "✅" if row.get("available") else "❌"
        ver = row.get("server_version") or ""
        rt = "、".join(
            f"{r['name']}{(' ' + r['version']) if r.get('version') else ''}"
            for r in row.get("runtimes") or []) or "无"
        line = (f"- {mark} {row['language']}：server={row.get('server')}"
                f"{(' ' + ver) if ver else ''}；运行时={rt}")
        if not row.get("available"):
            line += f"；缺失={'、'.join(row.get('missing') or [])}"
            if row.get("hint"):
                line += f"（{row['hint']}）"
        lines.append(line)
    return "\n".join(lines)


def configure_lsp(cfg: Any = None) -> None:
    global _CONFIG
    if cfg is None:
        from orcsy.config import LspConfig
        cfg = LspConfig()
    with _LOCK:
        _CONFIG = cfg


def get_lsp_config() -> Any:
    global _CONFIG
    if _CONFIG is None:
        from orcsy.config import LspConfig
        _CONFIG = LspConfig()
    return _CONFIG


class LspError(RuntimeError):
    pass


def language_for_path(path: str | Path) -> str | None:
    return _LANG_BY_SUFFIX.get(Path(path).suffix.lower())


def _field(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _line_col(loc: Any) -> tuple[int, int]:
    rng = _field(loc, "range", {}) or {}
    start = _field(rng, "start", {}) or {}
    return int(_field(start, "line", 0) or 0) + 1, int(
        _field(start, "character", 0) or 0) + 1


class LspSession:
    """One lazily-started multilspy server per language for a project root."""

    def __init__(self, root: Path | str, cfg: Any = None,
                 *, use_runner: bool = True) -> None:
        self.root = Path(root).resolve()
        self.cfg = cfg or get_lsp_config()
        self._servers: dict[str, tuple[Any, Any]] = {}
        self._lock = threading.Lock()
        self._runner = None
        if use_runner:
            try:
                from orcsy.runtime.runner import get_runner
                self._runner = get_runner()
            except Exception:  # noqa: BLE001 — 本地模式
                self._runner = None

    def _allowed(self, language: str | None) -> str:
        if not self.cfg.enabled:
            raise LspError("LSP 未启用（config.yaml lsp.enabled=false）")
        if SyncLanguageServer is None:
            raise LspError("multilspy 未安装；请重新安装或检查镜像依赖")
        if not language:
            raise LspError("无法从文件后缀识别 LSP 语言")
        if self.cfg.languages and language not in self.cfg.languages:
            raise LspError(
                f"LSP 未启用于语言 {language}（lsp.languages={self.cfg.languages}）")
        return language

    def _runner_call(self, method: str, **kwargs: Any) -> Any:
        if self._runner is None:
            return None
        from orcsy.runtime.runner import RunnerError, RunnerUnavailable
        try:
            return self._runner.lsp(root=self.root, method=method,
                                    timeout=int(self.cfg.timeout_seconds or 20),
                                    **kwargs)
        except RunnerUnavailable as e:
            raise LspError(f"Runner 不可用，LSP 查询未执行：{e}") from e
        except RunnerError as e:
            raise LspError(f"Runner LSP 查询失败：{e}") from e

    def _server(self, language: str) -> Any:
        language = self._allowed(language)
        with self._lock:
            existing = self._servers.get(language)
            if existing is not None:
                return existing[0]
            try:
                # jedi-language-server / language servers installed in the venv
                # are not always on PATH when launched from the packaged app.
                scripts = str(Path(sys.executable).parent)
                if scripts and scripts not in os.environ.get("PATH", "").split(os.pathsep):
                    os.environ["PATH"] = scripts + os.pathsep + os.environ.get("PATH", "")
                config = MultilspyConfig.from_dict({"code_language": language})
                logger = MultilspyLogger()
                server = SyncLanguageServer.create(
                    config, logger, str(self.root),
                    timeout=int(self.cfg.timeout_seconds or 20))
                ctx = server.start_server()
                ctx.__enter__()
            except Exception as e:  # noqa: BLE001 — server/runtime missing
                # 启动失败时带上矩阵检测结果：缺哪个二进制/运行时、怎么装
                detail = ""
                try:
                    rows = lsp_runtime_matrix([language])
                except Exception:  # noqa: BLE001 — 诊断旁路
                    rows = []
                if rows and not rows[0].get("available"):
                    detail = (f"；矩阵检测缺失：{'、'.join(rows[0].get('missing') or [])}"
                              f"（{rows[0].get('hint')}）")
                raise LspError(
                    f"LSP {language} 启动失败（{type(e).__name__}: {e}）{detail}；"
                    "请确认对应 language server 已安装并在 PATH 中") from e
            self._servers[language] = (server, ctx)
            return server

    def _language(self, path: str, language: str | None = None) -> str:
        lang = str(language or "").strip().lower() or language_for_path(path)
        return self._allowed(lang)

    @staticmethod
    def _rel(path: str, root: Path) -> str:
        p = Path(path)
        if p.is_absolute():
            try:
                p = p.resolve().relative_to(root)
            except ValueError as e:
                raise LspError(f"路径越出项目根：{path}") from e
        return p.as_posix()

    def definition(self, path: str, line: int, column: int,
                   language: str | None = None) -> list[dict]:
        lang = self._language(path, language)
        proxied = self._runner_call(
            "definition", path=self._rel(path, self.root), line=max(1, line),
            column=max(1, column), language=lang)
        if proxied is not None:
            return list(proxied)
        server = self._server(lang)
        try:
            return [_loc_dict(x) for x in
                    server.request_definition(self._rel(path, self.root),
                                              max(0, line - 1), max(0, column - 1))]
        except Exception as e:  # noqa: BLE001
            raise LspError(f"LSP definition 查询失败：{e}") from e

    def references(self, path: str, line: int, column: int,
                   language: str | None = None) -> list[dict]:
        lang = self._language(path, language)
        proxied = self._runner_call(
            "references", path=self._rel(path, self.root), line=max(1, line),
            column=max(1, column), language=lang)
        if proxied is not None:
            return list(proxied)
        server = self._server(lang)
        try:
            return [_loc_dict(x) for x in
                    server.request_references(self._rel(path, self.root),
                                              max(0, line - 1), max(0, column - 1))]
        except Exception as e:  # noqa: BLE001
            raise LspError(f"LSP references 查询失败：{e}") from e

    def document_symbols(self, path: str,
                         language: str | None = None) -> list[dict]:
        lang = self._language(path, language)
        rel = self._rel(path, self.root)
        proxied = self._runner_call(
            "document_symbols", path=rel, language=lang)
        if proxied is not None:
            return list(proxied)
        server = self._server(lang)
        try:
            symbols, _ = server.request_document_symbols(rel)
            return _symbol_dicts(symbols, default_path=rel)
        except Exception as e:  # noqa: BLE001
            raise LspError(f"LSP document_symbols 查询失败：{e}") from e

    def workspace_symbols(self, query: str,
                          language: str | None = None) -> list[dict]:
        lang = str(language or "").strip().lower()
        if not lang:
            lang = (self.cfg.languages or ["python"])[0]
        _ = self._allowed(lang)
        proxied = self._runner_call(
            "workspace_symbols", query=query, language=lang)
        if proxied is not None:
            return list(proxied)
        server = self._server(lang)
        try:
            return _symbol_dicts(server.request_workspace_symbol(query) or [],
                                 root=self.root)
        except Exception as e:  # noqa: BLE001
            raise LspError(f"LSP workspace_symbols 查询失败：{e}") from e

    def close(self) -> None:
        if self._runner is not None:
            try:
                self._runner.lsp(root=self.root, method="close",
                                 timeout=int(self.cfg.timeout_seconds or 20))
            except Exception:  # noqa: BLE001 — 收尾旁路
                pass
        with self._lock:
            for _, ctx in self._servers.values():
                try:
                    ctx.__exit__(None, None, None)
                except Exception:  # noqa: BLE001
                    pass
            self._servers.clear()


def _uri_path(uri: str, root: Path | None = None) -> str:
    raw = str(uri or "")
    if raw.startswith("file://"):
        from urllib.parse import unquote, urlparse
        raw = unquote(urlparse(raw).path)
        if len(raw) > 2 and raw[0] == "/" and raw[2] == ":":
            raw = raw[1:]  # /C:/...
    if root is not None:
        try:
            raw = str(Path(raw).resolve().relative_to(root))
        except (OSError, ValueError):
            pass
    return raw.replace("\\", "/")


def _loc_dict(loc: Any) -> dict:
    line, col = _line_col(loc)
    path = (_field(loc, "relativePath", "") or _field(loc, "absolutePath", "")
            or _field(loc, "uri", ""))
    return {"path": _uri_path(str(path)), "line": line, "column": col}


def _symbol_dicts(symbols: list[Any], *, default_path: str = "",
                  root: Path | None = None) -> list[dict]:
    out: list[dict] = []

    def walk(items: list[Any], depth: int = 0) -> None:
        for sym in items or []:
            if len(out) >= 500:
                return
            location = _field(sym, "location", None)
            if location is not None:
                line, col = _line_col(location)
                path = _loc_dict(location)["path"]
            else:
                line, col = _line_col(sym)
                path = default_path
            if root is not None and path:
                path = _uri_path(path, root)
            name = str(_field(sym, "name", "") or "")
            kind = _SYMBOL_KINDS.get(int(_field(sym, "kind", 0) or 0), "symbol")
            out.append({
                "name": name, "kind": kind, "path": path,
                "line": line, "column": col, "depth": depth,
                "detail": str(_field(sym, "detail", "") or "")[:200],
            })
            children = _field(sym, "children", None)
            if isinstance(children, list):
                walk(children, depth + 1)

    walk(symbols)
    return out


def format_locations(locations: list[dict], *, limit: int = 100) -> str:
    if not locations:
        return "LSP 未找到结果。"
    lines = [f"LSP 结果（{len(locations)} 处）："]
    for loc in locations[:max(1, limit)]:
        lines.append(f"- {loc.get('path')}:{loc.get('line')}:{loc.get('column')}")
    return "\n".join(lines)


def format_symbols(symbols: list[dict], *, limit: int = 100) -> str:
    if not symbols:
        return "LSP 未找到符号。"
    lines = [f"LSP 符号（{len(symbols)} 个）："]
    for sym in symbols[:max(1, limit)]:
        indent = "  " * int(sym.get("depth") or 0)
        detail = f"  {sym['detail']}" if sym.get("detail") else ""
        lines.append(f"- {indent}{sym.get('kind')} {sym.get('name')}"
                     f" @ {sym.get('path')}:{sym.get('line')}:{sym.get('column')}"
                     f"{detail}")
    return "\n".join(lines)
