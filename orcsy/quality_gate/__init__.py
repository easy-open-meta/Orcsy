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

import sys
from pathlib import Path

from orcsy.config import ProjectQualityConfig
from orcsy.git.ops import Git
from orcsy.quality_gate.checks import _FINDING_ORDER as _FINDING_ORDER
from orcsy.quality_gate.checks import _IMPORT_TO_DIST as _IMPORT_TO_DIST
from orcsy.quality_gate.checks import _JS_FLOAT_RE as _JS_FLOAT_RE
from orcsy.quality_gate.checks import _JS_IMPORT_RE as _JS_IMPORT_RE
from orcsy.quality_gate.checks import _JS_SUFFIXES as _JS_SUFFIXES
from orcsy.quality_gate.checks import _PY_ASYNC_NAMES as _PY_ASYNC_NAMES
from orcsy.quality_gate.checks import _PY_SUFFIXES as _PY_SUFFIXES
from orcsy.quality_gate.checks import _SKIP_DIRS as _SKIP_DIRS
from orcsy.quality_gate.checks import COMPLEXITY_ABS as COMPLEXITY_ABS
from orcsy.quality_gate.checks import COMPLEXITY_DELTA as COMPLEXITY_DELTA
from orcsy.quality_gate.checks import DUPLICATE_BLOCK_LINES as DUPLICATE_BLOCK_LINES
from orcsy.quality_gate.checks import MAX_DUPLICATE_ISSUES as MAX_DUPLICATE_ISSUES
from orcsy.quality_gate.checks import MAX_FILE_BYTES as MAX_FILE_BYTES
from orcsy.quality_gate.checks import MAX_FILES as MAX_FILES
from orcsy.quality_gate.checks import MAX_FINDINGS_RETAINED as MAX_FINDINGS_RETAINED
from orcsy.quality_gate.checks import QualityIssue as QualityIssue
from orcsy.quality_gate.checks import QualityResult as QualityResult
from orcsy.quality_gate.checks import _collect_dependencies as _collect_dependencies
from orcsy.quality_gate.checks import _duplicate_blocks as _duplicate_blocks
from orcsy.quality_gate.checks import _git_file as _git_file
from orcsy.quality_gate.checks import _is_excluded as _is_excluded
from orcsy.quality_gate.checks import _js_imports as _js_imports
from orcsy.quality_gate.checks import _js_manifest_deps as _js_manifest_deps
from orcsy.quality_gate.checks import _js_specifier_package as _js_specifier_package
from orcsy.quality_gate.checks import _local_python_modules as _local_python_modules
from orcsy.quality_gate.checks import _nearest_package_json as _nearest_package_json
from orcsy.quality_gate.checks import _norm_dist as _norm_dist
from orcsy.quality_gate.checks import _offline_cve_findings as _offline_cve_findings
from orcsy.quality_gate.checks import _online_cve_findings as _online_cve_findings
from orcsy.quality_gate.checks import _py_complexities as _py_complexities
from orcsy.quality_gate.checks import _py_floating_async as _py_floating_async
from orcsy.quality_gate.checks import _py_imports as _py_imports
from orcsy.quality_gate.checks import _py_manifest_modules as _py_manifest_modules
from orcsy.quality_gate.checks import _retain_findings as _retain_findings
from orcsy.security.masking import find_secrets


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
    "run_security_audit",
    "run_quality_gate",
    "_js_float_line",
]
