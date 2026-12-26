"""代码图谱（CTX-01）：文件/符号/导入依赖索引，供 Agent 搜索前锁定候选范围。

支持 Python（AST）与 JS/TS/Vue、Go、Rust、C#、Java/Kotlin（正则 + 轻量作用域）
的符号抽取；所有代码文件都进路径与导入索引。索引带文件数/大小上限，失败自动
降级为「仅路径索引」，不阻断任务。

v2（2026-12-06）新增：
- 多语言符号 + 类/结构体/impl 作用域（``CodeSymbol.scope``）；
- 本地导入依赖图（``CodeGraph.edges`` / ``dependencies`` / ``dependents``）；
- 可选的磁盘增量缓存（按文件 mtime/size 复用未变文件）；
- ``code_map`` 支持 imports / dependents 查询。

设计见 docs/design-code-graph.md。目标不是完整 LSP/调用图，而是用低成本索引
减少「全仓 grep → 逐个 read_file」的盲目探索：先查符号/路径/依赖，再只读命中文件。
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
from pathlib import Path

from orcsy.code_graph.langs import _c_cpp_symbols as _c_cpp_symbols
from orcsy.code_graph.langs import _c_imports as _c_imports
from orcsy.code_graph.langs import _cs_imports as _cs_imports
from orcsy.code_graph.langs import _cs_symbols as _cs_symbols
from orcsy.code_graph.langs import _dart_imports as _dart_imports
from orcsy.code_graph.langs import _dart_symbols as _dart_symbols
from orcsy.code_graph.langs import _elixir_imports as _elixir_imports
from orcsy.code_graph.langs import _elixir_symbols as _elixir_symbols
from orcsy.code_graph.langs import _fs_imports as _fs_imports
from orcsy.code_graph.langs import _fs_symbols as _fs_symbols
from orcsy.code_graph.langs import _go_imports as _go_imports
from orcsy.code_graph.langs import _go_symbols as _go_symbols
from orcsy.code_graph.langs import _groovy_imports as _groovy_imports
from orcsy.code_graph.langs import _groovy_symbols as _groovy_symbols
from orcsy.code_graph.langs import _imports_for as _imports_for
from orcsy.code_graph.langs import _js_imports as _js_imports
from orcsy.code_graph.langs import _js_symbols as _js_symbols
from orcsy.code_graph.langs import _jvm_imports as _jvm_imports
from orcsy.code_graph.langs import _jvm_symbols as _jvm_symbols
from orcsy.code_graph.langs import _kotlin_symbols as _kotlin_symbols
from orcsy.code_graph.langs import _lang_of as _lang_of
from orcsy.code_graph.langs import _lua_imports as _lua_imports
from orcsy.code_graph.langs import _lua_symbols as _lua_symbols
from orcsy.code_graph.langs import _objective_c_symbols as _objective_c_symbols
from orcsy.code_graph.langs import _perl_imports as _perl_imports
from orcsy.code_graph.langs import _perl_symbols as _perl_symbols
from orcsy.code_graph.langs import _php_imports as _php_imports
from orcsy.code_graph.langs import _php_symbols as _php_symbols
from orcsy.code_graph.langs import _py_imports as _py_imports
from orcsy.code_graph.langs import _py_symbols as _py_symbols
from orcsy.code_graph.langs import _r_imports as _r_imports
from orcsy.code_graph.langs import _r_symbols as _r_symbols
from orcsy.code_graph.langs import _ruby_imports as _ruby_imports
from orcsy.code_graph.langs import _ruby_symbols as _ruby_symbols
from orcsy.code_graph.langs import _rust_imports as _rust_imports
from orcsy.code_graph.langs import _rust_symbols as _rust_symbols
from orcsy.code_graph.langs import _scala_imports as _scala_imports
from orcsy.code_graph.langs import _scala_symbols as _scala_symbols
from orcsy.code_graph.langs import _scoped_symbols as _scoped_symbols
from orcsy.code_graph.langs import _swift_imports as _swift_imports
from orcsy.code_graph.langs import _swift_symbols as _swift_symbols
from orcsy.code_graph.langs import _symbols_for as _symbols_for
from orcsy.code_graph.model import _C_CPP_FUNC_RE as _C_CPP_FUNC_RE
from orcsy.code_graph.model import _C_CPP_NAMESPACE_RE as _C_CPP_NAMESPACE_RE
from orcsy.code_graph.model import _C_CPP_SUFFIXES as _C_CPP_SUFFIXES
from orcsy.code_graph.model import _C_CPP_TYPE_RE as _C_CPP_TYPE_RE
from orcsy.code_graph.model import _C_INCLUDE_RE as _C_INCLUDE_RE
from orcsy.code_graph.model import _CODE_SUFFIXES as _CODE_SUFFIXES
from orcsy.code_graph.model import _CS_METHOD_RE as _CS_METHOD_RE
from orcsy.code_graph.model import _CS_SUFFIXES as _CS_SUFFIXES
from orcsy.code_graph.model import _CS_TYPE_RE as _CS_TYPE_RE
from orcsy.code_graph.model import _CS_USING_RE as _CS_USING_RE
from orcsy.code_graph.model import _DART_FUNC_RE as _DART_FUNC_RE
from orcsy.code_graph.model import _DART_IMPORT_RE as _DART_IMPORT_RE
from orcsy.code_graph.model import _DART_SUFFIXES as _DART_SUFFIXES
from orcsy.code_graph.model import _DART_TYPE_RE as _DART_TYPE_RE
from orcsy.code_graph.model import _ELIXIR_DEF_RE as _ELIXIR_DEF_RE
from orcsy.code_graph.model import _ELIXIR_IMPORT_RE as _ELIXIR_IMPORT_RE
from orcsy.code_graph.model import _ELIXIR_MODULE_RE as _ELIXIR_MODULE_RE
from orcsy.code_graph.model import _ELIXIR_SUFFIXES as _ELIXIR_SUFFIXES
from orcsy.code_graph.model import _FS_LET_RE as _FS_LET_RE
from orcsy.code_graph.model import _FS_OPEN_RE as _FS_OPEN_RE
from orcsy.code_graph.model import _FS_SUFFIXES as _FS_SUFFIXES
from orcsy.code_graph.model import _FS_TYPE_RE as _FS_TYPE_RE
from orcsy.code_graph.model import _GO_FUNC_RE as _GO_FUNC_RE
from orcsy.code_graph.model import _GO_IMPORT_LINE_RE as _GO_IMPORT_LINE_RE
from orcsy.code_graph.model import _GO_SUFFIXES as _GO_SUFFIXES
from orcsy.code_graph.model import _GO_TYPE_RE as _GO_TYPE_RE
from orcsy.code_graph.model import _GROOVY_IMPORT_RE as _GROOVY_IMPORT_RE
from orcsy.code_graph.model import _GROOVY_SUFFIXES as _GROOVY_SUFFIXES
from orcsy.code_graph.model import _JS_ARROW_RE as _JS_ARROW_RE
from orcsy.code_graph.model import _JS_CLASS_RE as _JS_CLASS_RE
from orcsy.code_graph.model import _JS_FUNC_RE as _JS_FUNC_RE
from orcsy.code_graph.model import _JS_IMPORT_RE as _JS_IMPORT_RE
from orcsy.code_graph.model import _JS_METHOD_RE as _JS_METHOD_RE
from orcsy.code_graph.model import _JS_SUFFIXES as _JS_SUFFIXES
from orcsy.code_graph.model import _JVM_IMPORT_RE as _JVM_IMPORT_RE
from orcsy.code_graph.model import _JVM_METHOD_RE as _JVM_METHOD_RE
from orcsy.code_graph.model import _JVM_SUFFIXES as _JVM_SUFFIXES
from orcsy.code_graph.model import _JVM_TYPE_RE as _JVM_TYPE_RE
from orcsy.code_graph.model import _KOTLIN_FUN_RE as _KOTLIN_FUN_RE
from orcsy.code_graph.model import _KOTLIN_TYPE_RE as _KOTLIN_TYPE_RE
from orcsy.code_graph.model import _LUA_FUNC_RE as _LUA_FUNC_RE
from orcsy.code_graph.model import _LUA_REQUIRE_RE as _LUA_REQUIRE_RE
from orcsy.code_graph.model import _LUA_SUFFIXES as _LUA_SUFFIXES
from orcsy.code_graph.model import _METHOD_KEYWORDS as _METHOD_KEYWORDS
from orcsy.code_graph.model import _OBJC_METHOD_RE as _OBJC_METHOD_RE
from orcsy.code_graph.model import _OBJC_TYPE_RE as _OBJC_TYPE_RE
from orcsy.code_graph.model import _PERL_SUB_RE as _PERL_SUB_RE
from orcsy.code_graph.model import _PERL_SUFFIXES as _PERL_SUFFIXES
from orcsy.code_graph.model import _PERL_USE_RE as _PERL_USE_RE
from orcsy.code_graph.model import _PHP_FUNC_RE as _PHP_FUNC_RE
from orcsy.code_graph.model import _PHP_REQUIRE_RE as _PHP_REQUIRE_RE
from orcsy.code_graph.model import _PHP_SUFFIXES as _PHP_SUFFIXES
from orcsy.code_graph.model import _PHP_TYPE_RE as _PHP_TYPE_RE
from orcsy.code_graph.model import _PHP_USE_RE as _PHP_USE_RE
from orcsy.code_graph.model import _PY_SUFFIXES as _PY_SUFFIXES
from orcsy.code_graph.model import _R_FUNC_RE as _R_FUNC_RE
from orcsy.code_graph.model import _R_SOURCE_RE as _R_SOURCE_RE
from orcsy.code_graph.model import _R_SUFFIXES as _R_SUFFIXES
from orcsy.code_graph.model import _RS_FN_RE as _RS_FN_RE
from orcsy.code_graph.model import _RS_IMPL_RE as _RS_IMPL_RE
from orcsy.code_graph.model import _RS_IMPORT_RE as _RS_IMPORT_RE
from orcsy.code_graph.model import _RS_MOD_RE as _RS_MOD_RE
from orcsy.code_graph.model import _RS_SUFFIXES as _RS_SUFFIXES
from orcsy.code_graph.model import _RS_TYPE_RE as _RS_TYPE_RE
from orcsy.code_graph.model import _RUBY_DEF_RE as _RUBY_DEF_RE
from orcsy.code_graph.model import _RUBY_REQUIRE_RE as _RUBY_REQUIRE_RE
from orcsy.code_graph.model import _RUBY_SUFFIXES as _RUBY_SUFFIXES
from orcsy.code_graph.model import _RUBY_TYPE_RE as _RUBY_TYPE_RE
from orcsy.code_graph.model import _SCALA_DEF_RE as _SCALA_DEF_RE
from orcsy.code_graph.model import _SCALA_IMPORT_RE as _SCALA_IMPORT_RE
from orcsy.code_graph.model import _SCALA_SUFFIXES as _SCALA_SUFFIXES
from orcsy.code_graph.model import _SCALA_TYPE_RE as _SCALA_TYPE_RE
from orcsy.code_graph.model import _SKIP_DIRS as _SKIP_DIRS
from orcsy.code_graph.model import _SWIFT_FUNC_RE as _SWIFT_FUNC_RE
from orcsy.code_graph.model import _SWIFT_IMPORT_RE as _SWIFT_IMPORT_RE
from orcsy.code_graph.model import _SWIFT_SUFFIXES as _SWIFT_SUFFIXES
from orcsy.code_graph.model import _SWIFT_TYPE_RE as _SWIFT_TYPE_RE
from orcsy.code_graph.model import _TEXT_SUFFIXES as _TEXT_SUFFIXES
from orcsy.code_graph.model import CACHE_VERSION as CACHE_VERSION
from orcsy.code_graph.model import MAX_FILE_KB_DEFAULT as MAX_FILE_KB_DEFAULT
from orcsy.code_graph.model import MAX_FILES_DEFAULT as MAX_FILES_DEFAULT
from orcsy.code_graph.model import MAX_QUERY_LIMIT as MAX_QUERY_LIMIT
from orcsy.code_graph.model import MAX_SYMBOLS_PER_FILE as MAX_SYMBOLS_PER_FILE
from orcsy.code_graph.model import CodeFile as CodeFile
from orcsy.code_graph.model import CodeGraph as CodeGraph
from orcsy.code_graph.model import CodeSymbol as CodeSymbol
from orcsy.code_graph.model import _depth_delta as _depth_delta
from orcsy.code_graph.model import _looks_binary as _looks_binary
from orcsy.code_graph.model import _norm_rel as _norm_rel


def _candidate_paths(rel: str, suffixes: tuple[str, ...]) -> list[str]:
    base = _norm_rel(rel)
    out = [base]
    for suffix in suffixes:
        out.append(base + suffix)
        out.append(posixpath.join(base, "index" + suffix))
    return out
def _resolve_import_targets(src: CodeFile, spec: str,
                            by_path: dict[str, CodeFile],
                            dir_files: dict[str, list[str]]) -> list[str]:
    raw = str(spec or "").strip()
    if not raw:
        return []
    lang = src.lang
    src_dir = posixpath.dirname(src.path)
    candidates: list[str] = []
    if lang in ("javascript", "typescript", "vue"):
        if not raw.startswith("."):
            return []
        base = posixpath.normpath(posixpath.join(src_dir, raw))
        candidates = _candidate_paths(base, (".ts", ".tsx", ".js", ".jsx", ".mjs",
                                             ".cjs", ".vue", ".json"))
    elif lang == "python":
        if raw.startswith("."):
            dots = len(raw) - len(raw.lstrip("."))
            rest = raw.lstrip(".").replace(".", "/")
            base_dir = src_dir
            for _ in range(max(0, dots - 1)):
                base_dir = posixpath.dirname(base_dir)
            base = posixpath.normpath(posixpath.join(base_dir, rest)) if rest else base_dir
        else:
            base = raw.replace(".", "/")
        candidates = _candidate_paths(base, (".py", ".pyi"))
    elif lang == "go":
        rel = raw.replace("\\", "/")
        candidates = [rel + ".go", rel + "/index.go"]
        for path in by_path:
            if path == rel or path.endswith("/" + rel):
                candidates.append(path)
            elif path.startswith(rel.rstrip("/") + "/"):
                candidates.append(path)
        # Go import 路径通常是模块前缀 + 包目录；按目录尾段匹配本地包
        for folder, paths in dir_files.items():
            if (folder == rel or folder.endswith("/" + rel)
                    or rel.endswith("/" + folder)
                    or rel.endswith("/" + folder.rsplit("/", 1)[-1])):
                candidates.extend(paths)
    elif lang == "rust":
        rel = raw.replace("crate::", "").replace("self::", "").replace("super::", "")
        rel = rel.replace("::", "/")
        if raw.startswith("mod::"):
            name = raw.split("::", 1)[1]
            base = posixpath.join(src_dir, name)
            candidates = [base + ".rs", posixpath.join(base, "mod.rs")]
        else:
            candidates = _candidate_paths(posixpath.join("src", rel), (".rs",))
            candidates += _candidate_paths(posixpath.join(src_dir, rel), (".rs",))
            candidates.append(posixpath.join("src", rel, "mod.rs"))
    elif lang in ("c", "cpp", "objective-c"):
        if raw.startswith("<"):
            return []
        base = posixpath.normpath(posixpath.join(src_dir, raw))
        candidates = _candidate_paths(base, (".h", ".hpp", ".hh", ".hxx", ".c",
                                             ".cc", ".cpp", ".cxx"))
        candidates += [p for p in by_path if p.endswith("/" + _norm_rel(raw))]
    elif lang == "php":
        rel = raw.replace("\\", "/").replace(".", "/")
        candidates = _candidate_paths(rel, (".php", ".phtml"))
        candidates += [p for p in by_path if p.endswith("/" + _norm_rel(raw))]
    elif lang == "ruby":
        rel = raw.replace(".", "/")
        candidates = _candidate_paths(rel, (".rb",))
        candidates += _candidate_paths(posixpath.join(src_dir, rel), (".rb",))
    elif lang == "dart":
        rel = raw.replace("package:", "").replace(":", "/")
        candidates = _candidate_paths(rel, (".dart",))
        candidates += _candidate_paths(posixpath.join(src_dir, rel), (".dart",))
    elif lang == "lua":
        rel = raw.replace(".", "/")
        candidates = _candidate_paths(rel, (".lua",))
        candidates += _candidate_paths(posixpath.join(src_dir, rel), (".lua",))
    elif lang == "perl":
        rel = raw.replace("::", "/")
        candidates = _candidate_paths(rel, (".pm", ".pl"))
    elif lang in ("swift", "scala", "fsharp", "elixir", "groovy"):
        rel = raw.replace(".", "/").replace("::", "/")
        suffixes = {"swift": (".swift",), "scala": (".scala",),
                    "fsharp": (".fs",), "elixir": (".ex", ".exs"),
                    "groovy": (".groovy",)}[lang]
        candidates = _candidate_paths(rel, suffixes)
        tail = rel.rsplit("/", 1)[-1]
        candidates += [p for p in by_path
                       if p.endswith("/" + tail + suffixes[0])]
    elif lang == "r":
        base = posixpath.normpath(posixpath.join(src_dir, raw))
        candidates = [base, base + ".R", base + ".r"]
    elif lang == "csharp":
        rel = raw.replace(".", "/")
        candidates = [rel + ".cs"]
        for path in by_path:
            if path.endswith("/" + rel + ".cs") or path == rel + ".cs":
                candidates.append(path)
        # namespace 尾段（如 Demo.Services → Services.cs / 目录）做保守匹配
        tail = rel.rsplit("/", 1)[-1]
        for path in by_path:
            if path.endswith("/" + tail + ".cs"):
                candidates.append(path)
    elif lang in ("java", "kotlin"):
        rel = raw.replace(".", "/")
        candidates = _candidate_paths(rel, (".java", ".kt"))
        for path in by_path:
            if path.endswith("/" + rel + ".java") or path.endswith("/" + rel + ".kt"):
                candidates.append(path)
            # 测试/扁平布局：按类名尾段兜底
            if path.endswith("/" + rel.rsplit("/", 1)[-1] + ".java") or \
                    path.endswith("/" + rel.rsplit("/", 1)[-1] + ".kt"):
                candidates.append(path)
    else:
        return []

    found: list[str] = []
    for cand in candidates:
        cand = _norm_rel(cand)
        if cand in by_path:
            found.append(cand)
            continue
        if cand in dir_files:
            found.extend(dir_files[cand])
    # 去重保序
    return list(dict.fromkeys(found))
def _build_edges(files: list[CodeFile]) -> list[dict]:
    by_path = {f.path: f for f in files}
    dir_files: dict[str, list[str]] = {}
    for f in files:
        parent = posixpath.dirname(f.path)
        while parent:
            dir_files.setdefault(parent, []).append(f.path)
            parent = posixpath.dirname(parent)
    edges: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for f in files:
        for spec in f.imports:
            for target in _resolve_import_targets(f, spec, by_path, dir_files):
                if target == f.path:
                    continue
                key = (f.path, target, spec)
                if key in seen:
                    continue
                seen.add(key)
                edges.append({"from": f.path, "to": target, "spec": spec})
    edges.sort(key=lambda e: (e["from"], e["to"], e["spec"]))
    return edges
def _cache_path(cache_dir: Path, root: Path, max_files: int, max_file_kb: int) -> Path:
    key = hashlib.sha256(f"{root}|{max_files}|{max_file_kb}".encode()).hexdigest()[:16]
    return Path(cache_dir) / "code_graph" / f"{key}.json"
def _load_cached(path: Path, root: Path, max_files: int,
                 max_file_kb: int) -> dict[str, CodeFile]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if (int(data.get("version") or 0) != CACHE_VERSION
            or _norm_rel(data.get("root") or "") != _norm_rel(root)
            or int(data.get("max_files") or 0) != max_files
            or int(data.get("max_file_kb") or 0) != max_file_kb):
        return {}
    out: dict[str, CodeFile] = {}
    for raw in data.get("files") or []:
        try:
            f = CodeFile.from_dict(raw)
        except (TypeError, ValueError):
            continue
        if f.path:
            out[f.path] = f
    return out
def _save_cache(path: Path, graph: CodeGraph, max_files: int,
                max_file_kb: int) -> None:
    payload = graph.to_dict()
    payload.update({"max_files": max_files, "max_file_kb": max_file_kb})
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
def build_code_graph(root: Path, *, max_files: int = MAX_FILES_DEFAULT,
                     max_file_kb: int = MAX_FILE_KB_DEFAULT,
                     cache_dir: Path | str | None = None) -> CodeGraph:
    """全量扫描并建立索引；有 cache_dir 时按文件 mtime/size 增量复用。"""
    root = Path(root).resolve()
    max_files = max(1, int(max_files))
    max_file_kb = max(1, int(max_file_kb))
    graph = CodeGraph(root=str(root))
    cache_path = _cache_path(Path(cache_dir), root, max_files, max_file_kb) if cache_dir else None
    cached = _load_cached(cache_path, root, max_files, max_file_kb) if cache_path else {}
    cap_bytes = max_file_kb * 1024

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS
                             and not d.startswith(".git"))
        if not dirnames and not filenames:
            continue
        for name in sorted(filenames):
            if len(graph.files) >= max_files:
                graph.truncated = True
                break
            path = Path(dirpath) / name
            suffix = path.suffix.lower()
            if suffix not in _TEXT_SUFFIXES and suffix not in _CODE_SUFFIXES:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_size > cap_bytes:
                continue
            rel = path.relative_to(root).as_posix()
            old = cached.get(rel)
            if (old is not None and old.mtime_ns == stat.st_mtime_ns
                    and old.size == stat.st_size):
                graph.files.append(old)
                graph.cache_hits += 1
                continue
            graph.cache_misses += 1
            try:
                raw = path.read_bytes()
            except OSError:
                continue
            if _looks_binary(raw):
                continue
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("utf-8", errors="replace")
            symbols = _symbols_for(path, text)
            for sym in symbols:
                sym.file = rel
            imports = _imports_for(path, text)
            graph.files.append(CodeFile(
                path=rel, lang=_lang_of(path), size=stat.st_size,
                symbols=symbols, imports=imports, mtime_ns=stat.st_mtime_ns))
        if graph.truncated:
            break
    graph.edges = _build_edges(graph.files)
    if cache_path is not None:
        _save_cache(cache_path, graph, max_files, max_file_kb)
    return graph
def _edge_line(edge: dict) -> str:
    return f"- {edge.get('from')} -> {edge.get('to')}  ({edge.get('spec')})"
def format_outline(graph: CodeGraph, limit: int = 20) -> str:
    outline = graph.outline(limit=limit)
    stats = outline["stats"]
    langs = "、".join(f"{k} {v}" for k, v in stats["languages"].items()) or "无"
    lines = [f"代码图谱：{stats['files']} 个文件，{stats['symbols']} 个符号"
             f"（{stats['scoped_symbols']} 个带作用域），{stats['imports']} 条本地导入边"
             f"（{langs}）"
             + ("（已达文件上限，索引不完整）" if stats["truncated"] else ""),
             "顶层目录（文件数）："]
    for item in outline["dirs"]:
        lines.append(f"- {item['dir']}/  {item['files']} 个文件")
    lines.append("提示：用 query 查符号/文件名，先锁定候选文件再 read_file；"
                 "用 imports/dependents 查文件依赖；不要在未查询前全仓 grep/逐个读取。")
    return "\n".join(lines)
def format_query(graph: CodeGraph, query: str, kind: str = "auto",
                 limit: int = 20) -> str:
    if kind in ("imports", "dependents"):
        target = _norm_rel(query)
        if not target:
            return "错误：imports/dependents 查询需要提供文件路径。"
        edges = (graph.dependencies(target) if kind == "imports"
                 else graph.dependents(target))
        if not edges:
            return (f"代码图谱未找到 `{target}` 的"
                    + ("本地导入" if kind == "imports" else "反向依赖")
                    + "（未解析到同仓库文件；外部依赖不建边）。")
        title = "导入" if kind == "imports" else "被依赖"
        lines = [f"代码图谱依赖查询 `{target}`（{title}，{len(edges)} 条）："]
        lines.extend(_edge_line(e) for e in edges)
        return "\n".join(lines)
    hits = graph.query(query, kind=kind, limit=limit)
    if not hits:
        return (f"代码图谱未找到 `{query}`（{graph.file_count} 个文件已索引）。"
                "可换更短关键词，或直接用 find_files/grep 兜底。")
    files = {h["file"] for h in hits}
    lines = [f"代码图谱查询 `{query}`：{len(hits)} 处命中，涉及 {len(files)} 个文件；"
             "建议只读取下列文件，不要全仓展开。"]
    for hit in hits:
        loc = hit["file"] + (f":{hit['line']}" if hit.get("line") else "")
        label = (f"{hit['kind']} {hit.get('qualified') or hit['symbol']}"
                 if hit.get("symbol") else "文件")
        lines.append(f"- {loc}  [{label}]")
    return "\n".join(lines)


__all__ = [
    "MAX_FILES_DEFAULT",
    "MAX_FILE_KB_DEFAULT",
    "MAX_SYMBOLS_PER_FILE",
    "MAX_QUERY_LIMIT",
    "CACHE_VERSION",
    "_SKIP_DIRS",
    "_CODE_SUFFIXES",
    "_TEXT_SUFFIXES",
    "_PY_SUFFIXES",
    "_JS_SUFFIXES",
    "_GO_SUFFIXES",
    "_RS_SUFFIXES",
    "_CS_SUFFIXES",
    "_JVM_SUFFIXES",
    "_C_CPP_SUFFIXES",
    "_PHP_SUFFIXES",
    "_RUBY_SUFFIXES",
    "_SWIFT_SUFFIXES",
    "_SCALA_SUFFIXES",
    "_DART_SUFFIXES",
    "_LUA_SUFFIXES",
    "_PERL_SUFFIXES",
    "_ELIXIR_SUFFIXES",
    "_FS_SUFFIXES",
    "_R_SUFFIXES",
    "_GROOVY_SUFFIXES",
    "_JS_CLASS_RE",
    "_JS_FUNC_RE",
    "_JS_ARROW_RE",
    "_JS_METHOD_RE",
    "_JS_IMPORT_RE",
    "_GO_TYPE_RE",
    "_GO_FUNC_RE",
    "_GO_IMPORT_LINE_RE",
    "_RS_TYPE_RE",
    "_RS_IMPL_RE",
    "_RS_FN_RE",
    "_RS_IMPORT_RE",
    "_RS_MOD_RE",
    "_CS_TYPE_RE",
    "_CS_METHOD_RE",
    "_CS_USING_RE",
    "_JVM_TYPE_RE",
    "_JVM_METHOD_RE",
    "_JVM_IMPORT_RE",
    "_C_CPP_TYPE_RE",
    "_C_CPP_NAMESPACE_RE",
    "_C_CPP_FUNC_RE",
    "_PHP_TYPE_RE",
    "_PHP_FUNC_RE",
    "_RUBY_TYPE_RE",
    "_RUBY_DEF_RE",
    "_SWIFT_TYPE_RE",
    "_SWIFT_FUNC_RE",
    "_SCALA_TYPE_RE",
    "_SCALA_DEF_RE",
    "_KOTLIN_TYPE_RE",
    "_KOTLIN_FUN_RE",
    "_DART_TYPE_RE",
    "_DART_FUNC_RE",
    "_OBJC_TYPE_RE",
    "_OBJC_METHOD_RE",
    "_LUA_FUNC_RE",
    "_PERL_SUB_RE",
    "_ELIXIR_MODULE_RE",
    "_ELIXIR_DEF_RE",
    "_FS_TYPE_RE",
    "_FS_LET_RE",
    "_R_FUNC_RE",
    "_C_INCLUDE_RE",
    "_PHP_USE_RE",
    "_PHP_REQUIRE_RE",
    "_RUBY_REQUIRE_RE",
    "_SWIFT_IMPORT_RE",
    "_SCALA_IMPORT_RE",
    "_DART_IMPORT_RE",
    "_LUA_REQUIRE_RE",
    "_PERL_USE_RE",
    "_ELIXIR_IMPORT_RE",
    "_FS_OPEN_RE",
    "_R_SOURCE_RE",
    "_GROOVY_IMPORT_RE",
    "_METHOD_KEYWORDS",
    "CodeSymbol",
    "CodeFile",
    "CodeGraph",
    "_norm_rel",
    "_looks_binary",
    "_depth_delta",
    "_lang_of",
    "_py_symbols",
    "_py_imports",
    "_scoped_symbols",
    "_js_symbols",
    "_js_imports",
    "_go_symbols",
    "_go_imports",
    "_rust_symbols",
    "_rust_imports",
    "_cs_symbols",
    "_cs_imports",
    "_jvm_symbols",
    "_jvm_imports",
    "_c_cpp_symbols",
    "_php_symbols",
    "_swift_symbols",
    "_scala_symbols",
    "_kotlin_symbols",
    "_dart_symbols",
    "_objective_c_symbols",
    "_ruby_symbols",
    "_lua_symbols",
    "_perl_symbols",
    "_elixir_symbols",
    "_fs_symbols",
    "_r_symbols",
    "_groovy_symbols",
    "_c_imports",
    "_php_imports",
    "_ruby_imports",
    "_swift_imports",
    "_scala_imports",
    "_dart_imports",
    "_lua_imports",
    "_perl_imports",
    "_elixir_imports",
    "_fs_imports",
    "_r_imports",
    "_groovy_imports",
    "_symbols_for",
    "_imports_for",
    "_candidate_paths",
    "_resolve_import_targets",
    "_build_edges",
    "_cache_path",
    "_load_cached",
    "_save_cache",
    "build_code_graph",
    "_edge_line",
    "format_outline",
    "format_query",
]
