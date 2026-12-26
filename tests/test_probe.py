"""技术栈探测回归：嵌套仓库 / monorepo 子目录。

运行：uv run python tests/test_probe.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.runtime.probe import probe_project
from orcsy.runtime.templates import default_guide


def _node_project(path: Path, *, vue: bool = False, dev: bool = True,
                  test: bool = True, start: bool = False) -> None:
    path.mkdir(parents=True, exist_ok=True)
    scripts: dict[str, str] = {}
    if dev:
        scripts["dev"] = "vite"
    if test:
        scripts["test"] = "vitest"
    if start:
        scripts["start"] = "node ."
    deps = {"vue": "3", "vite": "5"} if vue else {}
    (path / "package.json").write_text(
        json.dumps({"scripts": scripts, "devDependencies": deps}), encoding="utf-8")


def _python_project(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "pyproject.toml").write_text(
        '[project]\ndependencies = ["fastapi"]\n', encoding="utf-8")
    (path / "tests").mkdir(exist_ok=True)


def _tmp() -> Path:
    return Path(tempfile.mkdtemp(prefix="probe-"))


def check_nested_only() -> None:
    root = _tmp()
    try:
        _node_project(root / "frontend", vue=True)
        _python_project(root / "backend")
        (root / "frontend" / ".git").mkdir()
        (root / "backend" / ".git").mkdir()
        res = probe_project(root)
        assert "frontend: Node.js (Vue, Vite)" in res["stack"], res
        assert "backend: Python (FastAPI)" in res["stack"], res
        assert "frontend: npm run dev" in res["run"], res
        assert "frontend: npm test" in res["test"], res
        assert "backend: pytest" in res["test"], res
        guide = default_guide("nested", root)
        assert "- Stack: " in guide and "frontend: Node.js (Vue, Vite)" in guide, guide[:500]
        assert "backend: Python (FastAPI)" in guide, guide[:500]
        print("① 嵌套仓库：父目录无 manifest 时仍探测 frontend/backend ✅")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def check_root_and_nested() -> None:
    root = _tmp()
    try:
        _node_project(root, dev=False, start=True, test=True)
        _node_project(root / "packages" / "ui", vue=True, dev=True, test=True)
        res = probe_project(root)
        assert res["stack"].startswith("Node.js; packages/ui: Node.js (Vue"), res
        assert "npm start" in res["run"], res
        assert "packages/ui: npm run dev" in res["run"], res
        print("② 根目录 + packages/* 单仓多项目：根与子项目同时探测 ✅")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def check_skips_vendor_and_tasks() -> None:
    root = _tmp()
    try:
        for rel in ("node_modules/pkg", "dist", "build", "tasks", ".hidden",
                    "venv", "target"):
            _node_project(root / rel, vue=True)
        res = probe_project(root)
        assert res == {"stack": "", "run": "", "test": ""}, res
        print("③ node_modules/dist/build/tasks/venv/target/.hidden 不参与探测 ✅")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def check_no_manifest() -> None:
    root = _tmp()
    try:
        (root / "src").mkdir()
        (root / "src" / "main.py").write_text("print('x')\n", encoding="utf-8")
        assert probe_project(root) == {"stack": "", "run": "", "test": ""}
        print("④ 没有 manifest 时不瞎猜，保持留空 ✅")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def check_other_languages() -> None:
    root = _tmp()
    try:
        ruby = root / "ruby"
        _write(ruby / "Gemfile", 'gem "rails"\ngem "rspec"\n')
        _write(ruby / "config.ru", "run Rails.application\n")
        _write(ruby / "Rakefile", "task :default\n")
        res = probe_project(ruby)
        assert res["stack"] == "Ruby (Rails)", res
        assert res["run"] == "bundle exec rails server", res
        assert res["test"] == "bundle exec rspec", res

        kotlin = root / "kotlin"
        _write(kotlin / "build.gradle.kts",
               'plugins { kotlin("jvm") version "2.0"; application }\n')
        res = probe_project(kotlin)
        assert res["stack"] == "Kotlin (Gradle)", res
        assert res["run"] == "gradle run", res
        assert res["test"] == "gradle test", res

        android = root / "android"
        _write(android / "build.gradle.kts", 'plugins { base }\n')
        _write(android / "app" / "build.gradle.kts",
               'plugins { id("com.android.application"); kotlin("android") }\n')
        res = probe_project(android)
        assert res["stack"] == "Android (Kotlin)", res
        assert res["test"] == "gradle test", res
        assert res["run"] == "", res

        flutter = root / "flutter"
        _write(flutter / "pubspec.yaml",
               "name: demo\ndependencies:\n  flutter:\n    sdk: flutter\n")
        _write(flutter / "android" / "build.gradle",
               "plugins { id 'com.android.application' }\n")
        _write(flutter / "ios" / "Podfile", "platform :ios\n")
        res = probe_project(flutter)
        assert res["stack"] == "Dart (Flutter)", res
        assert res["run"] == "flutter run", res
        assert res["test"] == "flutter test", res

        swift = root / "swift"
        _write(swift / "Package.swift", "// swift package\n")
        res = probe_project(swift)
        assert res["stack"] == "Swift (SwiftPM)", res
        assert res["run"] == "swift run", res
        assert res["test"] == "swift test", res

        xcode = root / "xcode"
        (xcode / "Demo.xcodeproj").mkdir(parents=True)
        assert probe_project(xcode)["stack"] == "Xcode (Swift/ObjC)"

        scala = root / "scala"
        _write(scala / "build.sbt", 'scalaVersion := "3.3.0"\n')
        res = probe_project(scala)
        assert res["stack"] == "Scala (sbt)", res
        assert res["run"] == "sbt run" and res["test"] == "sbt test", res

        elixir = root / "elixir"
        _write(elixir / "mix.exs", '{:phoenix, "~> 1.7"}\n')
        res = probe_project(elixir)
        assert res["stack"] == "Elixir (Phoenix)", res
        assert res["run"] == "mix phx.server" and res["test"] == "mix test", res
        print("⑤ Ruby / Kotlin / Android / Flutter / Swift / Scala / Elixir ✅")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    check_nested_only()
    check_root_and_nested()
    check_skips_vendor_and_tasks()
    check_no_manifest()
    check_other_languages()
    print("\n技术栈探测（嵌套仓库）全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
