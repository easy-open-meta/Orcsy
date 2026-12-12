"""任务正文保护 + 审查范围必填 + minor 不阻塞回归 的自检（2026-12-09）。

覆盖：
1. `_set_status` 替换结果节时不再吞掉任务正文（标记 + 旧格式安全边界）；
2. PM 拆单给 QA/UI/安全审查角色时，description 必填（至少 20 字）；
3. 只读验证角色只有 minor 问题时直接完成，不进入无限 wait_retest。

运行：uv run python tests/test_task_scope_and_bug_gate.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.agent import (
    _result_block,
    _strip_result_section,
    ProjectAgent,
)
from orcsy.config import LLMConfig, ProjectConfig
from orcsy.executor import _bug_gate
from orcsy.task_model import _agent_result_summary
from orcsy.tools import ToolContext, dispatch_tool


def test_strip_result_preserves_body() -> None:
    legacy = (
        "---\nstatus: open\n---\n"
        "## Agent 处理结果\n\n- 时间：2026-12-09 02:45\n- 结果：done\n"
        "- 摘要：本轮审查完成\n\n"
        "任务范围：审查 6 个页面（登录/首页/结算/房态/基准/客户）\n\n"
        "## 执行进度\n- 2026-12-09 02:45 开始执行\n"
    )
    out = _strip_result_section(legacy)
    assert "- 时间：" not in out, out
    assert "任务范围：审查 6 个页面" in out, out
    assert "## 执行进度" in out, out

    marked = "---\nstatus: open\n---\n" + _result_block(
        "- 时间：x\n- 摘要：old") + "\n任务范围：保留我\n\n## 执行进度\n- x\n"
    out2 = _strip_result_section(marked)
    assert "orcsy:agent-result" not in out2, out2
    assert "任务范围：保留我" in out2, out2

    # 任务正文本身以列表开头：结果节与正文之间有空白行，列表范围必须保留
    bullets = (
        "---\nstatus: open\n---\n"
        "## Agent 处理结果\n\n- 时间：x\n- 结果：done\n\n"
        "- 任务范围：页面 A\n- 页面 B\n\n## 执行进度\n- x\n"
    )
    out3 = _strip_result_section(bullets)
    assert "- 时间：" not in out3, out3
    assert "- 任务范围：页面 A" in out3 and "- 页面 B" in out3, out3
    print("ok: 结果节替换保留任务正文（旧格式安全边界 + 新标记精确保留）")


def test_result_summary_ignores_markers() -> None:
    desc = _result_block("- 时间：x\n- 摘要：关键交付") + "\n任务正文\n"
    summary = _agent_result_summary(desc, 2000)
    assert "orcsy:agent-result" not in summary, summary
    assert "关键交付" in summary, summary
    print("ok: 前置任务摘要不含系统标记")


def test_set_status_twice_keeps_scope() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="scope-"))
    try:
        proj = tmp / "proj"
        tasks = proj / "tasks"
        tasks.mkdir(parents=True)
        path = tasks / "P1-scope.md"
        path.write_text(
            "---\ntitle: 审查任务\npriority: P1\nstatus: open\n---\n\n"
            "任务范围：审查 6 个页面（登录/首页/结算/房态/基准/客户）\n",
            encoding="utf-8")
        agent = ProjectAgent(
            ProjectConfig(name="p", path=proj),
            LLMConfig(api_key="k", base_url="http://localhost:9", model="m"),
            state_dir=tmp / "state")
        agent._set_status(path, "in_progress", result_section="- 时间：1\n- 结果：in_progress")
        agent._set_status(path, "done", result_section="- 时间：2\n- 结果：done\n- 摘要：完成")
        text = path.read_text(encoding="utf-8")
        assert text.count("## Agent 处理结果") == 1, text
        assert "任务范围：审查 6 个页面" in text, text
        assert "<!-- orcsy:agent-result:start -->" in text, text
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("ok: 两轮状态回写后任务范围仍在，结果节唯一且有标记")


def _make_task(proj: Path) -> Path:
    tasks = proj / "tasks"
    tasks.mkdir(parents=True, exist_ok=True)
    path = tasks / "P1-parent.md"
    path.write_text("---\ntitle: 父任务\npriority: P1\nstatus: open\n---\n\n拆分我\n",
                    encoding="utf-8")
    return path


def test_verify_task_requires_scope() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="scope-create-"))
    try:
        proj = tmp / "proj"
        task_path = _make_task(proj)
        from orcsy.task_model import parse_task_file
        task = parse_task_file(task_path)
        ctx = ToolContext(root=proj, current_task=task, current_role="pm",
                          team_roles={
                              "pm": {"role": "pm", "name": "PM"},
                              "qa": {"role": "qa", "name": "QA"},
                              "ui_critic": {"role": "ui_critic", "name": "UI"},
                              "backend": {"role": "backend", "name": "后端"},
                          })
        r = dispatch_tool(ctx, "create_tasks", {"tasks": [
            {"title": "QA 回归", "assignee": "qa"}]})
        assert r.startswith("错误") and "必须提供 description" in r, r

        r = dispatch_tool(ctx, "create_tasks", {"tasks": [
            {"title": "QA 回归", "assignee": "qa",
             "description": "覆盖登录/首页/结算页面，验收命令 npm run test:run"},
        ]})
        assert "已创建 1 个子任务" in r, r

        # 开发角色不强制 description（保持旧行为）
        r = dispatch_tool(ctx, "create_tasks", {"tasks": [
            {"title": "后端接口", "assignee": "backend"}], "close_current": False})
        assert "已创建 1 个子任务" in r, r
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("ok: QA/UI/安全子任务必须写审查范围（开发角色不强制）")


def test_bug_gate() -> None:
    assert _bug_gate("qa", "completed", 1, False) == "done"
    assert _bug_gate("ui_critic", "wait_retest", 3, False) == "done"
    assert _bug_gate("qa", "completed", 1, True) == "wait"
    assert _bug_gate("qa", "wait_retest", 1, True) == "wait"
    assert _bug_gate("qa", "wait_retest", 0, False) == "wait"
    assert _bug_gate("backend", "wait_retest", 0, False) == "wait"
    assert _bug_gate("backend", "completed", 0, False) == ""
    assert _bug_gate("qa", "blocked", 2, True) == ""
    print("ok: 只有 blocker/major 触发等待回归，minor 登记后完成")


def main() -> int:
    _stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(_stdout_reconfigure):
        _stdout_reconfigure(encoding="utf-8", errors="replace")
    test_strip_result_preserves_body()
    test_result_summary_ignores_markers()
    test_set_status_twice_keeps_scope()
    test_verify_task_requires_scope()
    test_bug_gate()
    print("\n任务正文保护 / 审查范围必填 / minor 不阻塞 自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
