"""完成证据自检：验证命令分类、证据采集上限与可读摘要。

运行：uv run python tests/test_completion_evidence.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)  # GBK 控制台打不出 ✅ 等字符
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.executor import TaskExecutor
from orcsy.tools import ToolContext
from orcsy.tools_cmd import _record_verification, classify_verification


def check_classify() -> None:
    cases = [
        (["pytest", "-q"], "test"),
        ([r"C:\Python311\python.exe", "-m", "pytest"], "test"),
        (["python", "-m", "unittest", "discover"], "test"),
        (["npm", "test"], "test"),
        (["npm", "run", "test:unit"], "test"),
        (["go", "test", "./..."], "test"),
        (["cargo", "test"], "test"),
        (["tsc", "--noEmit"], "typecheck"),
        (["mypy", "orcsy"], "typecheck"),
        (["ruff", "check", "."], "lint"),
        (["eslint", "src"], "lint"),
        (["cargo", "build"], "build"),
        (["npm", "run", "build"], "build"),
        (["cmake", "--build", "out"], "build"),
        (["cat", "README.md"], ""),
        (["git", "status"], ""),
        (["pytest", "--version"], ""),
        (["npm", "test", "--", "--help"], ""),
    ]
    for command, expected in cases:
        got = classify_verification(command)
        assert got == expected, (command, got, expected)
    assert classify_verification([]) == ""
    print("① 验证命令分类：test/typecheck/lint/build 与普通命令区分 ✅")


def check_record() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        ctx = ToolContext(root=Path(tmp))
        for _ in range(30):
            _record_verification(ctx, "test", "pytest", 0)
        assert len(ctx.evidence["verification"]) == 20, "证据条数应封顶 20"
        assert ctx.evidence["verification"][0] == {
            "kind": "test", "exit_code": 0, "tool": "pytest"}
        _record_verification(ctx, "", "cat", 0)  # 非验证命令不入账
        assert len(ctx.evidence["verification"]) == 20
        ctx.evidence["screenshots"] = 2
        text = TaskExecutor._evidence_text({
            "verification": ctx.evidence["verification"],
            "screenshots": ctx.evidence["screenshots"],
            "ci": "pass", "quality": "fail", "review": "fail"})
        assert "验证通过：test" in text and "截图 2 张" in text
        assert "CI 通过" in text and "质量门 未通过" in text
    no_evidence = TaskExecutor._evidence_text({})
    assert "未采集到" in no_evidence
    failed = TaskExecutor._evidence_text({"verification": [
        {"kind": "test", "exit_code": 1, "tool": "pytest"}]})
    assert "验证失败 1 次" in failed and "验证通过" not in failed
    print("② 证据采集：条数封顶、非验证命令忽略、摘要含失败与截图 ✅")


def main() -> int:
    check_classify()
    check_record()
    print("\n完成证据自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
