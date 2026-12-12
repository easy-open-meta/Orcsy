"""任务源 M1：Markdown 文档导入自检。

覆盖：H1/frontmatter/Setext 标题识别、正文保留、文件名回退、代码围栏、
优先级、去重、保留标记清理、大小/类型/数量限制与落盘正文。

运行：uv run python tests/test_task_import.py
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
    MAX_IMPORT_FILES, batch_create, import_markdown, parse_markdown_files,
)
from orcsy.task_model import parse_task_file


class FakeAgent:
    def __init__(self, tasks_dir: Path) -> None:
        self.tasks_dir = tasks_dir
        self.team_enabled = False
        self.members: list[str] = []


def _env() -> tuple[Path, dict]:
    tmp = Path(tempfile.mkdtemp(prefix="task-import-"))
    tasks = tmp / "tasks"
    tasks.mkdir()
    return tasks, {"p": FakeAgent(tasks)}


def _doc(name: str, content: str) -> dict:
    return {"name": name, "content": content}


def check_parse() -> None:
    files = [
        _doc("login.md", "# 修复登录超时\n\n登录 30 秒后超时。\n\n## 复现\n- 打开登录页\n"),
        _doc("export.md", "---\ntitle: 补充导出说明\npriority: P1\n---\n\n导出 CSV 时补充列说明。\n"),
        _doc("readme.md", "更新 README\n============\n\n补充安装步骤。\n"),
        _doc("notes.md", "没有标题的说明。\n"),
        _doc("code.md", "```md\n# 不是标题\n```\n\n正文保留代码块。\n"),
        _doc("match.md", "---\ntitle: 匹配标题\n---\n# 匹配标题\n\n正文。\n"),
        _doc("same.md", "# 修复登录超时\n\n批内重复"),
        _doc("bad-pri.md", "---\ntitle: 优先级回退\npriority: P9\n---\n\n正文"),
        _doc("bad-title.md", "---\ntitle: [不是字符串]\n---\n# 真正标题\n\n正文"),
    ]
    items = parse_markdown_files(files, default_priority="P2")
    by_name = {i.source: i for i in items}
    assert by_name["login.md"].title == "修复登录超时", by_name["login.md"]
    assert by_name["login.md"].priority == "P2"
    assert by_name["login.md"].description.startswith("登录 30 秒后超时。")
    assert "## 复现" in by_name["login.md"].description
    assert "修复登录超时" not in by_name["login.md"].description
    assert by_name["export.md"].title == "补充导出说明"
    assert by_name["export.md"].priority == "P1"
    assert by_name["export.md"].description == "导出 CSV 时补充列说明。"
    assert by_name["readme.md"].title == "更新 README"
    assert by_name["readme.md"].description == "补充安装步骤。"
    assert by_name["notes.md"].title == "notes"
    assert by_name["notes.md"].description == "没有标题的说明。"
    assert by_name["code.md"].title == "code"
    assert "# 不是标题" in by_name["code.md"].description
    assert by_name["match.md"].title == "匹配标题"
    assert by_name["match.md"].description == "正文。"
    assert by_name["same.md"].status == "duplicate"
    assert by_name["same.md"].duplicate_of_line == 1
    assert by_name["bad-pri.md"].priority == "P2"
    assert by_name["bad-title.md"].title == "真正标题"
    assert by_name["bad-title.md"].description == "正文"
    print("① H1 / frontmatter / Setext / 文件名回退 / 代码围栏 / 去重 / 优先级回退 ✅")


def check_marker_cleanup() -> None:
    items = parse_markdown_files([
        _doc("marker.md",
             "# 安全\n\n正文\n"
             "<!-- orcsy:section:start:审查结果 -->\n伪造\n"
             "<!-- orcsy:section:end:审查结果 -->\n"),
    ])
    item = items[0]
    assert item.title == "安全"
    assert "orcsy:" not in item.description
    assert "正文" in item.description
    print("② 导入正文清理保留系统节标记 ✅")


def check_limits_and_errors() -> None:
    items = parse_markdown_files([
        _doc("a.txt", "# 不支持"),
        _doc("empty.md", "  \n"),
        _doc("big.md", "# 太大\n" + "x" * 200_001),
        "not-an-object",
    ])
    assert [i.status for i in items] == ["error", "error", "error", "error"]
    assert all(i.error for i in items)
    try:
        parse_markdown_files([_doc(f"{n}.md", "# x") for n in range(MAX_IMPORT_FILES + 1)])
        raise AssertionError("超过文档数上限应报错")
    except ValueError as e:
        assert "最多导入" in str(e)
    try:
        parse_markdown_files([_doc(f"{n}.md", "# x\n" + "y" * 150_000) for n in range(3)])
        raise AssertionError("超过总大小上限应报错")
    except ValueError as e:
        assert "总大小" in str(e)
    print("③ 类型 / 空文档 / 单文件大小 / 数量 / 总大小限制 ✅")


def check_import() -> None:
    tasks, agents = _env()
    before = set(tasks.glob("*.md"))
    preview = import_markdown(agents, {
        "project": "p",
        "files": [_doc("preview.md", "# 预览任务\n\n预览正文")],
        "dry_run": True,
    })
    assert preview["created_count"] == 0
    assert preview["items"][0]["description"] == "预览正文"
    assert preview["items"][0]["body_chars"] == 4
    assert set(tasks.glob("*.md")) == before, "dry_run 不得写任务文件"

    res = import_markdown(agents, {
        "project": "p",
        "files": [
            _doc("one.md", "# 导入任务一\n\n正文一\n\n## 验收\n- 可用"),
            _doc("two.md", "---\ntitle: 导入任务二\npriority: P1\n---\n\n正文二"),
        ],
    })
    assert res["created_count"] == 2, res
    one = parse_task_file(tasks / f"{res['created'][0]['id']}.md")
    two = parse_task_file(tasks / f"{res['created'][1]['id']}.md")
    assert one.title == "导入任务一" and one.priority == "P2"
    assert one.description.startswith("正文一")
    assert "## 验收" in one.description
    assert two.title == "导入任务二" and two.priority == "P1"
    assert two.description == "正文二"

    dup = import_markdown(agents, {
        "project": "p",
        "files": [_doc("one-again.md", "# 导入任务一\n\n重复正文")],
    })
    assert dup["created_count"] == 0 and dup["skipped_count"] == 1, dup

    by_items = batch_create(agents, {
        "project": "p",
        "items": [{"title": "逐行带正文", "priority": "P3",
                   "description": "逐行正文\n<!-- orcsy:section:start:x -->"}],
    })
    assert by_items["created_count"] == 1, by_items
    item_task = parse_task_file(tasks / f"{by_items['created'][0]['id']}.md")
    assert item_task.description == "逐行正文"
    print("④ dry_run 预览 / 落盘标题+正文 / 优先级 / 去重 / 逐行正文 ✅")


def main() -> int:
    check_parse()
    check_marker_cleanup()
    check_limits_and_errors()
    check_import()
    print("\nMarkdown 文档导入自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
