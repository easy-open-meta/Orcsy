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
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # avoid config -> transaction -> git_ops -> tools -> lsp cycle
    from .config import LspConfig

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


def configure_lsp(cfg: Any = None) -> None:
    global _CONFIG
    if cfg is None:
        from .config import LspConfig
        cfg = LspConfig()
    with _LOCK:
        _CONFIG = cfg


def get_lsp_config() -> Any:
    global _CONFIG
    if _CONFIG is None:
        from .config import LspConfig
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
                from .runner import get_runner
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
        from .runner import RunnerError, RunnerUnavailable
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
                raise LspError(
                    f"LSP {language} 启动失败（{type(e).__name__}: {e}）；"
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
