"""安全审查调优自检：证据保留量、默认门禁策略、安全审查节。

覆盖：
- review.max_issues / security_fail_on 配置解析与默认值；
- 审查问题按严重度裁剪、消息与纯文本兜底截断；
- 独立安全审查 fail_on 覆盖（blocker 时 CVE 只提示不阻断）；
- 质量门/安全审查证据保留上限；
- 「## 安全审查结果」独立成节且不进入任务指纹；
- 安全审查通过证据进入 AI 审查提示词。

运行：uv run python tests/test_security_review_tuning.py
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

from orcsy.agent import ProjectAgent
from orcsy.claims import ProjectClaims
from orcsy.config import (LLMConfig, ProjectConfig, ProjectQualityConfig,
                          ReviewConfig, load_config)
from orcsy.git_ops import Git
from orcsy.prompts import build_review_prompt
from orcsy.quality_gate import (MAX_FINDINGS_RETAINED, _retain_findings,
                                run_security_audit)
from orcsy.review import (MAX_ISSUE_MESSAGE_CHARS, MAX_ISSUES_RAW_CHARS,
                          ReviewIssue, ReviewResult, cap_review_issues)
from orcsy.task_model import parse_task_file


def _git_repo(root: Path, files: dict[str, str]) -> tuple[Git, str]:
    root.mkdir(parents=True, exist_ok=True)
    g = Git(root)
    g.run("init", "-b", "main")
    g.run("config", "user.email", "t@example.com")
    g.run("config", "user.name", "t")
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    g.run("add", ".")
    g.run("commit", "-m", "base")
    return g, g.run("rev-parse", "HEAD").strip()


def check_config_defaults_and_validation() -> None:
    cfg = ReviewConfig()
    assert cfg.security_fail_on == "major" and cfg.max_issues == 100
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "config.yaml"
        p.write_text("""
llm:
  api_key: sk-task
  model: gpt-4o
review:
  llm:
    api_key: sk-rev
    model: deepseek-chat
  security_fail_on: blocker
  max_issues: 42
projects:
  - name: a
    path: .
""", encoding="utf-8")
        loaded = load_config(p, require_api_key=False)
        assert loaded.review.security_fail_on == "blocker"
        assert loaded.review.max_issues == 42

        for bad, needle in (("security_fail_on: minor", "security_fail_on"),
                            ("max_issues: 0", "max_issues"),
                            ("max_issues: 501", "max_issues")):
            p.write_text(f"""
llm:
  api_key: sk-task
  model: gpt-4o
review:
  llm:
    api_key: sk-rev
    model: deepseek-chat
  {bad}
projects:
  - name: a
    path: .
""", encoding="utf-8")
            try:
                load_config(p, require_api_key=False)
            except ValueError as exc:
                assert needle in str(exc), (needle, str(exc))
            else:
                raise AssertionError(f"应拒绝非法配置：{bad}")
    print("① 配置默认值/校验：security_fail_on=major、max_issues=100 ✅")


def check_issue_retention() -> None:
    issues = [ReviewIssue(file="a.py", severity="minor", message=f"m{i}")
              for i in range(5)]
    issues[2] = ReviewIssue(file="a.py", severity="blocker", message="b")
    issues[4] = ReviewIssue(file="a.py", severity="major", message="j")
    result = ReviewResult(verdict="fail", summary="未通过", issues=issues)
    capped = cap_review_issues(result, 3)
    assert [i.message for i in capped.issues] == ["m0", "b", "j"]
    assert "另有 2 条未列出" in capped.summary

    long_msg = "x" * (MAX_ISSUE_MESSAGE_CHARS + 100)
    capped2 = cap_review_issues(
        ReviewResult(verdict="fail", issues=[
            ReviewIssue(file="a.py", severity="minor", message=long_msg)]), 10)
    assert len(capped2.issues[0].message) <= MAX_ISSUE_MESSAGE_CHARS + 20
    assert "本条已截断" in capped2.issues[0].message

    raw = "y" * (MAX_ISSUES_RAW_CHARS + 500)
    capped3 = cap_review_issues(
        ReviewResult(verdict="fail", issues_raw=raw), 10)
    assert len(capped3.issues_raw) <= MAX_ISSUES_RAW_CHARS + 40
    assert "已截断" in capped3.issues_raw
    print("② 证据保留量：严重度优先裁剪 / 消息与纯文本兜底截断 ✅")


def check_gate_finding_cap() -> None:
    fake_keys = ["sk-" + f"{i:024d}" for i in range(MAX_FINDINGS_RETAINED + 50)]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "leaks.txt").write_text("\n".join(
            f"KEY_{i}=" + key for i, key in enumerate(fake_keys)) + "\n",
            encoding="utf-8")
        audit = run_security_audit(None, work_root=root, changed_files=["leaks.txt"])
        assert audit.verdict == "fail", audit.summary
        assert len(audit.issues) == MAX_FINDINGS_RETAINED
        assert "另有 50 条未列出" in audit.summary

        findings = _retain_findings(audit.issues, 5)[0]
        assert len(findings) == 5
        assert _retain_findings(audit.issues, 0)[0] == audit.issues
    print("③ 门禁证据上限：按严重度保留且汇总注明未列出条数 ✅")


def check_security_fail_on_policy() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "cve"
        g, _base = _git_repo(root, {
            "requirements.txt": "requests==2.31.0\n",
            "app.py": "print('ok')\n",
        })
        (root / "cve-snapshot.json").write_text(json.dumps({
            "PyPI": {"requests": {"2.31.0": [
                {"id": "CVE-TEST-0001", "summary": "test vulnerability"}]}}
        }), encoding="utf-8")
        cfg = ProjectQualityConfig(enabled=True, cve_mode="offline",
                                   cve_snapshot="cve-snapshot.json")
        strict = run_security_audit(cfg, work_root=root,
                                    changed_files=["app.py"], repo=g,
                                    fail_on="major")
        assert strict.verdict == "fail", strict.summary
        assert any(i.rule == "dependency_cve" for i in strict.issues)

        relaxed = run_security_audit(cfg, work_root=root,
                                     changed_files=["app.py"], repo=g,
                                     fail_on="blocker")
        assert relaxed.verdict == "pass", relaxed.summary
        assert any(i.rule == "dependency_cve" for i in relaxed.issues)
        assert "非阻断提示" in relaxed.summary
    print("④ 默认门禁策略：major 阻断 CVE / blocker 仅提示 ✅")


def check_security_section_and_fingerprint() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "proj"
        (root / "tasks").mkdir(parents=True)
        (root / "AGENT.md").write_text("## 项目指引\n", encoding="utf-8")
        body = """---
title: 安全任务
status: open
priority: P2
---
修复问题。
"""
        path = root / "tasks" / "T-1.md"
        path.write_text(body, encoding="utf-8")
        task = parse_task_file(path)
        assert not task.error, task.error

        proj = ProjectConfig(name="sec", path=root)
        agent = ProjectAgent(proj, LLMConfig(api_key="k", model="m"))
        result = ReviewResult(
            verdict="fail", source="security", summary="安全审查未通过：secret_leak 1",
            issues=[ReviewIssue(file=".env", severity="blocker",
                                message="[secret_leak] 疑似 api_key 明文泄露")])
        agent._write_review_section(task, result)
        written = path.read_text(encoding="utf-8")
        assert "## 安全审查结果" in written
        assert "### 安全审查结论：不通过" in written
        assert "## 审查结果" not in written

        # 返工后安全审查通过：同名节被替换为通过证据，不残留旧失败结论
        agent._write_review_section(
            task, ReviewResult(verdict="pass", source="security",
                               summary="安全审查通过（1 个变更文件）"))
        passed_body = path.read_text(encoding="utf-8")
        assert passed_body.count("## 安全审查结果") == 1
        assert "### 安全审查结论：通过" in passed_body
        assert "不通过" not in passed_body

        claims = ProjectClaims(proj, Path(tmp) / "state")
        fp_before = claims.fingerprint(task, model="m", agent_key="")
        path.write_text(written.replace("secret_leak 1", "secret_leak 2"),
                        encoding="utf-8")
        task2 = parse_task_file(path)
        # 安全审查节属于系统追加内容，不参与任务指纹
        assert claims.fingerprint(task2, model="m", agent_key="") == fp_before

        # 反向验证：普通任务正文变化仍会改变指纹（测试不是恒真）
        plain_path = root / "tasks" / "T-3.md"
        plain_path.write_text("---\ntitle: 普通任务\nstatus: open\npriority: P2\n---\n原始正文\n",
                              encoding="utf-8")
        plain = parse_task_file(plain_path)
        fp_plain = claims.fingerprint(plain, model="m", agent_key="")
        plain_path.write_text("---\ntitle: 普通任务\nstatus: open\npriority: P2\n---\n修改后的正文\n",
                              encoding="utf-8")
        plain2 = parse_task_file(plain_path)
        assert claims.fingerprint(plain2, model="m", agent_key="") != fp_plain
    print("⑤ 安全审查独立成节且不进入任务指纹 ✅")


def check_security_evidence_in_review_prompt() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "tasks").mkdir()
        path = root / "tasks" / "T-2.md"
        path.write_text("---\ntitle: t\nstatus: open\npriority: P2\n---\n做点事\n",
                        encoding="utf-8")
        task = parse_task_file(path)
    prompt = build_review_prompt(
        task, "摘要", "", "", security_summary="安全审查通过（2 个变更文件）")
    assert "Deterministic Security Audit Results (machine evidence)" in prompt
    assert "安全审查通过（2 个变更文件）" in prompt
    assert "Do not repeat secret/CVE hard issues" in prompt
    print("⑥ 安全审查通过证据进入 AI 审查提示词 ✅")


def main() -> int:
    check_config_defaults_and_validation()
    check_issue_retention()
    check_gate_finding_cap()
    check_security_fail_on_policy()
    check_security_section_and_fingerprint()
    check_security_evidence_in_review_prompt()
    print("\n安全审查调优自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
