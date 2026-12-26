"""审查可靠性三档自检：证据契约、申诉/人工裁决过滤、返工验证与复现核验。

运行：uv run python tests/test_review_hardening.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.llm import finish_response
from orcsy.runtime.review import (
    VERDICT_FAIL,
    VERDICT_PASS,
    ReviewIssue,
    ReviewResult,
    apply_evidence_policy,
    apply_prior_decisions,
    disputes_from_task_body,
    ensure_issue_ids,
    issue_fingerprint,
    issue_id_for,
    verify_repro_issues,
)
from orcsy.tasks.model import parse_task_file, remove_task_section, upsert_task_section
from orcsy.tools import ToolContext
from orcsy.tools.task import FinishSignal, tool_finish


def check_issue_ids() -> None:
    a = ReviewIssue(file="a.py", line=3, severity="major", message="问题")
    b = ReviewIssue(file="a.py", line=3, severity="major", message="问题")
    c = ReviewIssue(file="a.py", line=3, severity="major", message="另一个问题")
    assert issue_id_for(a) == issue_id_for(b)
    assert issue_id_for(a) != issue_id_for(c)
    ensure_issue_ids([a, b, c])
    assert a.issue_id and b.issue_id and c.issue_id
    assert issue_fingerprint(a) == "a.py|3|major"
    print("① 问题 ID 稳定、指纹按 file+line+severity ✅")


def check_evidence_policy() -> None:
    bare = ReviewIssue(file="a.py", severity="blocker", message="没证据")
    res = ReviewResult(verdict=VERDICT_FAIL, issues=[bare])
    assert apply_evidence_policy(res) == 1
    assert bare.severity == "minor" and res.verdict == VERDICT_PASS
    assert res.evidence_downgraded == 1

    supported = ReviewIssue(file="a.py", severity="blocker", message="有证据",
                            criterion="空名字不崩溃", evidence="app.py:3 直接 upper()")
    res2 = ReviewResult(verdict=VERDICT_FAIL, issues=[supported])
    assert apply_evidence_policy(res2) == 0
    assert supported.severity == "blocker" and res2.verdict == VERDICT_FAIL

    repro = ReviewIssue(file="a.py", severity="major", message="测试失败",
                        criterion="回归测试通过",
                        repro_command=["python", "-m", "pytest", "-q"])
    res3 = ReviewResult(verdict=VERDICT_FAIL, issues=[repro])
    assert apply_evidence_policy(res3) == 0
    assert repro.severity == "major"

    pre = ReviewIssue(file="a.py", severity="blocker", message="存量", pre_existing=True)
    res4 = ReviewResult(verdict=VERDICT_FAIL, issues=[pre])
    assert apply_evidence_policy(res4) == 0 and pre.severity == "blocker"
    print("② 证据契约：缺 criterion/evidence 降级；有证据/复现命令/存量豁免 ✅")


def check_prior_decisions() -> None:
    prior = [{"issue_id": "aa11", "fingerprint": "a.py|3|blocker",
              "disposition": "rejected", "disposition_reason": "人工确认是需求行为"}]
    issue = ReviewIssue(file="a.py", line=3, severity="blocker", message="误报",
                        criterion="c", evidence="e")
    res = ReviewResult(verdict=VERDICT_FAIL, issues=[issue])
    dropped, downgraded = apply_prior_decisions(res, prior, [])
    assert dropped == 1 and downgraded == 0
    assert res.verdict == VERDICT_PASS and res.overrode_prior

    disputed = ReviewIssue(file="b.py", line=9, severity="major", message="重复意见",
                           criterion="c", evidence="e")
    res2 = ReviewResult(verdict=VERDICT_FAIL, issues=[disputed])
    prior2 = [{"issue_id": "bb22", "fingerprint": "b.py|9|major"}]
    d2, down2 = apply_prior_decisions(
        res2, prior2, [{"issue_id": "bb22", "reason": "这是既有行为"}])
    assert d2 == 0 and down2 == 1
    assert disputed.severity == "minor" and res2.verdict == VERDICT_PASS

    kept = ReviewIssue(file="c.py", line=1, severity="major", message="有裁决",
                       criterion="c", evidence="e", rebuttal="申诉证据不成立：...")
    res3 = ReviewResult(verdict=VERDICT_FAIL, issues=[kept])
    prior3 = [{"issue_id": "cc33", "fingerprint": "c.py|1|major"}]
    d3, down3 = apply_prior_decisions(
        res3, prior3, [{"issue_id": "cc33", "reason": "不成立"}])
    assert d3 == 0 and down3 == 0 and kept.severity == "major"
    assert res3.verdict == VERDICT_FAIL
    print("③ 人工驳回过滤 / 申诉无 rebuttal 降级 / 有 rebuttal 保留 ✅")


def check_dispute_parse() -> None:
    r = finish_response({
        "action": "completed", "summary": "ok",
        "review_disputes": [
            {"issue_id": "aa11", "reason": "这是需求要求", "evidence": "测试通过",
             "test_command": ["python", "-m", "pytest", "-q"]},
            {"issue_id": "", "reason": "缺 id 跳过"},
            {"issue_id": "bb22", "reason": ""},
        ]})
    assert len(r.review_disputes) == 1, r.review_disputes
    d = r.review_disputes[0]
    assert d["issue_id"] == "aa11" and d["test_command"][0] == "python"
    assert finish_response({"action": "completed", "summary": "ok"}).review_disputes == []
    body = ("<!-- orcsy:section:start:## 审查申诉 -->\n## 审查申诉\n\n"
            "#### 申诉 1（issue_id: aa11bb22）\n- 理由：需求要求\n"
            "<!-- orcsy:section:end:## 审查申诉 -->\n\n## 正文\n")
    assert disputes_from_task_body(body) == [{"issue_id": "aa11bb22"}]
    print("④ finish.review_disputes 宽松解析、非法条目跳过与正文回退解析 ✅")


def check_rework_finish_gate() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        ctx = ToolContext(root=Path(tmp), rework_verification_required=True)
        out = tool_finish(ctx, {"action": "completed", "summary": "完成"})
        assert isinstance(out, str) and out.startswith("错误"), out
        ctx.evidence["verification"] = [
            {"kind": "test", "exit_code": 0, "tool": "pytest"}]
        try:
            tool_finish(ctx, {"action": "completed", "summary": "完成"})
        except FinishSignal:
            pass
        else:
            raise AssertionError("有成功验证证据时应结束任务")
        ctx2 = ToolContext(root=Path(tmp))
        try:
            tool_finish(ctx2, {"action": "completed", "summary": "非返工"})
        except FinishSignal:
            pass
        else:
            raise AssertionError("非返工任务不应被验证门禁拦截")
    print("⑤ 返工轮 completed 必须附成功测试/构建证据 ✅")


def check_repro_verification() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "test_ok.py").write_text(
            "import unittest\n\n"
            "class T(unittest.TestCase):\n"
            "    def test_ok(self):\n"
            "        self.assertEqual(1 + 1, 2)\n", encoding="utf-8")
        (root / "test_bad.py").write_text(
            "import unittest\n\n"
            "class T(unittest.TestCase):\n"
            "    def test_bad(self):\n"
            "        self.assertEqual(1 + 1, 3)\n", encoding="utf-8")
        argv = [sys.executable, "-m", "unittest", "-q"]
        bad = ReviewIssue(file="a.py", severity="major", message="测试失败",
                          criterion="回归通过", repro_command=argv + ["test_bad"])
        res = ReviewResult(verdict=VERDICT_FAIL, issues=[bad])
        verify_repro_issues(res, work_root=root, allowed_commands=None,
                            extra_env=None)
        assert bad.repro_verified is True, bad.repro_detail
        assert bad.severity == "major"

        good = ReviewIssue(file="a.py", severity="major", message="声称失败",
                           criterion="回归通过", repro_command=argv + ["test_ok"])
        res2 = ReviewResult(verdict=VERDICT_FAIL, issues=[good])
        verify_repro_issues(res2, work_root=root, allowed_commands=None,
                            extra_env=None)
        assert good.repro_verified is False, good.repro_detail
        assert good.severity == "minor" and res2.verdict == VERDICT_PASS

        denied = ReviewIssue(file="a.py", severity="blocker", message="非验证命令",
                             criterion="c", repro_command=["git", "status"])
        res3 = ReviewResult(verdict=VERDICT_FAIL, issues=[denied])
        verify_repro_issues(res3, work_root=root, allowed_commands=None,
                            extra_env=None)
        assert denied.repro_verified is None and denied.severity == "blocker"
    print("⑥ 复现命令复跑：失败保留 / 通过降级 / 非验证命令不复跑 ✅")


def check_task_sections() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "T-1.md"
        path.write_text("---\ntitle: t\npriority: P2\nstatus: open\n---\n\n正文\n",
                        encoding="utf-8")
        assert upsert_task_section(path, "## 审查申诉", "### 申诉\n\n- 理由 A")
        assert upsert_task_section(path, "## 审查申诉", "### 申诉\n\n- 理由 B")
        text = path.read_text(encoding="utf-8")
        assert text.count("\n## 审查申诉\n") == 1
        assert "理由 B" in text and "理由 A" not in text
        assert remove_task_section(path, "## 审查申诉")
        assert "## 审查申诉" not in path.read_text(encoding="utf-8")
        task = parse_task_file(path)
        assert not task.error and "正文" in task.description
    print("⑦ 审查申诉节 upsert/remove 不破坏任务正文 ✅")


def main() -> int:
    check_issue_ids()
    check_evidence_policy()
    check_prior_decisions()
    check_dispute_parse()
    check_rework_finish_gate()
    check_repro_verification()
    check_task_sections()
    print("\n审查可靠性三档自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
