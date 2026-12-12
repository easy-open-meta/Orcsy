"""确定性质量门（VAL-01）：在 LLM 审查之前拦截 AI 漂移问题。

首版规则（可复现、不依赖模型判断）：
- hallucinated_import：变更文件新增了对 manifest（pyproject/requirements/package.json）
  中不存在、且不是标准库/本地模块的依赖导入；
- floating_async：Python 中作为独立语句调用 ``asyncio.create_task`` /
  ``ensure_future``（未 await/未保存句柄），JS/TS 中单行 ``fetch(...)`` /
  ``new Promise(...)`` 表达式语句（未 await/return/赋值/链式处理）；
- duplicate_block：变更文件内出现重复的 8 行代码块（次要问题，默认不阻断）；
- complexity_jump：Python 函数复杂度大幅上升（次要问题，默认不阻断）；
- secret_leak：变更文件中出现高置信格式的明文密钥/令牌（阻断，只报类别与
  脱敏预览，绝不记录完整凭据）。

设计边界：
- 只检查**新增**的导入/异步调用（与基准分支内容对比），避免把存量问题算到本次变更；
- 首版支持 Python 与 JS/TS（含 .vue）；Go/C#/Java 等规则后续接入；
- 没有 manifest 时不判定“幻觉依赖”（无法证明），宁缺勿滥；
- 输出按文件/行号排序，可直接作为审查证据并进运行台账。
"""

from __future__ import annotations

import ast
import fnmatch
import json
import re
import sys
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .config import ProjectQualityConfig
from .git_ops import Git, GitError
from .masking import find_secrets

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


def run_security_audit(cfg: ProjectQualityConfig | None, *, work_root: Path,
                       changed_files: list[str], repo: Git | None = None,
                       stop_event=None, fail_on: str | None = None) -> QualityResult:
    """独立安全审查轮（确定性）：密钥扫描 + 可选依赖 CVE。

    不调用模型；默认在 AI 审查前执行。cfg=None 时只做密钥扫描（CVE 关闭）。
    fail_on 覆盖项目质量门的 fail_on（安全门默认 major：密钥 + CVE 阻断；
    设为 blocker 时 CVE 只留证据不阻断）。
    """
    cfg = cfg or ProjectQualityConfig(enabled=True, cve_mode="off")
    files = [f for f in (changed_files or [])
             if f and not _is_excluded(f, cfg.exclude)][:MAX_FILES]
    issues: list[QualityIssue] = []
    checks: dict[str, dict] = {
        "secret_scan": {"status": "pass", "detail": "未发现高置信明文凭据"},
        "dependency_cve": {"status": "not_run", "detail": "未启用依赖 CVE 审计"},
    }
    checked = 0
    secret_hits = 0
    for rel in files:
        if stop_event is not None and stop_event.is_set():
            return QualityResult(verdict="error", summary="任务已停止，安全审查取消",
                                 error="任务已停止，安全审查取消", issues=issues,
                                 checked_files=checked, checks=checks)
        path = (work_root / rel).resolve()
        try:
            path.relative_to(work_root.resolve())
        except ValueError:
            continue
        if not path.is_file():
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            raw = path.read_bytes()
            if b"\x00" in raw[:8192]:
                continue
            text = raw.decode("utf-8", errors="replace")
        except OSError:
            continue
        checked += 1
        for finding in find_secrets(text):
            secret_hits += 1
            issues.append(QualityIssue(
                rule="secret_leak", severity="blocker", file=rel,
                line=finding["line"],
                message=f"疑似 {finding['category']} 明文泄露（{finding['preview']}）；"
                        "请改用环境变量/密钥管理，并轮换已提交的凭据",
                evidence=finding["category"]))
    if secret_hits:
        checks["secret_scan"] = {
            "status": "fail",
            "detail": f"发现 {secret_hits} 处高置信明文凭据",
        }
    if cfg.cve_mode == "offline":
        findings = _offline_cve_findings(work_root, cfg.cve_snapshot)
        checks["dependency_cve"] = {
            "status": "fail" if findings else "pass",
            "detail": (f"离线快照：{len(findings)} 条命中" if findings
                       else "离线快照：未发现已知漏洞"),
        }
        for f in findings:
            issues.append(QualityIssue(
                rule="dependency_cve", severity="major", file="", line=None,
                message=(f"{f.get('package')} {f.get('version')}（{f.get('ecosystem')}）"
                         f"命中 {f.get('id') or '已知漏洞'}："
                         f"{str(f.get('summary') or '')[:200]}"),
                evidence=str(f.get("id") or "")))
    elif cfg.cve_mode in ("auto", "online"):
        deps = _collect_dependencies(work_root)
        if deps:
            findings, err = _online_cve_findings(deps)
            if err:
                checks["dependency_cve"] = {
                    "status": "not_run", "detail": f"OSV 查询失败（{err[:160]}）"}
            else:
                checks["dependency_cve"] = {
                    "status": "fail" if findings else "pass",
                    "detail": (f"OSV：{len(findings)} 条依赖漏洞" if findings
                               else "OSV：未发现已知漏洞")}
                for f in findings:
                    issues.append(QualityIssue(
                        rule="dependency_cve", severity="major", file="", line=None,
                        message=(f"{f.get('package')} {f.get('version')}"
                                 f"（{f.get('ecosystem')}）命中 "
                                 f"{f.get('id') or '已知漏洞'}："
                                 f"{str(f.get('summary') or '')[:200]}"),
                        evidence=str(f.get("id") or "")))
        else:
            checks["dependency_cve"] = {
                "status": "not_run", "detail": "未找到锁定版本依赖"}
    blocking = [i for i in issues
                if i.severity in ({"blocker"}
                                  if (fail_on or cfg.fail_on) == "blocker"
                                  else {"blocker", "major"})]
    verdict = "fail" if blocking else "pass"
    kinds: dict[str, int] = {}
    for issue in blocking:
        kinds[issue.rule] = kinds.get(issue.rule, 0) + 1
    if blocking:
        summary = ("安全审查未通过："
                   + "、".join(f"{k} {v}" for k, v in sorted(kinds.items())))
    else:
        extra = f"，{len(issues)} 条非阻断提示" if issues else ""
        summary = f"安全审查通过（{checked} 个变更文件{extra}）"
    issues, omitted = _retain_findings(issues)
    if omitted:
        summary += (f"；证据仅保留前 {len(issues)} 条（按严重度优先），"
                    f"另有 {omitted} 条未列出")
    return QualityResult(verdict=verdict, issues=issues, summary=summary,
                         checked_files=checked, checks=checks)


def run_quality_gate(cfg: ProjectQualityConfig | None, *, work_root: Path,
                     changed_files: list[str], base_ref: str = "",
                     repo: Git | None = None,
                     stop_event=None) -> QualityResult:
    """对变更文件执行确定性规则；不抛异常，所有失败都体现在结果里。"""
    if cfg is None or not cfg.enabled:
        return QualityResult(
            verdict="skipped", summary="未启用确定性质量门",
            checks={"secret_scan": {"status": "skipped", "detail": "质量门未启用"},
                    "dependency_cve": {"status": "not_run",
                                       "detail": "质量门未启用，未执行联网 CVE 审计"}})
    if repo is None:
        return QualityResult(
            verdict="skipped", summary="非 git 项目暂不支持确定性质量门",
            checks={"secret_scan": {"status": "skipped", "detail": "非 git 项目"},
                    "dependency_cve": {"status": "not_run",
                                       "detail": "非 git 项目，未执行联网 CVE 审计"}})

    files = [f for f in (changed_files or [])
             if f and not _is_excluded(f, cfg.exclude)][:MAX_FILES]
    issues: list[QualityIssue] = []
    checked = 0
    secret_hits = 0
    # 检查项状态：联网类检查不执行时必须显式留痕，避免读者把「没报错」当「没问题」
    checks: dict[str, dict] = {
        "secret_scan": {"status": "pass", "detail": "未发现高置信明文凭据"},
        "dependency_cve": {
            "status": "not_run",
            "detail": "质量门不发起网络请求；如需依赖 CVE 审计，"
                      "请在项目 ci 中配置 pip-audit / npm audit 等步骤",
        },
    }
    py_allowed, py_manifest = _py_manifest_modules(work_root)
    py_local = _local_python_modules(work_root)
    stdlib = set(getattr(sys, "stdlib_module_names", set()))
    js_deps_cache: dict[Path, tuple[set[str], bool]] = {}

    # 依赖 CVE 审计：off 默认不联网；offline 只读项目内快照；online/auto 调 OSV。
    cve_findings: list[dict] = []
    if cfg.cve_mode == "offline":
        cve_findings = _offline_cve_findings(work_root, cfg.cve_snapshot)
        if cfg.cve_snapshot and (work_root / cfg.cve_snapshot).is_file():
            checks["dependency_cve"] = {
                "status": "fail" if cve_findings else "pass",
                "detail": (f"离线快照：{len(cve_findings)} 条命中"
                           if cve_findings else "离线快照：未发现已知漏洞"),
            }
        else:
            checks["dependency_cve"] = {
                "status": "not_run",
                "detail": f"离线 CVE 快照不存在：{cfg.cve_snapshot}",
            }
    elif cfg.cve_mode in ("auto", "online"):
        locked_deps = _collect_dependencies(work_root)
        if not locked_deps:
            checks["dependency_cve"] = {
                "status": "not_run",
                "detail": "未找到锁定版本依赖（需要 == 精确版本）",
            }
        else:
            cve_findings, err = _online_cve_findings(locked_deps)
            if err:
                checks["dependency_cve"] = {
                    "status": "not_run",
                    "detail": f"OSV 查询失败（{err[:160]}）；可改用 offline 快照",
                }
            else:
                checks["dependency_cve"] = {
                    "status": "fail" if cve_findings else "pass",
                    "detail": (f"OSV：{len(cve_findings)} 条依赖漏洞"
                               if cve_findings else "OSV：未发现已知漏洞"),
                }
    for finding in cve_findings:
        issues.append(QualityIssue(
            rule="dependency_cve", severity="major", file="", line=None,
            message=(f"{finding.get('package')} {finding.get('version')}"
                     f"（{finding.get('ecosystem')}）命中 "
                     f"{finding.get('id') or '已知漏洞'}："
                     f"{str(finding.get('summary') or '')[:200]}"),
            evidence=str(finding.get("id") or "")))

    for rel in files:
        if stop_event is not None and stop_event.is_set():
            return QualityResult(verdict="error", summary="任务已停止，质量门取消",
                                 error="任务已停止，质量门取消", issues=issues,
                                 checked_files=checked, checks=checks)
        path = (work_root / rel).resolve()
        try:
            path.relative_to(work_root.resolve())
        except ValueError:
            continue
        if not path.is_file():
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            raw = path.read_bytes()
            if b"\x00" in raw[:8192]:   # 二进制文件不参与文本规则/密钥扫描
                continue
            text = raw.decode("utf-8", errors="replace")
        except OSError:
            continue
        base = _git_file(repo, base_ref, rel) if base_ref else ""
        checked += 1
        suffix = path.suffix.lower()

        # 离线密钥扫描：所有文本类变更文件都查（不限扩展名），只报类别与行号，
        # 预览最多 4 个字符——审查证据里绝不出现完整凭据
        for finding in find_secrets(text):
            secret_hits += 1
            issues.append(QualityIssue(
                rule="secret_leak", severity="blocker", file=rel,
                line=finding["line"],
                message=f"疑似 {finding['category']} 明文泄露（{finding['preview']}）；"
                        "请改用环境变量/密钥管理，并轮换已提交的凭据",
                evidence=finding["category"]))

        if suffix in _PY_SUFFIXES:
            try:
                new_imports = _py_imports(text)
                old_imports = _py_imports(base) if base else set()
            except SyntaxError as exc:
                issues.append(QualityIssue(
                    rule="syntax_error", severity="blocker", file=rel,
                    line=getattr(exc, "lineno", None),
                    message=f"Python 语法错误，代码无法导入：{exc.msg}"))
                continue
            if py_manifest:
                for mod in sorted(new_imports - old_imports):
                    if mod in stdlib or mod in py_local or mod in py_allowed:
                        continue
                    mapped = _IMPORT_TO_DIST.get(mod, "").lower()
                    if mapped and (mapped in py_allowed
                                   or mapped.replace("-", "_") in py_allowed):
                        continue
                    if mod.replace("_", "-") in py_allowed:
                        continue
                    issues.append(QualityIssue(
                        rule="hallucinated_import", severity="blocker", file=rel,
                        line=None,
                        message=f"导入了依赖清单中不存在的模块 `{mod}`；"
                                "请在 pyproject/requirements 中声明，或改为本地/标准库实现",
                        evidence=mod))
            try:
                new_async = _py_floating_async(text)
                old_async = _py_floating_async(base) if base else []
            except SyntaxError:
                new_async, old_async = [], []
            for line_no, name in new_async[len(old_async):]:
                issues.append(QualityIssue(
                    rule="floating_async", severity="major", file=rel, line=line_no,
                    message=f"`{name}` 调用结果未被 await 或保存；异常会静默丢失，"
                            "请 await、保存句柄并处理异常，或显式说明 fire-and-forget",
                    evidence=name))
            try:
                new_cx = _py_complexities(text)
                old_cx = _py_complexities(base) if base else {}
            except SyntaxError:
                new_cx, old_cx = {}, {}
            for func, score in new_cx.items():
                before = old_cx.get(func)
                if score >= COMPLEXITY_ABS or (
                        before is not None and score - before >= COMPLEXITY_DELTA):
                    issues.append(QualityIssue(
                        rule="complexity_jump", severity="minor", file=rel, line=None,
                        message=f"函数 `{func}` 复杂度升至 {score}"
                                + (f"（原 {before}）" if before is not None else "")
                                + "，建议拆分或补充说明"))
        elif suffix in _JS_SUFFIXES:
            new_imports = _js_imports(text)
            old_imports = _js_imports(base) if base else set()
            pkg = _nearest_package_json(path, work_root.resolve())
            deps: set[str] = set()
            has_manifest = False
            if pkg is not None:
                if pkg not in js_deps_cache:
                    js_deps_cache[pkg] = _js_manifest_deps(pkg)
                deps, has_manifest = js_deps_cache[pkg]
            if has_manifest:
                for spec in sorted(new_imports - old_imports):
                    pkg_name = _js_specifier_package(spec)
                    if pkg_name is None or pkg_name.lower() in deps:
                        continue
                    issues.append(QualityIssue(
                        rule="hallucinated_import", severity="blocker", file=rel,
                        line=None,
                        message=f"导入了 package.json 中未声明的依赖 `{pkg_name}`；"
                                "请先加入 dependencies/devDependencies",
                        evidence=spec))
            old_float = len([ln for ln in base.splitlines() if _js_float_line(ln)])
            new_float = [ln for ln in text.splitlines() if _js_float_line(ln)]
            for line in new_float[old_float:]:
                issues.append(QualityIssue(
                    rule="floating_async", severity="major", file=rel, line=None,
                    message="单行 fetch/new Promise 表达式未 await/return/赋值/链式处理；"
                            "请显式处理 Promise（本规则不覆盖跨行链式调用）",
                    evidence=line.strip()[:200]))

        for first_line, repeat_line in _duplicate_blocks(text):
            issues.append(QualityIssue(
                rule="duplicate_block", severity="minor", file=rel, line=repeat_line,
                message=f"检测到与第 {first_line} 行重复的 {DUPLICATE_BLOCK_LINES} 行代码块；"
                        "请确认是否为复制粘贴导致的重复实现"))

    if secret_hits:
        checks["secret_scan"] = {
            "status": "fail",
            "detail": f"发现 {secret_hits} 处高置信明文凭据（详见 secret_leak 问题）",
        }
    issues.sort(key=lambda i: (i.file, i.line or 0, i.rule, i.message))
    blocking = [i for i in issues
                if i.severity in ({"blocker"} if cfg.fail_on == "blocker"
                                  else {"blocker", "major"})]
    issues, omitted = _retain_findings(issues)
    tail = ""
    if omitted:
        tail = (f"；证据仅保留前 {len(issues)} 条（按严重度优先），"
                f"另有 {omitted} 条未列出")
    if blocking:
        kinds: dict[str, int] = {}
        for issue in blocking:
            kinds[issue.rule] = kinds.get(issue.rule, 0) + 1
        detail = "、".join(f"{k} {v}" for k, v in sorted(kinds.items()))
        return QualityResult(verdict="fail", issues=issues,
                             summary=f"质量门未通过：{detail}{tail}",
                             checked_files=checked,
                             checks=checks)
    return QualityResult(verdict="pass", issues=issues,
                         summary=(f"质量门通过（{checked} 个变更文件，"
                                  f"{len(issues)} 条提示）{tail}"),
                         checked_files=checked, checks=checks)


def _js_float_line(line: str) -> bool:
    if not _JS_FLOAT_RE.match(line):
        return False
    lowered = line.lower()
    if any(token in lowered for token in ("await ", "return ", "=", ".then", ".catch", ".finally")):
        return False
    return True
