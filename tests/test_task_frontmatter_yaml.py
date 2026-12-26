"""任务 frontmatter 标量安全自检：block_notes 等含 YAML 特殊字符不得损坏文件。

运行：uv run python tests/test_task_frontmatter_yaml.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.tasks.model import (
    parse_task_file,
    set_task_file_block_notes,
    set_task_file_block_reason,
    set_task_file_status,
)


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "P2-test.md"
        path.write_text(
            "---\ntitle: 测试任务\npriority: P2\nstatus: open\n---\n\n正文\n",
            encoding="utf-8")
        notes = "[PLAN_INVALID] 计划假设失效: 外部依赖不可用 # 需要重规划"
        assert set_task_file_block_notes(path, notes)
        assert set_task_file_block_reason(path, "replan_pending")
        assert set_task_file_status(path, "blocked")
        task = parse_task_file(path)
        assert not task.error, task.error
        assert task.title == "测试任务" and task.status == "blocked"
        assert task.block_notes == notes, task.block_notes
        assert task.block_reason == "replan_pending"
        text = path.read_text(encoding="utf-8")
        assert "block_notes:" in text and "[PLAN_INVALID]" in text
    print("frontmatter 特殊字符（[]/冒号/#）写入后可正常解析 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
