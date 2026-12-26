"""质量门确定性检查：文件扫描、依赖/重复块/复杂度/离线密钥/CVE 发现与保留。"""

from __future__ import annotations

import ast
import fnmatch
import json
import re
import tomllib
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from orcsy.git.ops import Git, GitError

MAX_FILE_BYTES = 512 * 1024        # 超过不参与检查（避免锁文件/压缩产物）
MAX_FILES = 300                    # 单次最多检查的变更文件数
DUPLICATE_BLOCK_LINES = 8
MAX_DUPLICATE_ISSUES = 10
COMPLEXITY_ABS = 40
COMPLEXITY_DELTA = 15
# 证据保留量：单次门禁最多保留的问题条数（按严重度优先）。超出的问题仍计入
# verdict 与汇总计数，只是不写进 result.issues/工件，避免大仓库密钥扫描或
# CVE 命中把质量门/安全审查证据撑到不可读。
MAX_FINDINGS_RETAINED = 200
_FINDING_ORDER = {"blocker": 0, "major": 1, "minor": 2}
_PY_SUFFIXES = {".py", ".pyi"}
_JS_SUFFIXES = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue"}
_SKIP_DIRS = {"node_modules", "dist", "build", "out", "vendor", "__pycache__",
              ".venv", "venv", ".git", "coverage"}
# 常见「导入名 ≠ 发行包名」映射，避免把合法依赖误判为幻觉
_IMPORT_TO_DIST = {
    "yaml": "pyyaml",
    "PIL": "pillow",
    "cv2": "opencv-python",
    "sklearn": "scikit-learn",
    "bs4": "beautifulsoup4",
    "dateutil": "python-dateutil",
    "dotenv": "python-dotenv",
    "jwt": "pyjwt",
    "OpenSSL": "pyopenssl",
    "serial": "pyserial",
    "gi": "pygobject",
    "pkg_resources": "setuptools",
}
_JS_IMPORT_RE = re.compile(
    r"""(?:import\s+(?:[^'"]*?\s+from\s+)?|require\s*\(\s*|import\s*\(\s*)['"]([^'"]+)['"]""")
_JS_FLOAT_RE = re.compile(r"^\s*(fetch|new\s+Promise)\s*\(", re.IGNORECASE)
_PY_ASYNC_NAMES = {"create_task", "ensure_future"}
@dataclass
class QualityIssue:
    """一条确定性检查问题。severity: blocker / major / minor。"""

    rule: str
    severity: str
    file: str
    line: int | None
    message: str
    evidence: str = ""

    def to_dict(self) -> dict:
        return {
            "rule": self.rule,
            "severity": self.severity,
            "file": self.file,
            "line": self.line,
            "message": self.message,
            "evidence": self.evidence,
        }
@dataclass
class QualityResult:
    """一次质量门的汇总。verdict: pass / fail / skipped / error。"""

    verdict: str
    issues: list[QualityIssue] = field(default_factory=list)
    summary: str = ""
    checked_files: int = 0
    error: str = ""
    # 各检查项的显式状态（尤其联网类检查：未执行必须写明原因，不能假装通过）
    checks: dict[str, dict] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return self.verdict == "pass"

    def blocking_issues(self, fail_on: str = "major") -> list[QualityIssue]:
        allow = {"blocker"} if fail_on == "blocker" else {"blocker", "major"}
        return [i for i in self.issues if i.severity in allow]

    def to_dict(self) -> dict:
        return {
            "verdict": self.verdict,
            "summary": self.summary,
            "error": self.error,
            "checked_files": self.checked_files,
            "issues": [i.to_dict() for i in self.issues],
            "checks": dict(self.checks),
        }
def _norm_dist(name: str) -> str:
    raw = re.split(r"[<>=!~;\[\s]", str(name or ""), maxsplit=1)[0].strip().lower()
    return raw.replace("_", "-").replace(".", "-")
def _py_manifest_modules(root: Path) -> tuple[set[str], bool]:
    """从 pyproject/requirements 收集允许的发行包名（含导入名变体）。"""
    allowed: set[str] = set()
    found = False
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        found = True
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            data = {}
        deps: list[str] = []
        project = data.get("project") or {}
        deps.extend(project.get("dependencies") or [])
        for group in (project.get("optional-dependencies") or {}).values():
            deps.extend(group or [])
        for group in (data.get("dependency-groups") or {}).values():
            for item in group or []:
                if isinstance(item, str):
                    deps.append(item)
        poetry = (data.get("tool") or {}).get("poetry") or {}
        deps.extend((poetry.get("dependencies") or {}).keys())
        deps.extend((poetry.get("dev-dependencies") or {}).keys())
        for group in (poetry.get("group") or {}).values():
            if isinstance(group, dict):
                deps.extend((group.get("dependencies") or {}).keys())
        if deps:
            found = True
        for dep in deps:
            dist = _norm_dist(dep)
            if dist and dist not in ("python",):
                allowed.add(dist)
                allowed.add(dist.replace("-", "_"))
    for req_file in root.glob("requirements*.txt"):
        try:
            lines = req_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        found = True
        for line in lines:
            line = line.split("#", 1)[0].strip()
            if not line or line.startswith(("-", "git+", "http")):
                continue
            dist = _norm_dist(line)
            if dist:
                allowed.add(dist)
                allowed.add(dist.replace("-", "_"))
    return allowed, found
def _local_python_modules(root: Path) -> set[str]:
    names: set[str] = set()
    for base in (root, root / "src"):
        if not base.is_dir():
            continue
        try:
            entries = list(base.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith(".") or entry.name in _SKIP_DIRS:
                continue
            if entry.is_file() and entry.suffix in _PY_SUFFIXES and entry.stem != "__init__":
                names.add(entry.stem)
            elif entry.is_dir() and (
                    (entry / "__init__.py").is_file() or any(entry.glob("*.py"))):
                names.add(entry.name)
    return names
def _py_imports(text: str) -> set[str]:
    tree = ast.parse(text)
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mods.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                mods.add(node.module.split(".")[0])
    return mods
def _py_floating_async(text: str) -> list[tuple[int, str]]:
    tree = ast.parse(text)
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
            continue
        func = node.value.func
        name = (func.attr if isinstance(func, ast.Attribute)
                else func.id if isinstance(func, ast.Name) else "")
        if name in _PY_ASYNC_NAMES:
            out.append((getattr(node, "lineno", 0), name))
    return out
def _py_complexities(text: str) -> dict[str, int]:
    tree = ast.parse(text)
    out: dict[str, int] = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        score = 1
        for child in ast.walk(node):
            if isinstance(child, (ast.If, ast.For, ast.AsyncFor, ast.While,
                                  ast.ExceptHandler, ast.IfExp)):
                score += 1
            elif isinstance(child, ast.BoolOp):
                score += max(1, len(child.values) - 1)
        out.setdefault(node.name, score)
    return out
def _js_imports(text: str) -> set[str]:
    return {m.group(1) for m in _JS_IMPORT_RE.finditer(text)}
def _js_specifier_package(spec: str) -> str | None:
    if (spec.startswith((".", "/", "node:", "http:", "https:", "@/", "~/", "#"))):
        return None
    if spec.startswith("@"):
        parts = spec.split("/")
        return "/".join(parts[:2]) if len(parts) >= 2 else None
    return spec.split("/")[0]
def _nearest_package_json(path: Path, root: Path) -> Path | None:
    cur = path.parent
    while True:
        pkg = cur / "package.json"
        if pkg.is_file():
            return pkg
        if cur == root:
            return None
        parent = cur.parent
        if parent == cur:
            return None
        cur = parent
def _js_manifest_deps(pkg_path: Path) -> tuple[set[str], bool]:
    try:
        data = json.loads(pkg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set(), False
    deps: set[str] = set()
    for key in ("dependencies", "devDependencies", "peerDependencies",
                "optionalDependencies"):
        deps.update((data.get(key) or {}).keys())
    return {d.lower() for d in deps}, bool(deps) or bool(data.get("name"))
def _duplicate_blocks(text: str) -> list[tuple[int, int]]:
    """返回 (首次行号, 重复行号) 列表；窗口内代码规范化后比对。"""
    norm: list[tuple[int, str]] = []
    for idx, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith(("#", "//", "/*", "*", "--")):
            continue
        if re.match(r"^(import|from|using|#include|require)\b", s):
            continue
        norm.append((idx, s))
    first: dict[tuple[str, ...], int] = {}
    out: list[tuple[int, int]] = []
    for i in range(len(norm) - DUPLICATE_BLOCK_LINES + 1):
        key = tuple(s for _, s in norm[i:i + DUPLICATE_BLOCK_LINES])
        j = first.get(key)
        if j is None:
            first[key] = i
            continue
        if i < j + DUPLICATE_BLOCK_LINES:
            continue
        out.append((norm[j][0], norm[i][0]))
        if len(out) >= MAX_DUPLICATE_ISSUES:
            break
    return out
def _is_excluded(rel: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(rel, pat) for pat in patterns)
def _git_file(repo: Git, ref: str, rel: str) -> str:
    try:
        return repo.run("show", f"{ref}:{rel}", check=False)
    except GitError:
        return ""
def _collect_dependencies(root: Path) -> list[tuple[str, str, str]]:
    """收集可审计的锁定版本依赖：PyPI（pyproject/requirements）与 npm。"""
    out: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()

    def add(eco: str, name: str, version: str) -> None:
        name = str(name or "").strip()
        version = str(version or "").strip().lstrip("=~^<>")
        if not name or not re.match(r"^\d", version):
            return
        key = (eco, name.lower(), version)
        if key not in seen:
            seen.add(key)
            out.append((eco, name, version))

    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            data = {}
        deps = list((data.get("project") or {}).get("dependencies") or [])
        for group in ((data.get("project") or {}).get("optional-dependencies") or {}).values():
            deps.extend(group or [])
        for raw in deps:
            m = re.match(r"^\s*([A-Za-z0-9_.-]+)\s*(?:==|===)\s*([0-9][^,;\s]*)", str(raw))
            if m:
                add("PyPI", m.group(1), m.group(2))
    for req in root.glob("requirements*.txt"):
        try:
            lines = req.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            clean = line.split("#", 1)[0].strip()
            m = re.match(r"^([A-Za-z0-9_.-]+)\s*==\s*([0-9][^,;\s]*)", clean)
            if m:
                add("PyPI", m.group(1), m.group(2))
    for pkg in [root / "package.json", *root.glob("*/package.json")]:
        if not pkg.is_file() or "node_modules" in pkg.parts:
            continue
        try:
            data = json.loads(pkg.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for key in ("dependencies", "devDependencies", "peerDependencies",
                    "optionalDependencies"):
            for name, version in (data.get(key) or {}).items():
                add("npm", name, str(version))
    return out
def _offline_cve_findings(root: Path, rel: str) -> list[dict]:
    """读取用户提供的离线 CVE 快照；只允许项目内相对路径。"""
    path = (root / rel).resolve()
    try:
        path.relative_to(root.resolve())
    except ValueError:
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    findings = data.get("findings") if isinstance(data, dict) else None
    if isinstance(findings, list):
        return [f for f in findings if isinstance(f, dict)]
    out: list[dict] = []
    if isinstance(data, dict):
        for eco, packages in data.items():
            if not isinstance(packages, dict):
                continue
            for name, versions in packages.items():
                if not isinstance(versions, dict):
                    continue
                for version, vulns in versions.items():
                    for vuln in (vulns if isinstance(vulns, list) else []):
                        if isinstance(vuln, dict):
                            out.append({"ecosystem": eco, "package": name,
                                        "version": version,
                                        "id": vuln.get("id") or "",
                                        "summary": vuln.get("summary") or ""})
    return out
def _online_cve_findings(deps: list[tuple[str, str, str]]) -> tuple[list[dict], str]:
    """调用 OSV batch API；返回 (findings, error)。无锁定版本时不发请求。"""
    if not deps:
        return [], ""
    payload = {"queries": [
        {"package": {"name": name, "ecosystem": eco}, "version": version}
        for eco, name, version in deps
    ]}
    req = urllib.request.Request(
        "https://api.osv.dev/v1/querybatch",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8") or "{}")
    except (urllib.error.URLError, OSError, ValueError) as e:
        return [], str(e)
    findings: list[dict] = []
    for (eco, name, version), result in zip(
            deps, data.get("results") or [], strict=False):
        if not isinstance(result, dict):
            continue
        for vuln in result.get("vulns") or []:
            if not isinstance(vuln, dict):
                continue
            findings.append({
                "ecosystem": eco, "package": name, "version": version,
                "id": str(vuln.get("id") or ""),
                "summary": str(vuln.get("summary") or "")[:300],
            })
    return findings, ""
def _retain_findings(issues: list[QualityIssue],
                     limit: int = MAX_FINDINGS_RETAINED
                     ) -> tuple[list[QualityIssue], int]:
    """按严重度优先裁剪保留的问题清单；返回 (保留列表, 未列出条数)。

    同级保持原顺序（已按文件/行号排序），保证证据稳定可复现。
    """
    if limit <= 0 or len(issues) <= limit:
        return issues, 0
    indexed = list(enumerate(issues))
    indexed.sort(key=lambda pair: (_FINDING_ORDER.get(pair[1].severity, 3), pair[0]))
    kept = sorted(indexed[:limit], key=lambda pair: pair[0])
    return [issue for _idx, issue in kept], len(issues) - limit


__all__ = [
    "MAX_FILE_BYTES",
    "MAX_FILES",
    "DUPLICATE_BLOCK_LINES",
    "MAX_DUPLICATE_ISSUES",
    "COMPLEXITY_ABS",
    "COMPLEXITY_DELTA",
    "MAX_FINDINGS_RETAINED",
    "_FINDING_ORDER",
    "_PY_SUFFIXES",
    "_JS_SUFFIXES",
    "_SKIP_DIRS",
    "_IMPORT_TO_DIST",
    "_JS_IMPORT_RE",
    "_JS_FLOAT_RE",
    "_PY_ASYNC_NAMES",
    "QualityIssue",
    "QualityResult",
    "_norm_dist",
    "_py_manifest_modules",
    "_local_python_modules",
    "_py_imports",
    "_py_floating_async",
    "_py_complexities",
    "_js_imports",
    "_js_specifier_package",
    "_nearest_package_json",
    "_js_manifest_deps",
    "_duplicate_blocks",
    "_is_excluded",
    "_git_file",
    "_collect_dependencies",
    "_offline_cve_findings",
    "_online_cve_findings",
    "_retain_findings",
]
