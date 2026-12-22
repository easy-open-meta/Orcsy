"""静态探测项目的技术栈与常用命令，用于自动填充 AGENT.md 的 Project 节。

只读 manifest 文件（package.json / pyproject.toml / Cargo.toml / go.mod 等），
不执行任何命令、不扫描源码内容，零 token、确定性强。探测不到就留空，
由开发者手填——宁可留白也不瞎猜。
"""

from __future__ import annotations

import json
import os
from collections import deque
from pathlib import Path

# (manifest 依赖 key, 展示名)：按 key 子串命中依赖列表即认为用了该框架
_NODE_FRAMEWORKS = [
    ("vue", "Vue"), ("react", "React"), ("next", "Next.js"), ("nuxt", "Nuxt"),
    ("svelte", "Svelte"), ("express", "Express"), ("nest", "NestJS"),
    ("vite", "Vite"), ("electron", "Electron"), ("naive-ui", "Naive UI"),
]
_PY_FRAMEWORKS = [
    ("fastapi", "FastAPI"), ("flask", "Flask"), ("django", "Django"),
    ("pyqt", "PyQt"), ("pyside", "PySide"), ("typer", "Typer"), ("click", "Click"),
]
_PHP_FRAMEWORKS = [
    ("laravel", "Laravel"), ("symfony", "Symfony"), ("hyperf", "Hyperf"),
    ("thinkphp", "ThinkPHP"), ("codeigniter", "CodeIgniter"),
]
_RUBY_FRAMEWORKS = [
    ("rails", "Rails"), ("sinatra", "Sinatra"), ("hanami", "Hanami"),
    ("grape", "Grape"),
]

# 嵌套仓库/单仓多项目：最多向下扫 3 层，避免拖慢新建项目时的防抖探测。
# 跳过依赖、构建产物、任务目录与隐藏目录；symlink 不跟随，防止环路。
_MAX_SCAN_DEPTH = 3
_MAX_SCAN_DIRS = 200
_MAX_PROJECT_DIRS = 12
_SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__",
    "dist", "build", "target", "vendor", "coverage", ".next", ".nuxt",
    "tasks", "runs", ".idea", ".vscode", "bin", "obj", "pods",
    ".dart_tool", ".gradle", ".build", "deriveddata", "deps", "_build",
}
_MANIFESTS = {
    "package.json", "pyproject.toml", "requirements.txt", "setup.py", "uv.lock",
    "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "build.gradle.kts",
    "CMakeLists.txt", "composer.json", "Gemfile", "Rakefile", "pubspec.yaml",
    "Package.swift", "Podfile", "build.sbt", "build.sc", "mix.exs",
}
_FLUTTER_PLATFORM_DIRS = {"android", "ios", "web", "linux", "macos", "windows"}
_GRADLE_MODULE_DIRS = {"app", "buildsrc"}

# 空项目检测：除任务/指引/架构/记忆等元数据外，只要存在源码文件或构建清单即视为有源码。
_SOURCE_EXTENSIONS = {
    ".py", ".pyi", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".vue", ".svelte", ".astro", ".html", ".htm", ".css", ".scss", ".sass", ".less",
    ".java", ".kt", ".kts", ".go", ".rs", ".cs", ".fs", ".vb",
    ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".m", ".mm",
    ".php", ".rb", ".swift", ".scala", ".sc", ".dart", ".lua", ".pl", ".pm",
    ".r", ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd", ".sql",
    ".proto", ".graphql", ".gql", ".groovy", ".ex", ".exs", ".erl", ".hrl",
    ".hs", ".clj", ".cljs", ".zig", ".nim", ".sol", ".asm", ".s", ".fsx",
    ".ipynb",
}
_MANIFEST_NAMES_LOWER = {name.lower() for name in _MANIFESTS}
_MANIFEST_SUFFIXES = (".csproj", ".sln", ".gemspec", ".xcodeproj", ".xcworkspace")
_SOURCE_SKIP_DIRS = _SKIP_DIRS | {
    ".worktree-arranger", ".pytest_cache", ".ruff_cache", ".mypy_cache",
    ".tox", ".cache", "coverage", "out", ".next", ".nuxt", ".svelte-kit",
}
_MAX_SOURCE_SCAN_FILES = 4000
_MAX_SOURCE_SAMPLES = 12


def project_source_state(path: Path, *, tasks_dir: str = "tasks",
                         guide_file: str = "AGENT.md") -> dict:
    """判断项目是否已有源码/构建清单（用于从零项目的架构师冷启动判定）。

    只做有界目录扫描：跳过隐藏目录、依赖/构建产物、任务目录（tasks_dir）等；
    源码后缀或构建清单命中任一即 ``has_source=True``。只有 README、AGENT.md、
    ARCHITECTURE.md、PROJECT_NOTES.md、tasks/*.md 等文档/元数据时返回 False。
    """
    root = Path(path)
    result = {
        "has_source": False,
        "manifests": [],
        "source_files": [],
        "source_count": 0,
    }
    if not root.is_dir():
        return result
    tasks_rel = str(tasks_dir or "tasks").replace("\\", "/").strip("/")
    tasks_top = tasks_rel.split("/")[0] if tasks_rel else ""
    scanned = 0
    stop = False
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root).replace("\\", "/")
        if rel_dir == ".":
            rel_dir = ""
        keep: list[str] = []
        for name in sorted(dirnames):
            lower = name.lower()
            if name.startswith(".") or lower in _SOURCE_SKIP_DIRS:
                continue
            rel_child = f"{rel_dir}/{name}" if rel_dir else name
            if tasks_rel and (rel_child == tasks_rel or rel_child.startswith(tasks_rel + "/")):
                continue
            keep.append(name)
        dirnames[:] = keep
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            lower = name.lower()
            is_manifest = (lower in _MANIFEST_NAMES_LOWER
                           or lower.endswith(_MANIFEST_SUFFIXES))
            is_source = Path(name).suffix.lower() in _SOURCE_EXTENSIONS
            if not is_manifest and not is_source:
                continue
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if is_manifest:
                if len(result["manifests"]) < _MAX_SOURCE_SAMPLES:
                    result["manifests"].append(rel)
            else:
                result["source_count"] += 1
                if len(result["source_files"]) < _MAX_SOURCE_SAMPLES:
                    result["source_files"].append(rel)
            scanned += 1
            if scanned >= _MAX_SOURCE_SCAN_FILES:
                stop = True
                break
        if stop:
            break
    result["has_source"] = bool(result["manifests"] or result["source_count"])
    return result


def _has_manifest(path: Path) -> bool:
    try:
        if any((path / name).is_file() for name in _MANIFESTS):
            return True
        # 非常规 manifest：.NET 工程、Ruby gemspec、Xcode 工程目录
        for pattern in ("*.csproj", "*.sln", "*.gemspec", "*.xcodeproj", "*.xcworkspace"):
            if any(path.glob(pattern)):
                return True
        return False
    except OSError:
        return False


def _is_flutter_project(path: Path) -> bool:
    pubspec = path / "pubspec.yaml"
    if not pubspec.is_file():
        return False
    text = _read(pubspec).lower()
    return "sdk: flutter" in text or "flutter:" in text or "flutter_test" in text


def _gradle_text(path: Path) -> str:
    files = (path / "build.gradle", path / "build.gradle.kts",
             path / "app" / "build.gradle", path / "app" / "build.gradle.kts")
    return "\n".join(_read(f).lower() for f in files if f.is_file())


def _is_android_project(path: Path) -> bool:
    if (path / "AndroidManifest.xml").is_file():
        return True
    text = _gradle_text(path)
    return "com.android.application" in text or "com.android.library" in text


def _manifest_dirs(path: Path) -> list[tuple[str, Path]]:
    """按广度优先找出根目录及嵌套子目录中的项目清单。

    返回 [(相对路径, 目录)]；根目录的相对路径为空串。最多扫描 200 个目录、
    最多返回 12 个项目目录，覆盖常见的 `frontend/`、`backend/`、
    `packages/*` 嵌套仓库/单仓多项目结构。
    """
    found: list[tuple[str, Path]] = []
    queue: deque[tuple[Path, int, str]] = deque([(path, 0, "")])
    scanned = 0
    while queue and scanned < _MAX_SCAN_DIRS and len(found) < _MAX_PROJECT_DIRS:
        current, depth, rel = queue.popleft()
        scanned += 1
        if _has_manifest(current):
            found.append((rel, current))
        if depth >= _MAX_SCAN_DEPTH:
            continue
        skip_names = _SKIP_DIRS
        if _is_flutter_project(current):
            skip_names = skip_names | _FLUTTER_PLATFORM_DIRS
        if _is_android_project(current):
            skip_names = skip_names | _GRADLE_MODULE_DIRS
        try:
            children = sorted(
                (d for d in current.iterdir()
                 if d.is_dir() and not d.is_symlink()
                 and not d.name.startswith(".")
                 and d.name.lower() not in skip_names),
                key=lambda d: d.name.lower(),
            )
        except OSError:
            continue
        for child in children:
            child_rel = f"{rel}/{child.name}" if rel else child.name
            queue.append((child, depth + 1, child_rel))
    return found


def probe_project(path: Path) -> dict[str, str]:
    """返回 {"stack", "run", "test"} 三个字段；探测不到的值为空串。

    根目录没有 manifest 时继续扫描嵌套子目录（常见于父仓库 + gitlink 子仓库、
    monorepo）。多目录结果用 `目录: 内容` 标注，便于写进 AGENT.md。
    """
    stack: list[str] = []
    run: list[str] = []
    test: list[str] = []
    for rel, project_dir in _manifest_dirs(path):
        dir_stack: list[str] = []
        dir_run: list[str] = []
        dir_test: list[str] = []
        for prober in _PROBERS:
            prober(project_dir, dir_stack, dir_run, dir_test)
        if not (dir_stack or dir_run or dir_test):
            continue
        prefix = f"{rel}: " if rel else ""
        if dir_stack:
            stack.append(prefix + "; ".join(dir_stack))
        if dir_run:
            run.append(prefix + " / ".join(dir_run))
        if dir_test:
            test.append(prefix + " / ".join(dir_test))
    return {"stack": "; ".join(stack), "run": "; ".join(run), "test": "; ".join(test)}


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _probe_node(path: Path, stack: list[str], run: list[str], test: list[str]) -> None:
    if not (path / "package.json").is_file():
        return
    try:
        data = json.loads(_read(path / "package.json"))
    except ValueError:
        data = {}
    deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
    dep_keys = {k.lower() for k in deps}
    frameworks = [fw for key, fw in _NODE_FRAMEWORKS
                  if any(key in k for k in dep_keys)]
    scripts = data.get("scripts") or {}
    if (path / "pnpm-lock.yaml").is_file():
        pm = "pnpm"
    elif (path / "yarn.lock").is_file():
        pm = "yarn"
    else:
        pm = "npm"
    stack.append("Node.js" + (f" ({', '.join(frameworks)})" if frameworks else ""))
    if "test" in scripts:
        test.append(f"{pm} test")
    if "dev" in scripts:
        run.append(f"{pm} run dev")
    elif "start" in scripts:
        run.append(f"{pm} start")


def _probe_python(path: Path, stack: list[str], run: list[str], test: list[str]) -> None:
    manifests = [p for p in (path / "pyproject.toml", path / "requirements.txt",
                             path / "setup.py", path / "uv.lock") if p.is_file()]
    if not manifests:
        return
    text = "\n".join(_read(p).lower() for p in manifests)
    frameworks = [fw for key, fw in _PY_FRAMEWORKS if key in text]
    stack.append("Python" + (f" ({', '.join(frameworks)})" if frameworks else ""))
    if "pytest" in text or (path / "tests").is_dir():
        test.append("pytest")
    else:
        test.append("python -m unittest discover")
    if "django" in text and (path / "manage.py").is_file():
        run.append("python manage.py runserver")
    elif (path / "uv.lock").is_file():
        run.append("uv run <entry>")


def _probe_rust(path: Path, stack: list[str], run: list[str], test: list[str]) -> None:
    if not (path / "Cargo.toml").is_file():
        return
    stack.append("Rust")
    run.append("cargo run")
    test.append("cargo test")


def _probe_go(path: Path, stack: list[str], run: list[str], test: list[str]) -> None:
    if not (path / "go.mod").is_file():
        return
    stack.append("Go")
    run.append("go run .")
    test.append("go test ./...")


def _probe_dotnet(path: Path, stack: list[str], run: list[str], test: list[str]) -> None:
    try:
        has_csproj = any(path.glob("*.csproj")) or any(path.glob("*.sln"))
    except OSError:
        has_csproj = False
    if not has_csproj:
        return
    stack.append(".NET")
    test.append("dotnet test")
    if any(path.glob("*.csproj")):
        run.append("dotnet run")
    else:
        run.append("dotnet build")


def _probe_java(path: Path, stack: list[str], run: list[str], test: list[str]) -> None:
    pom = path / "pom.xml"
    if pom.is_file():
        text = _read(pom).lower()
        if "kotlin" in text:
            stack.append("Kotlin (Maven)")
        elif "spring-boot" in text:
            stack.append("Java (Maven, Spring Boot)")
        else:
            stack.append("Java (Maven)")
        if "spring-boot" in text:
            run.append("mvn spring-boot:run")
        test.append("mvn test")
        return
    gradle_files = [f for f in (path / "build.gradle", path / "build.gradle.kts")
                    if f.is_file()]
    if not gradle_files:
        return
    text = _gradle_text(path)
    android = _is_android_project(path)
    kotlin = "org.jetbrains.kotlin" in text or "kotlin(" in text
    if android:
        stack.append("Android (Kotlin)" if kotlin else "Android (Java)")
    elif kotlin:
        stack.append("Kotlin (Gradle)")
    else:
        stack.append("Java (Gradle)")
    test.append("gradle test")
    if android:
        return
    if "spring-boot" in text:
        run.append("gradle bootRun")
    elif "application" in text or "mainclass" in text:
        run.append("gradle run")


def _probe_cmake(path: Path, stack: list[str], run: list[str], test: list[str]) -> None:
    if not (path / "CMakeLists.txt").is_file():
        return
    stack.append("C/C++ (CMake)")
    test.append("ctest")
    # C++ 项目入口不固定，run 留空


def _probe_php(path: Path, stack: list[str], run: list[str], test: list[str]) -> None:
    if not (path / "composer.json").is_file():
        return
    try:
        data = json.loads(_read(path / "composer.json"))
    except ValueError:
        data = {}
    require = {k.lower() for k in (data.get("require") or {})}
    frameworks = [fw for key, fw in _PHP_FRAMEWORKS
                  if any(key in k for k in require)]
    stack.append("PHP" + (f" ({', '.join(frameworks)})" if frameworks else ""))
    scripts = data.get("scripts") or {}
    if "test" in scripts:
        test.append("composer test")
    if "dev" in scripts:
        run.append("composer dev")
    elif "start" in scripts:
        run.append("composer start")


def _probe_ruby(path: Path, stack: list[str], run: list[str], test: list[str]) -> None:
    gemfile = path / "Gemfile"
    gemspecs = sorted(path.glob("*.gemspec"))
    rakefile = path / "Rakefile"
    if not (gemfile.is_file() or gemspecs or rakefile.is_file()):
        return
    sources = [gemfile, *gemspecs, rakefile]
    text = "\n".join(_read(p).lower() for p in sources if p.is_file())
    frameworks = [fw for key, fw in _RUBY_FRAMEWORKS if key in text]
    stack.append("Ruby" + (f" ({', '.join(frameworks)})" if frameworks else ""))
    if (path / "bin" / "rails").is_file() or "rails" in text:
        run.append("bundle exec rails server")
    elif (path / "config.ru").is_file():
        run.append("bundle exec rackup")
    if "rspec" in text or (path / "spec").is_dir():
        test.append("bundle exec rspec")
    elif "rails" in text:
        test.append("bundle exec rails test")
    else:
        test.append("bundle exec rake test")


def _probe_dart(path: Path, stack: list[str], run: list[str], test: list[str]) -> None:
    pubspec = path / "pubspec.yaml"
    if not pubspec.is_file():
        return
    text = _read(pubspec).lower()
    flutter = "sdk: flutter" in text or "flutter:" in text or "flutter_test" in text
    stack.append("Dart (Flutter)" if flutter else "Dart")
    run.append("flutter run" if flutter else "dart run")
    test.append("flutter test" if flutter else "dart test")


def _probe_swift(path: Path, stack: list[str], run: list[str], test: list[str]) -> None:
    package = path / "Package.swift"
    has_xcode = any(path.glob("*.xcodeproj")) or any(path.glob("*.xcworkspace"))
    podfile = path / "Podfile"
    if not (package.is_file() or has_xcode or podfile.is_file()):
        return
    if package.is_file():
        stack.append("Swift (SwiftPM)")
        run.append("swift run")
        test.append("swift test")
    if has_xcode:
        stack.append("Xcode (Swift/ObjC)")
    if podfile.is_file():
        stack.append("CocoaPods")


def _probe_scala(path: Path, stack: list[str], run: list[str], test: list[str]) -> None:
    if (path / "build.sbt").is_file():
        stack.append("Scala (sbt)")
        run.append("sbt run")
        test.append("sbt test")
    elif (path / "build.sc").is_file():
        stack.append("Scala (Mill)")
        run.append("./mill run")
        test.append("./mill test")


def _probe_elixir(path: Path, stack: list[str], run: list[str], test: list[str]) -> None:
    mix = path / "mix.exs"
    if not mix.is_file():
        return
    text = _read(mix).lower()
    if "phoenix" in text:
        stack.append("Elixir (Phoenix)")
        run.append("mix phx.server")
    else:
        stack.append("Elixir (Mix)")
        run.append("mix run --no-halt")
    test.append("mix test")


_PROBERS = (_probe_node, _probe_python, _probe_rust, _probe_go,
            _probe_dotnet, _probe_java, _probe_cmake, _probe_php,
            _probe_ruby, _probe_dart, _probe_swift, _probe_scala, _probe_elixir)
