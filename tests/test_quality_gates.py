"""合入前质量门自检：CI 门禁 + VAL-01 确定性规则 + 结构化审核守卫 + 执行器集成。

运行：uv run python tests/test_quality_gates.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)  # GBK 控制台打不出 ✅ 等字符
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.config import (
    CIStepConfig,
    LLMConfig,
    ProjectCIConfig,
    ProjectConfig,
    ProjectQualityConfig,
    ReviewConfig,
    ci_to_yaml,
    load_config,
    quality_to_yaml,
    save_config,
    validate_project_ci,
    validate_project_quality,
)
from orcsy.git.ops import Git
from orcsy.quality_gate import run_quality_gate, run_security_audit
from orcsy.runtime.review import VERDICT_FAIL, VERDICT_PASS, ReviewIssue, ReviewResult, enforce_structured_verdict
from orcsy.security.ci_gate import run_ci_gate
from orcsy.security.masking import find_secrets
from orcsy.tasks.model import parse_task_file

PY = sys.executable


def _ok(cmd: str) -> list[str]:
    return [PY, "-c", cmd]


# ---------------- 配置 ----------------

def check_config_validation() -> None:
    ci = validate_project_ci(
        {"enabled": True, "steps": [
            {"name": "lint", "command": _ok("print(1)")},
            {"name": "opt", "command": _ok("print(2)"), "required": False,
             "timeout_seconds": 60}]},
        context="ci", allowed_commands=["python"])
    assert ci and ci.enabled and ci.steps[1].required is False
    assert validate_project_ci(None, context="ci", allowed_commands=None) is None

    def _bad_ci(raw: dict, needle: str) -> None:
        try:
            validate_project_ci(raw, context="ci", allowed_commands=["python"])
        except ValueError as exc:
            assert needle in str(exc), (needle, str(exc))
            return
        raise AssertionError(f"应报错：{raw}")

    _bad_ci({"enabled": True, "steps": []}, "至少配置一个步骤")
    _bad_ci({"enabled": True, "steps": [{"name": "a", "command": []}]}, "argv")
    _bad_ci({"enabled": True, "steps": [{"name": "a", "command": ["rm", "-rf", "/"]}]},
            "白名单")
    _bad_ci({"enabled": True, "steps": [{"name": "a", "command": _ok("print(1)"),
                                         "timeout_seconds": 0}]}, "timeout_seconds")

    q = validate_project_quality({"enabled": True, "fail_on": "blocker",
                                  "exclude": ["**/generated/**"]}, context="q")
    assert q and q.fail_on == "blocker" and q.exclude == ["**/generated/**"]
    assert validate_project_quality(None, context="q") is None
    assert quality_to_yaml(q)["fail_on"] == "blocker"
    assert ci_to_yaml(ci)["steps"][0]["name"] == "lint"
    for raw in ({"enabled": True, "fail_on": "minor"}, {"enabled": True, "exclude": "x"}):
        try:
            validate_project_quality(raw, context="q")
        except ValueError:
            pass
        else:
            raise AssertionError(f"应报错：{raw}")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "proj").mkdir()
        cfg_path = root / "config.yaml"
        cfg_path.write_text(
            "config_version: 3\n"
            "llm:\n  api_key: k\n  base_url: http://localhost:9\n  model: m\n"
            "projects:\n  - name: demo\n"
            f"    path: {str(root / 'proj').replace(chr(92), '/')}\n"
            "    allowed_commands: [python]\n"
            "    ci:\n      enabled: true\n      steps:\n"
            "        - name: lint\n          command: [python, -c, \"print(1)\"]\n"
            "    quality_gate:\n      enabled: true\n      fail_on: blocker\n",
            encoding="utf-8")
        cfg = load_config(cfg_path, require_api_key=False)
        proj = cfg.projects[0]
        assert proj.ci and proj.ci.enabled
        assert proj.quality_gate and proj.quality_gate.fail_on == "blocker"
        save_config(cfg)
        again = load_config(cfg_path, require_api_key=False).projects[0]
        assert again.ci and again.ci.steps[0].name == "lint"
        assert again.quality_gate and again.quality_gate.enabled
    print("① 配置校验 / load_config 解析 ✅")


# ---------------- CI 执行 ----------------

def check_ci_runner() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        marker = root / "second.txt"
        ci = ProjectCIConfig(enabled=True, steps=[
            CIStepConfig("lint", _ok("print('ok')")),
            CIStepConfig("unit", _ok(f"open(r'{marker}','w').write('x')"))])
        res = run_ci_gate(ci, work_root=root, allowed_commands=["python"])
        assert res.verdict == "pass" and [s.verdict for s in res.steps] == ["pass", "pass"]
        assert marker.exists()

        marker.unlink()
        ci = ProjectCIConfig(enabled=True, steps=[
            CIStepConfig("lint", _ok("import sys; sys.exit(3)")),
            CIStepConfig("unit", _ok(f"open(r'{marker}','w').write('x')"))])
        res = run_ci_gate(ci, work_root=root, allowed_commands=["python"])
        assert res.verdict == "fail" and res.steps[0].exit_code == 3
        assert not marker.exists(), "必需步骤失败后不应继续"

        ci = ProjectCIConfig(enabled=True, steps=[
            CIStepConfig("opt", _ok("import sys; sys.exit(2)"), required=False)])
        res = run_ci_gate(ci, work_root=root, allowed_commands=["python"])
        assert res.verdict == "warn" and res.passed
    print("② CI 执行：通过 / 快速失败 / 可选告警 ✅")


# ---------------- 确定性质量门 ----------------

def _git_repo(root: Path, files: dict[str, str]) -> tuple[Git, str]:
    root.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    g = Git(root)
    g.init()
    g.run("add", ".")
    g.run("commit", "-m", "base")
    return g, g.run("rev-parse", "HEAD")


def check_quality_rules() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "py"
        g, base = _git_repo(root, {
            "pyproject.toml": '[project]\nname="x"\ndependencies=["requests"]\n',
            "app.py": "import os\nimport requests\n",
            "pkg/__init__.py": "",
        })
        (root / "app.py").write_text(
            "import os\nimport requests\nimport numpy\nimport asyncio\n\n"
            "async def f():\n    await asyncio.sleep(0)\n\n"
            "asyncio.create_task(f())\n",
            encoding="utf-8")
        g.run("add", ".")
        g.run("commit", "-m", "feat")
        res = run_quality_gate(ProjectQualityConfig(enabled=True), work_root=root,
                               changed_files=["app.py"], base_ref=base, repo=g)
        rules = {i.rule for i in res.issues}
        assert res.verdict == "fail" and {"hallucinated_import", "floating_async"} <= rules
        imp = next(i for i in res.issues if i.rule == "hallucinated_import")
        assert imp.severity == "blocker" and "numpy" in imp.message

        # 存量问题不计入本次（base 已有 numpy 导入）
        g2, base2 = _git_repo(Path(tmp) / "legacy", {
            "pyproject.toml": '[project]\nname="x"\ndependencies=["requests"]\n',
            "app.py": "import numpy\nimport requests\n"})
        (Path(tmp) / "legacy" / "app.py").write_text(
            "import numpy\nimport requests\nprint('more')\n", encoding="utf-8")
        g2.run("add", ".")
        g2.run("commit", "-m", "edit")
        res2 = run_quality_gate(ProjectQualityConfig(enabled=True),
                                work_root=Path(tmp) / "legacy",
                                changed_files=["app.py"], base_ref=base2, repo=g2)
        assert res2.verdict == "pass", res2.to_dict()

        # fail_on=blocker 时 major 的 floating_async 不阻断
        (root / "app.py").write_text(
            "import os\nimport requests\nimport asyncio\n\n"
            "async def f():\n    await asyncio.sleep(0)\n\n"
            "asyncio.create_task(f())\n", encoding="utf-8")
        g.run("add", ".")
        g.run("commit", "-m", "async")
        res3 = run_quality_gate(
            ProjectQualityConfig(enabled=True, fail_on="blocker"), work_root=root,
            changed_files=["app.py"], base_ref=base, repo=g)
        assert res3.verdict == "pass" and any(i.rule == "floating_async"
                                              for i in res3.issues), res3.to_dict()
    print("③ 质量门：幻觉依赖 / 未处理异步 / 存量豁免 / fail_on ✅")


def check_js_and_duplicates() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "web"
        g, base = _git_repo(root, {
            "package.json": json.dumps({"name": "web", "dependencies": {"react": "^18"}}),
            "src/app.tsx": "import React from 'react';\n",
        })
        block = "\n".join([f"const value{i} = compute({i});" for i in range(8)])
        (root / "src/app.tsx").write_text(
            "import React from 'react';\nimport lodash from 'lodash';\n"
            "import './local.css';\n" + block + "\n" + block + "\n"
            "fetch('/api/health');\n", encoding="utf-8")
        g.run("add", ".")
        g.run("commit", "-m", "feat")
        res = run_quality_gate(ProjectQualityConfig(enabled=True), work_root=root,
                               changed_files=["src/app.tsx"], base_ref=base, repo=g)
        rules = {i.rule for i in res.issues}
        assert "hallucinated_import" in rules, res.to_dict()
        assert any(i.evidence == "lodash" for i in res.issues)
        assert "floating_async" in rules
        assert "duplicate_block" in rules and res.verdict == "fail"
    print("④ JS/TS 依赖与单行 Promise / 重复块 ✅")


def check_secret_scan() -> None:
    # 假密钥运行时拼接，避免测试文件自身命中扫描规则
    fake_key = "sk" + "-" + "a" * 24  # noqa: S105 — 运行时拼接，避免测试文件自身命中扫描规则
    findings = find_secrets("普通行\nOPENAI_API_KEY=" + fake_key + "\n")
    assert len(findings) == 1 and findings[0]["category"] == "api_key"
    assert findings[0]["line"] == 2
    assert fake_key not in findings[0]["preview"]
    assert findings[0]["preview"].startswith("sk-a")
    assert find_secrets("token = os.environ['TOKEN']\n") == []
    # 关闭脱敏开关不削弱扫描（安全门禁独立于出站脱敏）
    import orcsy.security.masking as masking_mod
    old = dict(masking_mod._FLAGS)
    try:
        masking_mod._FLAGS["enabled"] = False
        assert find_secrets(fake_key)
    finally:
        masking_mod._FLAGS.update(old)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "sec"
        g, base = _git_repo(root, {"README.md": "# demo\n"})
        (root / ".env").write_text(
            "OPENAI_API_KEY=" + fake_key + "\n", encoding="utf-8")
        g.run("add", ".")
        g.run("commit", "-m", "leak")
        res = run_quality_gate(ProjectQualityConfig(enabled=True), work_root=root,
                               changed_files=[".env"], base_ref=base, repo=g)
        assert res.verdict == "fail", res.to_dict()
        issue = next(i for i in res.issues if i.rule == "secret_leak")
        assert issue.severity == "blocker" and issue.line == 1
        assert res.checks["secret_scan"]["status"] == "fail"
        assert res.checks["dependency_cve"]["status"] == "not_run"
        assert "CVE" in res.checks["dependency_cve"]["detail"]
        dumped = json.dumps(res.to_dict(), ensure_ascii=False)
        assert fake_key not in dumped, "审查证据不得包含完整凭据"
        assert "api_key" in dumped and "sk-a" in dumped
        assert "dependency_cve" in dumped
        # 无密钥文件不误报
        (root / "README.md").write_text("# demo\nmore\n", encoding="utf-8")
        g.run("add", ".")
        g.run("commit", "-m", "docs")
        res2 = run_quality_gate(ProjectQualityConfig(enabled=True), work_root=root,
                                changed_files=["README.md"], base_ref=base, repo=g)
        assert not [i for i in res2.issues if i.rule == "secret_leak"]
        assert res2.checks["secret_scan"]["status"] == "pass"
        # 独立安全审查轮（默认在 AI 审查前）同样拦截密钥
        sec = run_security_audit(None, work_root=root, changed_files=[".env"], repo=g)
        assert sec.verdict == "fail" and sec.checks["secret_scan"]["status"] == "fail"
        assert not any(_FAKE_SECRET in i.message for i in sec.issues)
    print("⑤ 离线密钥扫描 / 独立安全审查：行号/类别/脱敏预览 ✅")


def check_cve_audit() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "cve"
        g, base = _git_repo(root, {
            "requirements.txt": "requests==2.31.0\n",
            "app.py": "print('ok')\n",
        })
        (root / "cve-snapshot.json").write_text(json.dumps({
            "PyPI": {"requests": {"2.31.0": [
                {"id": "CVE-TEST-0001", "summary": "test vulnerability"}]}}
        }), encoding="utf-8")
        g.run("add", ".")
        g.run("commit", "-m", "cve")
        res = run_quality_gate(
            ProjectQualityConfig(enabled=True, cve_mode="offline",
                                 cve_snapshot="cve-snapshot.json"),
            work_root=root, changed_files=["app.py"], base_ref=base, repo=g)
        assert res.verdict == "fail", res.to_dict()
        issue = next(i for i in res.issues if i.rule == "dependency_cve")
        assert "CVE-TEST-0001" in issue.message
        assert res.checks["dependency_cve"]["status"] == "fail"
        # 快照不存在：明确 not_run，不假装通过
        res2 = run_quality_gate(
            ProjectQualityConfig(enabled=True, cve_mode="offline",
                                 cve_snapshot="missing.json"),
            work_root=root, changed_files=["app.py"], base_ref=base, repo=g)
        assert res2.checks["dependency_cve"]["status"] == "not_run"
        assert "不存在" in res2.checks["dependency_cve"]["detail"]
    print("⑥ 依赖 CVE：离线快照命中阻断 / 快照缺失显式 not_run ✅")


def check_review_guard() -> None:
    def issue(sev: str, pre: bool = False) -> ReviewIssue:
        return ReviewIssue(file="a.py", severity=sev, message="x", pre_existing=pre)

    assert enforce_structured_verdict(ReviewResult(
        verdict=VERDICT_PASS, issues=[issue("blocker")])).verdict == VERDICT_FAIL
    assert enforce_structured_verdict(ReviewResult(
        verdict=VERDICT_PASS, issues=[issue("major")])).verdict == VERDICT_FAIL
    assert enforce_structured_verdict(ReviewResult(
        verdict=VERDICT_PASS, issues=[issue("minor")])).verdict == VERDICT_PASS
    assert enforce_structured_verdict(ReviewResult(
        verdict=VERDICT_PASS, issues=[issue("blocker", pre=True)])).verdict == VERDICT_PASS
    print("⑦ 结构化审核守卫：重要阻断 / 次要与存量放行 ✅")


# ---------------- 执行器集成 ----------------

SCRIPTS: dict[str, list] = {}
CALLS: dict[str, int] = {}


def make_git_project(root: Path, *, ci=None, quality=None) -> ProjectConfig:
    proj = root / "app"
    proj.mkdir(parents=True)
    (proj / "pyproject.toml").write_text(
        '[project]\nname="app"\ndependencies=[]\n', encoding="utf-8")
    (proj / "app.py").write_text("def greet(name):\n    return 'Hi ' + name\n",
                                 encoding="utf-8")
    (proj / "tasks").mkdir()
    (proj / "AGENT.md").write_text("## 项目指引\n", encoding="utf-8")
    g = Git(proj)
    g.init()
    g.run("add", ".")
    g.run("commit", "-m", "init")
    return ProjectConfig(name="app", path=proj, tasks_dir="tasks",
                         guide_file="AGENT.md", ci=ci, quality_gate=quality)


def make_task(proj: ProjectConfig) -> object:
    path = proj.path / "tasks" / "P1-fix.md"
    path.write_text(
        "---\ntitle: 修复 greet\npriority: P1\nstatus: open\n---\n\n"
        "## 验收标准\n- [ ] 名字为空时返回问候语\n", encoding="utf-8")
    return parse_task_file(path)


TASK_OK = [
    ("edit_file", {"path": "app.py",
                   "old_string": "def greet(name):\n    return 'Hi ' + name",
                   "new_string": "def greet(name):\n    return 'Hi ' + (name or 'there')"}),
    ("finish", {"action": "completed", "summary": "修复完成",
                "files_changed": ["app.py"], "commit_message": "fix: greet",
                "notes": ""}),
]
TASK_BAD_IMPORT = [
    ("edit_file", {"path": "app.py",
                   "old_string": "def greet(name):\n    return 'Hi ' + name",
                   "new_string": "import numpy\n\ndef greet(name):\n    return 'Hi ' + name"}),
    ("finish", {"action": "completed", "summary": "完成",
                "files_changed": ["app.py"], "commit_message": "feat: x", "notes": ""}),
]
PASS_REVIEW = [("finish", {"action": "completed", "summary": "实现正确",
                           "files_changed": [], "commit_message": "", "notes": ""})]
_FAKE_SECRET = "sk" + "-" + "z" * 24
TASK_SECRET = [
    ("write_file", {"path": "leak.txt",
                    "content": "OPENAI_API_KEY=" + _FAKE_SECRET + chr(10)}),
    ("finish", {"action": "completed", "summary": "写入测试密钥",
                "files_changed": ["leak.txt"], "commit_message": "test: leak",
                "notes": ""}),
]


def _inject(executor, task_llm, review_llm) -> None:
    class _Client:
        def __init__(self, cfg) -> None:
            self.role = ("review" if review_llm is not None
                         and cfg.model == review_llm.model else "task")
            self.usage = {"turns": 1, "prompt_tokens": 10, "completion_tokens": 5}
            CALLS[self.role] = CALLS.get(self.role, 0) + 1

        def reset(self, system_prompt: str) -> None:
            self.system_prompt = system_prompt

        def run_task_loop(self, task_prompt, ctx, max_turns=40, on_progress=None):
            from orcsy.tools import FinishSignal, dispatch_tool
            script = SCRIPTS[self.role]
            assert script, f"[{self.role}] 不应被调用（无脚本）"
            for name, args in script:
                if name == "finish":
                    raise FinishSignal(args)
                out = dispatch_tool(ctx, name, json.dumps(args, ensure_ascii=False))
                assert not out.startswith("错误"), f"[{self.role}] 工具错误：{out}"
            raise AssertionError(f"[{self.role}] 脚本执行完仍未 finish")

    executor.run_task.__globals__["LLMClient"] = _Client
    import orcsy.runtime.review as review_mod
    review_mod.LLMClient = _Client


def _run(proj: ProjectConfig, task, scripts: dict[str, list],
         worktree_isolation: bool = True):
    from orcsy.agent import ProjectAgent
    from orcsy.executor import TaskExecutor
    review_cfg = ReviewConfig(llm=LLMConfig(api_key="f", base_url="http://localhost:9",
                                            model="reviewer-x"))
    task_llm = LLMConfig(api_key="f", base_url="http://localhost:9", model="worker-y")
    ex = TaskExecutor(proj, task_llm, review_cfg=review_cfg,
                      review_llm=review_cfg.llm,
                      worktree_isolation=worktree_isolation)
    CALLS.clear()
    _inject(ex, task_llm, review_cfg.llm)
    SCRIPTS.clear()
    SCRIPTS.update(scripts)
    result = ex.run_task(task, guide_content="## 项目指引\n")
    agent = ProjectAgent(proj, task_llm, review_cfg=review_cfg)
    agent._write_back_result(task, result)
    return result


def check_executor_integration() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        proj = make_git_project(Path(tmp), ci=ProjectCIConfig(enabled=True, steps=[
            CIStepConfig("lint", _ok("import sys; sys.exit(1)"))]))
        task = make_task(proj)
        res = _run(proj, task, {"task": TASK_OK, "review": []})
        assert res.outcome == "blocked" and res.review.source == "ci"
        assert CALLS.get("review", 0) == 0
        body = task.path.read_text(encoding="utf-8")
        assert "## CI 门禁结果" in body and "退出码 1" in body
        t = parse_task_file(task.path)
        assert t.status == "open" and t.review_round == 1

    with tempfile.TemporaryDirectory() as tmp:
        proj = make_git_project(Path(tmp), quality=ProjectQualityConfig(enabled=True))
        task = make_task(proj)
        res = _run(proj, task, {"task": TASK_BAD_IMPORT, "review": []})
        assert res.outcome == "blocked" and res.review.source == "quality", res.review
        assert CALLS.get("review", 0) == 0
        body = task.path.read_text(encoding="utf-8")
        assert "## 质量门结果" in body and "numpy" in body
        assert parse_task_file(task.path).status == "open"

    with tempfile.TemporaryDirectory() as tmp:
        proj = make_git_project(Path(tmp), quality=ProjectQualityConfig(enabled=True))
        task = make_task(proj)
        res = _run(proj, task, {"task": TASK_OK, "review": PASS_REVIEW})
        assert res.outcome == "done", (res.outcome, res.notes)
        assert CALLS.get("review", 0) == 1
        assert res.quality is not None and res.quality.verdict == "pass"
        assert res.evidence["quality"] == "pass"
        assert res.evidence["changed_files"] == ["app.py"]
        assert "[完成证据]" in res.notes
        archived = proj.path / "tasks" / "done" / task.path.name
        body = archived.read_text(encoding="utf-8")
        assert "## 质量门结果" in body and "## 审查结果" in body
        assert "[完成证据]" in body
    with tempfile.TemporaryDirectory() as tmp:
        # 工作区模式（默认不自动提交）：质量门也必须有基线可用，不得静默跳过
        proj = make_git_project(Path(tmp), quality=ProjectQualityConfig(enabled=True))
        task = make_task(proj)
        res = _run(proj, task, {"task": TASK_SECRET, "review": []},
                   worktree_isolation=False)
        assert res.outcome == "blocked" and res.review.source == "quality", res.review
        assert CALLS.get("review", 0) == 0
        body = task.path.read_text(encoding="utf-8")
        assert "## 质量门结果" in body and "secret_leak" in body
        assert _FAKE_SECRET not in body, "任务正文不得出现完整密钥"

    print("⑦ 执行器集成：CI/质量门失败跳过审查返工；通过后审查合入；工作区模式质量门生效 ✅")


def main() -> int:
    check_config_validation()
    check_ci_runner()
    check_quality_rules()
    check_js_and_duplicates()
    check_secret_scan()
    check_cve_audit()
    check_review_guard()
    check_executor_integration()
    print("\nCI 门禁与确定性质量门全部自检通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
