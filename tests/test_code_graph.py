"""代码图谱（CTX-01）自检：索引、符号查询、目录概览、上限、code_map 工具。

运行：uv run python tests/test_code_graph.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.code_graph import build_code_graph, format_outline, format_query
from orcsy.config import CodeGraphConfig, load_config, save_config, validate_code_graph
from orcsy.tools import ToolContext, dispatch_tool
from orcsy.tools_codegraph import tool_code_map


def _make_repo(root: Path) -> None:
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text(
        "import os\nfrom requests import get\n\n"
        "class Greeter:\n    def greet(self, name):\n        return name\n\n"
        "def helper(x):\n    return x\n", encoding="utf-8")
    (root / "src" / "util.py").write_text(
        "def helper_two(x):\n    return x\n", encoding="utf-8")
    (root / "web").mkdir()
    (root / "web" / "app.tsx").write_text(
        "import React from 'react';\n"
        "export function Widget() { return null; }\n"
        "class Panel {}\n"
        "const fetchData = async () => 1;\n", encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs" / "readme.md").write_text("# doc\n", encoding="utf-8")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "x.py").write_text("def hidden(): pass\n", encoding="utf-8")
    (root / "blob.bin").write_bytes(b"\x00\x01binary")
    (root / "go" / "pkg").mkdir(parents=True)
    (root / "go" / "main.go").write_text(
        'package main\nimport (\n  "fmt"\n  "example.com/demo/pkg"\n)\n'
        'type Server struct { Name string }\n'
        'func NewServer() *Server { return &Server{} }\n'
        'func (s *Server) Start() error { fmt.Println(pkg.X); return nil }\n',
        encoding="utf-8")
    (root / "go" / "pkg" / "pkg.go").write_text(
        "package pkg\nvar X = 1\n", encoding="utf-8")
    (root / "rust" / "src").mkdir(parents=True)
    (root / "rust" / "src" / "lib.rs").write_text(
        "mod foo;\npub struct Server { name: String }\n"
        "impl Server {\n  pub fn new() -> Self { Server { name: foo::name() } }\n"
        "  fn start(&self) {}\n}\npub fn helper() {}\n", encoding="utf-8")
    (root / "rust" / "src" / "foo.rs").write_text(
        'pub fn name() -> String { "x".into() }\n', encoding="utf-8")
    (root / "cs").mkdir()
    (root / "cs" / "App.cs").write_text(
        "using System;\nnamespace Demo {\n  public class App {\n"
        "    public void Run() { }\n  }\n}\n", encoding="utf-8")
    (root / "java").mkdir()
    (root / "java" / "App.java").write_text(
        "package demo;\npublic class App {\n  public void run() { }\n}\n",
        encoding="utf-8")


def check_index_and_query() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _make_repo(root)
        graph = build_code_graph(root)
        stats = graph.stats()
        assert stats["files"] >= 4, stats
        assert "src/app.py" not in [f.path for f in graph.files if "node_modules" in f.path]
        assert not any(f.path == "blob.bin" for f in graph.files)

        exact = graph.query("Greeter", kind="symbol")
        assert exact and exact[0]["file"] == "src/app.py" and exact[0]["kind"] == "class"
        partial = graph.query("help", kind="symbol")
        assert {h["symbol"] for h in partial} >= {"helper", "helper_two"}
        file_hits = graph.query("app.tsx", kind="file")
        assert file_hits and file_hits[0]["file"] == "web/app.tsx"
        assert "Game" in format_query(graph, "Game") or "未找到" in format_query(graph, "Game")
        outline = graph.outline()
        assert any(d["dir"] == "src" for d in outline["dirs"])
        assert "代码图谱" in format_outline(graph)
    print("① 索引 / 符号查询 / 路径查询 / 目录概览 ✅")


def check_multilang_scope_and_imports() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _make_repo(root)
        graph = build_code_graph(root)
        # 多语言符号与作用域
        go = [h for h in graph.query("Server.Start", kind="symbol")
              if h["file"] == "go/main.go"]
        assert go and go[0]["kind"] == "method" and go[0]["scope"] == "Server", go
        rust = [h for h in graph.query("Server.new", kind="symbol")
                if h["file"] == "rust/src/lib.rs"]
        assert rust and rust[0]["scope"] == "Server", rust
        cs = [h for h in graph.query("App.Run", kind="symbol") if h["file"] == "cs/App.cs"]
        assert cs and cs[0]["kind"] == "method", cs
        java = [h for h in graph.query("App.run", kind="symbol")
                if h["file"] == "java/App.java"]
        assert java and java[0]["scope"] == "App", java
        # 本地导入依赖图（Go 包 / Rust mod）
        edges = {(e["from"], e["to"]) for e in graph.edges}
        assert ("go/main.go", "go/pkg/pkg.go") in edges, edges
        assert ("rust/src/lib.rs", "rust/src/foo.rs") in edges, edges
        out = format_query(graph, "go/main.go", kind="imports")
        assert "go/pkg/pkg.go" in out
        reverse = format_query(graph, "rust/src/foo.rs", kind="dependents")
        assert "rust/src/lib.rs" in reverse
        print("② 多语言符号 / 类方法作用域 / 导入依赖图 ✅")


def check_incremental_cache() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _make_repo(root)
        cache = Path(tempfile.mkdtemp(prefix="cg-cache-"))
        try:
            first = build_code_graph(root, cache_dir=cache)
            assert first.cache_misses > 0 and first.cache_hits == 0
            second = build_code_graph(root, cache_dir=cache)
            assert second.cache_hits == first.cache_misses, (second.cache_hits, first.cache_misses)
            assert second.cache_misses == 0
            # 只改一个文件：其余复用缓存
            (root / "src" / "util.py").write_text(
                "def helper_three(x):\n    return x\n", encoding="utf-8")
            third = build_code_graph(root, cache_dir=cache)
            assert third.cache_hits >= first.cache_misses - 1
            assert any(s.name == "helper_three" for f in third.files for s in f.symbols)
        finally:
            import shutil
            shutil.rmtree(cache, ignore_errors=True)
        print("③ 磁盘增量缓存（mtime/size 复用）✅")


def check_limits_and_config() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _make_repo(root)
        small = build_code_graph(root, max_files=2)
        assert len(small.files) == 2 and small.truncated
        no_big = build_code_graph(root, max_file_kb=1)
        assert all(f.size <= 1024 for f in no_big.files)

    cfg = validate_code_graph({"enabled": True, "max_files": 100,
                               "max_file_kb": 16})
    assert cfg.enabled and cfg.max_files == 100
    for bad in ({"max_files": 1}, {"max_file_kb": 9999}, {"enabled": "x"}):
        try:
            validate_code_graph(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"应报错：{bad}")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "p").mkdir()
        path = root / "config.yaml"
        path.write_text(
            "config_version: 3\n"
            "llm:\n  api_key: k\n  base_url: http://localhost:9\n  model: m\n"
            "code_graph:\n  enabled: true\n  max_files: 1234\n"
            "projects:\n  - name: demo\n"
            f"    path: {str(root / 'p').replace(chr(92), '/')}\n",
            encoding="utf-8")
        loaded = load_config(path, require_api_key=False)
        assert loaded.code_graph.enabled and loaded.code_graph.max_files == 1234
        save_config(loaded)
        again = load_config(path, require_api_key=False)
        assert again.code_graph.max_files == 1234
        # 项目级部分覆盖：只覆盖 max_files，enabled 继承全局
        from orcsy.config import ProjectConfig, ReplanConfig, resolve_code_graph, resolve_replan
        proj = ProjectConfig(name="demo", path=root / "p",
                             code_graph={"max_files": 2000},
                             replan={"max_replans": 3})
        assert resolve_code_graph(again.code_graph, proj).max_files == 2000
        assert resolve_code_graph(again.code_graph, proj).enabled is True
        assert resolve_replan(ReplanConfig(enabled=True), proj).max_replans == 3
    print("② 上限截断 / 配置校验与往返 / 项目级覆盖 ✅")


def check_tool() -> None:
    events: list[dict] = []

    class Rec:
        def event(self, kind, **data):
            events.append({"kind": kind, **data})

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _make_repo(root)
        ctx = ToolContext(root=root, run_recorder=Rec(),
                          code_graph_cfg=CodeGraphConfig(enabled=True))
        out = tool_code_map(ctx, {})
        assert "代码图谱" in out and "src" in out
        out2 = tool_code_map(ctx, {"query": "Greeter", "kind": "symbol"})
        assert "src/app.py" in out2 and "class Greeter" in out2
        assert any(e["kind"] == "code_search" for e in events)
        assert ctx.code_graph_index is not None

        # 通过统一 dispatch 调用（工具注册表 + 开关）
        assert "Greeter" in dispatch_tool(ctx, "code_map", json.dumps({"query": "Greeter"}))

        off = ToolContext(root=root, code_graph_cfg=CodeGraphConfig(enabled=False))
        assert "未启用" in tool_code_map(off, {"query": "x"})
    print("③ code_map 工具 / 注册表 dispatch / 未启用提示 ✅")


def main() -> int:
    check_index_and_query()
    check_multilang_scope_and_imports()
    check_incremental_cache()
    check_limits_and_config()
    check_tool()
    print("\n代码图谱（CTX-01 v2）全部自检通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
