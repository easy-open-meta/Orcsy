"""VAL-02 审查发现核实自检：文件/行号可定位才参与强制阻断。

运行：uv run python tests/test_review_verification.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.runtime.review import (
    VERDICT_FAIL,
    VERDICT_PASS,
    ReviewIssue,
    ReviewResult,
    enforce_structured_verdict,
    verify_review_issues,
)


def check_verification() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "pkg").mkdir()
        (root / "pkg" / "a.py").write_text(
            "line1\nline2\nline3\n", encoding="utf-8")
        issues = [
            ReviewIssue(file="pkg/a.py", severity="major", message="有效", line=2),
            ReviewIssue(file="pkg/a.py", severity="blocker", message="行号越界",
                        line=99),
            ReviewIssue(file="missing.py", severity="major", message="文件不存在"),
            ReviewIssue(file="../outside.py", severity="major", message="路径越界"),
            ReviewIssue(file="", severity="minor", message="空路径"),
            ReviewIssue(file="pkg/a.py", severity="minor", message="无行号"),
        ]
        verify_review_issues(root, issues)
        assert issues[0].verified and issues[0].verification == ""
        assert not issues[1].verified and "超出" in issues[1].verification
        assert not issues[2].verified and "不存在" in issues[2].verification
        assert not issues[3].verified and "越出" in issues[3].verification
        assert not issues[4].verified and "缺少" in issues[4].verification
        assert issues[5].verified
        assert issues[1].severity == "blocker"  # 保留原严重度，仅标记待核实
    print("① 文件/行号核实：有效/越界/缺失/路径穿越 ✅")


def check_guard() -> None:
    verified = ReviewIssue(file="a.py", severity="blocker", message="x")
    unverified = ReviewIssue(file="a.py", severity="blocker", message="x",
                             verified=False)
    assert enforce_structured_verdict(ReviewResult(
        verdict=VERDICT_PASS, issues=[verified])).verdict == VERDICT_FAIL
    assert enforce_structured_verdict(ReviewResult(
        verdict=VERDICT_PASS, issues=[unverified])).verdict == VERDICT_PASS
    mixed = enforce_structured_verdict(ReviewResult(
        verdict=VERDICT_PASS, issues=[verified, unverified]))
    assert mixed.verdict == VERDICT_FAIL
    print("② 强制阻断只看已核实的重要问题 ✅")


def main() -> int:
    check_verification()
    check_guard()
    print("\nVAL-02 审查发现核实自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
