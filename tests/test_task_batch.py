"""任务源 M1 批量添加自检：解析、优先级、去重、dry-run、部分成功与上限。

运行：uv run python tests/test_task_batch.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.task_batch import (
    MAX_BATCH_LINES, batch_create, parse_batch_items, parse_batch_text,
)
from orcsy.task_model import parse_task_file
from orcsy.task_service import create_or_update_task


class FakeAgent:
    def __init__(self, tasks_dir: Path) -> None:
        self.tasks_dir = tasks_dir
        self.team_enabled = False
        self.members: list[str] = []


def _env() -> tuple[Path, dict]:
    tmp = Path(tempfile.mkdtemp(prefix="task-batch-"))
    tasks = tmp / "tasks"
    tasks.mkdir()
    return tasks, {"p": FakeAgent(tasks)}


def check_parse() -> None:
    items = parse_batch_text(
        "\n".join([
            "- [ ] [P1] Fix login",
            "* P2: Add export",
            "1. Plain item",
            "[P3] Docs",
            "",
            "   ",
            "- [x] 已完成勾选",
            "4) 有序列表",
        ]), default_priority="P4")
    assert [i.title for i in items] == [
        "Fix login", "Add export", "Plain item", "Docs", "已完成勾选", "有序列表"]
    assert [i.priority for i in items] == ["P1", "P2", "P4", "P3", "P4", "P4"]
    assert [i.line for i in items] == [1, 2, 3, 4, 7, 8]
    assert all(i.status == "new" for i in items)
    print("① Markdown 列表符 / 勾选 / 有序列表 / 行首优先级 / 空行 ✅")


def check_dedupe() -> None:
    tasks, agents = _env()
    create_or_update_task(agents, {"project": "p", "title": "Fix login",
                                   "priority": "P1", "status": "open"})
    (tasks / "done").mkdir()
    (tasks / "done" / "old.md").write_text(
        "---\ntitle: Archived item\npriority: P2\nstatus: done\n---\n\nx\n",
        encoding="utf-8")
    text = "\n".join([
        "fix   LOGIN",          # 现有任务，归一化后重复
        "New item",
        "new ITEM",             # 批内重复
        "Archived item",        # 默认不比较 done/
    ])
    res = batch_create(agents, {"project": "p", "text": text})
    assert res["created_count"] == 2, res
    assert res["skipped_count"] == 2, res
    skipped = {(s["line"], s.get("reason")) for s in res["skipped"]}
    assert (1, "duplicate") in skipped
    assert (3, "duplicate_in_batch") in skipped
    # include_archived=true 时归档标题也参与去重
    res2 = batch_create(agents, {"project": "p", "text": "Archived item",
                                 "include_archived": True})
    assert res2["created_count"] == 0 and res2["skipped_count"] == 1, res2
    # 关闭去重：同名也创建，ID 自动加后缀
    res3 = batch_create(agents, {"project": "p", "text": "New item\nNew item",
                                 "skip_duplicates": False})
    assert res3["created_count"] == 2, res3
    assert res3["created"][0]["id"] != res3["created"][1]["id"]
    print("② 标题归一化 / 现有任务 / 批内重复 / 归档 / 关闭去重 ✅")


def check_dry_run_and_defaults() -> None:
    tasks, agents = _env()
    before = set(tasks.glob("*.md"))
    res = batch_create(agents, {
        "project": "p", "text": "- [P0] One\nTwo", "dry_run": True,
        "defaults": {"priority": "P2", "assignee": "backend",
                     "labels": ["ui", "ui", "urgent"]},
    })
    assert res["dry_run"] is True and res["created_count"] == 0
    assert [i["status"] for i in res["items"]] == ["new", "new"]
    assert [i["priority"] for i in res["items"]] == ["P0", "P2"]
    assert set(tasks.glob("*.md")) == before, "dry_run 不得写任务文件"
    print("③ dry_run 不写盘；行首优先级覆盖 defaults ✅")


def check_limits_and_partial() -> None:
    tasks, agents = _env()
    too_many = "\n".join(f"Task {i}" for i in range(MAX_BATCH_LINES + 1))
    try:
        batch_create(agents, {"project": "p", "text": too_many})
        raise AssertionError("超过行数上限应报错")
    except ValueError as e:
        assert "最多" in str(e)
    long_title = "x" * 201
    res = batch_create(agents, {
        "project": "p", "text": "Good task\n" + long_title,
        "defaults": {"labels": ["m1"]}})
    assert res["created_count"] == 1 and res["error_count"] == 1, res
    assert res["errors"][0]["line"] == 2
    created_id = res["created"][0]["id"]
    created = parse_task_file(tasks / f"{created_id}.md")
    assert created.priority == "P2" and created.labels == ["m1"]
    assert not created.error
    print("④ 200 行上限 / 单行 200 字 / 部分成功不回滚 ✅")


def check_items_mode() -> None:
    """看板逐行输入：空行忽略、行号保持、优先级校验、非对象报错。"""
    parsed = parse_batch_items([
        {"title": "Fix login", "priority": "P1"},
        {"title": "   ", "priority": "P4"},          # 空行忽略
        {"title": "Add export"},                     # 缺省优先级 P2
        {"title": "Docs", "priority": "p3"},         # 大小写归一
        {"title": "Bad prio", "priority": "P9"},     # 非法优先级
        "not-an-object",                             # 结构错误
    ])
    assert [i.title for i in parsed] == ["Fix login", "Add export", "Docs", "Bad prio", ""]
    assert [i.priority for i in parsed] == ["P1", "P2", "P3", "P9", ""]
    assert [i.line for i in parsed] == [1, 3, 4, 5, 6]
    assert [i.status for i in parsed] == ["new", "new", "new", "error", "error"]
    assert "P9" in parsed[3].error and "对象" in parsed[4].error

    try:
        parse_batch_items([{"title": "x"}] * (MAX_BATCH_LINES + 1))
        raise AssertionError("超过行数上限应报错")
    except ValueError as e:
        assert "最多" in str(e)
    try:
        parse_batch_items("not-a-list")  # type: ignore[arg-type]
        raise AssertionError("items 非数组应报错")
    except ValueError as e:
        assert "数组" in str(e)

    tasks, agents = _env()
    res = batch_create(agents, {
        "project": "p",
        "items": [
            {"title": "Row one", "priority": "P0"},
            {"title": "", "priority": "P3"},
            {"title": "Row three", "priority": "P2"},
            {"title": "Row one", "priority": "P1"},
        ],
        "defaults": {"labels": ["rows"]},
    })
    assert res["created_count"] == 2, res
    assert res["skipped_count"] == 1, res
    assert res["skipped"][0]["line"] == 4
    assert res["skipped"][0]["duplicate_of_line"] == 1
    assert [i["line"] for i in res["items"]] == [1, 3, 4]
    created = parse_task_file(tasks / f"{res['created'][0]['id']}.md")
    assert created.priority == "P0" and created.labels == ["rows"]

    preview = batch_create(agents, {
        "project": "p",
        "items": [{"title": "Preview only", "priority": "P1"}],
        "dry_run": True,
    })
    assert preview["created_count"] == 0
    assert preview["items"][0]["status"] == "new"
    print("⑤ 逐行 items：空行忽略 / 行号保持 / 优先级校验 / 去重 / dry-run ✅")


def main() -> int:
    check_parse()
    check_dedupe()
    check_dry_run_and_defaults()
    check_limits_and_partial()
    check_items_mode()
    print("\n任务源 M1 批量添加自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
