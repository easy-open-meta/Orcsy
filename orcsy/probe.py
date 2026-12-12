"""静态探测项目的技术栈与常用命令，用于自动填充 AGENT.md 的 Project 节。

只读 manifest 文件（package.json / pyproject.toml / Cargo.toml / go.mod 等），
不执行任何命令、不扫描源码内容，零 token、确定性强。探测不到就留空，
由开发者手填——宁可留白也不瞎猜。
"""

from __future__ import annotations

import json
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

# 嵌套仓库/单仓多项目：最多向下扫 3 层，避免拖慢新建项目时的防抖探测。
# 跳过依赖、构建产物、任务目录与隐藏目录；symlink 不跟随，防止环路。
_MAX_SCAN_DEPTH = 3
_MAX_SCAN_DIRS = 200
_MAX_PROJECT_DIRS = 12
_SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__",
    "dist", "build", "target", "vendor", "coverage", ".next", ".nuxt",
    "tasks", "runs", ".idea", ".vscode", "bin", "obj",
}
_MANIFESTS = {
    "package.json", "pyproject.toml", "requirements.txt", "setup.py", "uv.lock",
    "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "build.gradle.kts",
    "CMakeLists.txt", "composer.json",
}


def _has_manifest(path: Path) -> bool:
    try:
        if any((path / name).is_file() for name in _MANIFESTS):
            return True
        # .NET 的 manifest 是 *.csproj / *.sln
        return any(path.glob("*.csproj")) or any(path.glob("*.sln"))
    except OSError:
        return False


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
        try:
            children = sorted(
                (d for d in current.iterdir()
                 if d.is_dir() and not d.is_symlink()
                 and not d.name.startswith(".")
                 and d.name.lower() not in _SKIP_DIRS),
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
    if (path / "pom.xml").is_file():
        stack.append("Java (Maven)")
        test.append("mvn test")
    elif (path / "build.gradle").is_file() or (path / "build.gradle.kts").is_file():
        stack.append("Java (Gradle)")
        test.append("gradle test")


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


_PROBERS = (_probe_node, _probe_python, _probe_rust, _probe_go,
            _probe_dotnet, _probe_java, _probe_cmake, _probe_php)
