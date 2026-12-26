"""代码图谱工具（CTX-01）：code_map 查询符号/文件，缩小读取范围。

默认走轻量 code_graph（正则/AST + 导入图 + 磁盘缓存）；可选 kind=definition /
references / document_symbols / workspace_symbols 走 multilspy LSP 语义层。
"""

from __future__ import annotations

from orcsy.code_graph import build_code_graph, format_outline, format_query
from orcsy.runtime.lsp import LspError, LspSession, format_locations, format_symbols, get_lsp_config

_LSP_KINDS = ("definition", "references", "document_symbols", "workspace_symbols")
_ALL_KINDS = ("auto", "symbol", "file", "imports", "dependents", *_LSP_KINDS)

_CODE_MAP_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string",
                  "description": "Symbol/class/function name or file path fragment; workspace_symbols uses symbol name; document_symbols uses file path"},
        "kind": {"type": "string",
                 "enum": list(_ALL_KINDS),
                 "description": "Query kind: auto (default) / symbol / file / imports / dependents / "
                                "definition / references / document_symbols / workspace_symbols"},
        "path": {"type": "string",
                 "description": "File path for definition/references/document_symbols (relative to project root)"},
        "line": {"type": "integer", "minimum": 1,
                 "description": "1-based line number for definition/references"},
        "column": {"type": "integer", "minimum": 1,
                   "description": "1-based column number for definition/references"},
        "language": {"type": "string",
                     "description": "LSP language (optional; inferred from file extension by default)"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 100,
                  "description": "Max results, default 20"},
    },
    "required": [],
}


def _lsp_query(ctx, kind: str, args: dict, limit: int) -> str:
    cfg = get_lsp_config()
    if not cfg.enabled:
        return "错误：LSP 未启用（config.yaml 的 lsp.enabled=false）"
    session = getattr(ctx, "lsp_session", None)
    if session is None:
        session = LspSession(ctx.root, cfg)
        ctx.lsp_session = session
    query = str(args.get("query") or "").strip()
    path = str(args.get("path") or "").strip() or query
    line = max(1, int(args.get("line") or 1))
    column = max(1, int(args.get("column") or 1))
    language = str(args.get("language") or "").strip() or None
    try:
        if kind == "definition":
            if not path:
                return "错误：definition 查询需要 path 和 line/column。"
            items = session.definition(path, line, column, language)
            text = format_locations(items, limit=min(limit, cfg.max_results))
        elif kind == "references":
            if not path:
                return "错误：references 查询需要 path 和 line/column。"
            items = session.references(path, line, column, language)
            text = format_locations(items, limit=min(limit, cfg.max_results))
        elif kind == "document_symbols":
            if not path:
                return "错误：document_symbols 查询需要 path。"
            items = session.document_symbols(path, language)
            text = format_symbols(items, limit=min(limit, cfg.max_results))
        else:
            if not query:
                return "错误：workspace_symbols 查询需要 query（符号名）。"
            items = session.workspace_symbols(query, language)
            text = format_symbols(items, limit=min(limit, cfg.max_results))
    except LspError as e:
        return f"错误：{e}"
    except Exception as e:  # noqa: BLE001 — LSP 失败不拖垮任务
        return f"错误：LSP 查询异常（{type(e).__name__}: {e}）"
    if ctx.run_recorder is not None:
        try:
            ctx.run_recorder.event(
                "code_search", query=(query or path)[:200], search_kind=kind,
                hits=len(items), files=len({i.get("path") for i in items if i.get("path")}),
                graph_files=0, lsp=True)
        except Exception:  # noqa: BLE001 — 台账旁路
            pass
    return text


def tool_code_map(ctx, args: dict) -> str:
    kind = str(args.get("kind") or "auto").strip().lower()
    if kind not in _ALL_KINDS:
        kind = "auto"
    limit = max(1, min(int(args.get("limit") or 20), 100))
    if kind in _LSP_KINDS:
        return _lsp_query(ctx, kind, args, limit)

    cfg = getattr(ctx, "code_graph_cfg", None)
    if cfg is None or not getattr(cfg, "enabled", False):
        return "错误：代码图谱未启用（config.yaml 的 code_graph.enabled=false）"
    graph = getattr(ctx, "code_graph_index", None)
    if graph is None:
        try:
            graph = build_code_graph(
                ctx.root,
                max_files=getattr(cfg, "max_files", 5000),
                max_file_kb=getattr(cfg, "max_file_kb", 512),
                cache_dir=getattr(ctx, "code_graph_cache_dir", None))
        except Exception as e:  # noqa: BLE001 — 索引失败降级为提示
            return f"错误：代码图谱构建失败（{e}）；请改用 find_files/grep 兜底"
        ctx.code_graph_index = graph
    query = str(args.get("query") or "").strip()
    if not query:
        return format_outline(graph)
    text = format_query(graph, query, kind=kind, limit=limit)
    if ctx.run_recorder is not None:
        try:
            if kind in ("imports", "dependents"):
                from orcsy.code_graph import _norm_rel
                edges = (graph.dependencies(_norm_rel(query)) if kind == "imports"
                         else graph.dependents(_norm_rel(query)))
                hits, files = len(edges), len({e["to"] for e in edges})
            else:
                hits_list = graph.query(query, kind=kind, limit=limit)
                hits = len(hits_list)
                files = len({h["file"] for h in hits_list})
            ctx.run_recorder.event(
                "code_search", query=query[:200], search_kind=kind,
                hits=hits, files=files, graph_files=graph.file_count)
        except Exception:  # noqa: BLE001 — 台账旁路
            pass
    return text


CODE_TOOLS = {
    "code_map": (
        "Code graph query (prefer first): locate candidate symbols/files before read_file."
        " Uses the lightweight graph by default; kind=definition/references/document_symbols/workspace_symbols"
        " use LSP (requires lsp.enabled=true and the matching language server installed).",
        _CODE_MAP_SCHEMA,
        tool_code_map,
    ),
}
