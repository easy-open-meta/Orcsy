"""LSP semantic layer (multilspy) self-check：Python definition/references/symbols。

运行：uv run python tests/test_lsp.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# multilspy spawns `jedi-language-server` by name; ensure the venv scripts dir
# is on PATH when tests are launched with the venv interpreter directly.
os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")

from orcsy.config import LspConfig
from orcsy.lsp import configure_lsp
from orcsy.tools import ToolContext, dispatch_tool


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "a.py").write_text(
            "def foo():\n    return 1\n\nx = foo()\n", encoding="utf-8")
        configure_lsp(LspConfig(enabled=True, languages=["python"],
                                timeout_seconds=20, max_results=20))
        ctx = ToolContext(root=root)
        try:
            out = dispatch_tool(ctx, "code_map", {
                "kind": "definition", "path": "a.py", "line": 4, "column": 5})
            assert "a.py:1:5" in out, out
            refs = dispatch_tool(ctx, "code_map", {
                "kind": "references", "path": "a.py", "line": 1, "column": 5})
            assert "a.py:1:5" in refs and "a.py:4:5" in refs, refs
            doc = dispatch_tool(ctx, "code_map", {
                "kind": "document_symbols", "path": "a.py"})
            assert "function foo" in doc and "variable x" in doc, doc
            ws = dispatch_tool(ctx, "code_map", {
                "kind": "workspace_symbols", "query": "foo", "language": "python"})
            assert "function foo" in ws, ws
        finally:
            ctx.close()

        configure_lsp(LspConfig(enabled=False))
        off = ToolContext(root=root)
        try:
            msg = dispatch_tool(off, "code_map", {
                "kind": "definition", "path": "a.py", "line": 1, "column": 5})
            assert "LSP 未启用" in msg, msg
        finally:
            off.close()
    configure_lsp(None)
    print("LSP multilspy：definition / references / document symbols / workspace symbols ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
