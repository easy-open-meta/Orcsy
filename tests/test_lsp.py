"""LSP semantic layer (multilspy) self-check：Python definition/references/symbols。

运行：uv run python tests/test_lsp.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# multilspy spawns `jedi-language-server` by name; ensure the venv scripts dir
# is on PATH when tests are launched with the venv interpreter directly.
os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")

from orcsy.config import LspConfig
from orcsy.runtime.lsp import (
    _LANG_BY_SUFFIX,
    LSP_RUNTIME_MATRIX,
    _probe_version,
    configure_lsp,
    format_runtime_matrix,
    lsp_runtime_matrix,
)
from orcsy.tools import ToolContext, dispatch_tool


def check_runtime_matrix() -> None:
    """LSP 运行时版本矩阵（SEC-05 收尾）：覆盖度 / 检测 / 版本探测。"""
    # 矩阵必须覆盖所有能由后缀识别的语言，且每条都有 server 与安装指引
    langs = set(_LANG_BY_SUFFIX.values())
    assert langs <= set(LSP_RUNTIME_MATRIX), sorted(langs - set(LSP_RUNTIME_MATRIX))
    for lang, spec in LSP_RUNTIME_MATRIX.items():
        assert spec.get("server"), f"{lang} 缺 server"
        assert spec.get("hint"), f"{lang} 缺安装指引"

    # 缺失二进制 → available=False 且 missing 点名；不支持的语言 → unsupported
    with mock.patch("orcsy.runtime.lsp.shutil.which", return_value=None):
        rows = lsp_runtime_matrix(["go"])
    assert rows[0]["available"] is False and "gopls" in rows[0]["missing"], rows[0]
    assert "go" in rows[0]["missing"], rows[0]  # 运行时也缺
    assert rows[0]["hint"], rows[0]

    with mock.patch("orcsy.runtime.lsp.shutil.which", return_value=None):
        bad = lsp_runtime_matrix(["brainfuck"])
    assert bad[0]["available"] is False and bad[0]["missing"] == ["unsupported"], bad[0]

    # server 与 runtime 同名时不重复列缺失（java/kotlin）
    with mock.patch("orcsy.runtime.lsp.shutil.which", return_value=None):
        java = lsp_runtime_matrix(["java"])[0]
    assert java["missing"].count("java") == 1, java["missing"]

    # 版本探测只采信退出码 0 的输出（报错不是版本）
    ok = mock.Mock(returncode=0, stdout=b"gopls v0.24.0\n", stderr=b"")
    with mock.patch("orcsy.runtime.lsp.shutil.which", return_value="C:/x/gopls"), \
            mock.patch("orcsy.runtime.lsp.subprocess.run", return_value=ok):
        assert _probe_version("gopls") == "0.24.0"
    failed = mock.Mock(returncode=2, stdout=b"", stderr=b"unknown flag: --version")
    with mock.patch("orcsy.runtime.lsp.shutil.which", return_value="C:/x/gopls"), \
            mock.patch("orcsy.runtime.lsp.subprocess.run", return_value=failed):
        assert _probe_version("gopls") == ""  # 全形式失败 → 空，不把报错当版本
    with mock.patch("orcsy.runtime.lsp.shutil.which", return_value=None):
        assert _probe_version("nope") == ""

    # 文本渲染：就绪 ✅ / 缺失 ❌ 且带缺失项与指引
    text = format_runtime_matrix([
        {"language": "python", "available": True, "server": "jedi-language-server",
         "server_version": "0.41.3", "runtimes": [], "missing": [], "hint": ""},
        {"language": "go", "available": False, "server": "gopls",
         "server_version": "", "runtimes": [{"name": "go", "found": False, "version": ""}],
         "missing": ["go", "gopls"], "hint": "装 gopls"},
    ])
    assert "✅ python" in text and "❌ go" in text, text
    assert "缺失=go、gopls" in text and "装 gopls" in text, text
    print("LSP 运行时版本矩阵：覆盖 / 检测 / 版本探测 ✅")


def main() -> int:
    check_runtime_matrix()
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
