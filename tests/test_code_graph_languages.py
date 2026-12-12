"""代码图谱多语言扩展自检：C/C++、PHP、Ruby、Swift、Scala、Kotlin、Dart 等。

运行：uv run python tests/test_code_graph_languages.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.code_graph import build_code_graph


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "src").mkdir()
        (root / "src" / "util.h").write_text(
            """class Util {
 public:
  void run();
};
""", encoding="utf-8")
        (root / "src" / "main.cpp").write_text(
            """#include "util.h"
class App {
 public:
  void run();
};
void top() {}
""", encoding="utf-8")
        (root / "app.php").write_text(
            """<?php
class App {
  public function run() {}
}
function top() {}
""", encoding="utf-8")
        (root / "lib.rb").write_text(
            """require_relative "util"
class App
  def run
  end
end
def top
end
""", encoding="utf-8")
        (root / "util.rb").write_text("def helper\nend\n", encoding="utf-8")
        (root / "App.swift").write_text(
            """class App {
 func run() {}
}
func top() {}
""", encoding="utf-8")
        (root / "App.scala").write_text(
            """class App {
 def run(): Unit = {}
}
def top(): Unit = {}
""", encoding="utf-8")
        (root / "App.kt").write_text(
            """class App {
 fun run() {}
}
fun top() {}
""", encoding="utf-8")
        (root / "App.dart").write_text(
            """class App {
 void run() {}
}
void top() {}
""", encoding="utf-8")
        (root / "App.m").write_text(
            """@interface App
- (void)run;
@end
""", encoding="utf-8")
        (root / "a.lua").write_text(
            "function M.foo() end\nlocal function bar() end\n", encoding="utf-8")
        (root / "a.pl").write_text("sub foo {}\n", encoding="utf-8")
        (root / "a.ex").write_text(
            "defmodule Demo do\n  def foo do\n  end\nend\n", encoding="utf-8")
        (root / "a.fs").write_text("type Foo() =\nlet bar x = x\n", encoding="utf-8")
        (root / "a.R").write_text("foo <- function(x) x\n", encoding="utf-8")

        graph = build_code_graph(root)
        paths = {f.path: f for f in graph.files}
        for path in ("src/main.cpp", "src/util.h", "app.php", "lib.rb",
                     "App.swift", "App.scala", "App.kt", "App.dart",
                     "App.m", "a.lua", "a.pl", "a.ex", "a.fs", "a.R"):
            assert path in paths, (path, sorted(paths))

        def names(path: str) -> set[str]:
            return {s.name for s in paths[path].symbols}

        assert {"App", "run", "top"} <= names("src/main.cpp"), names("src/main.cpp")
        assert {"App", "run", "top"} <= names("app.php"), names("app.php")
        assert {"App", "run", "top"} <= names("lib.rb"), names("lib.rb")
        assert {"App", "run", "top"} <= names("App.swift")
        assert {"App", "run", "top"} <= names("App.scala")
        assert {"App", "run", "top"} <= names("App.kt")
        assert {"App", "run", "top"} <= names("App.dart")
        assert {"App", "run"} <= names("App.m")
        assert {"M.foo", "bar"} <= names("a.lua") or {"foo", "bar"} <= names("a.lua")
        assert "foo" in names("a.pl")
        assert {"Demo", "foo"} <= names("a.ex")
        assert {"Foo", "bar"} <= names("a.fs")
        assert "foo" in names("a.R")

        edges = {(e["from"], e["to"]) for e in graph.edges}
        assert ("src/main.cpp", "src/util.h") in edges, edges
        assert ("lib.rb", "util.rb") in edges, edges
        print("C/C++ / PHP / Ruby / Swift / Scala / Kotlin / Dart / ObjC / "
              "Lua / Perl / Elixir / F# / R ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
