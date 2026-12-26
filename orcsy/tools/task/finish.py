"""任务 finish 协议、共享辅助与子代理/拆单通知。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from orcsy.runtime.logging_setup import get_logger
from orcsy.tasks.model import (
    parse_task_file,
)

if TYPE_CHECKING:
    from orcsy.tools import ToolContext

log = get_logger("tools.task")


_QA_REQUIREMENT_RE = re.compile(
    r"(?i)(?:\b(?:qa|pytest|unittest|tests?|testing|verify|verification|acceptance)\b"
    r"|测试|验证|验收|回归)"
)


def _requirement_asks_qa(requirement: str) -> bool:
    return bool(_QA_REQUIREMENT_RE.search(requirement or ""))


def _has_existing_enabled_qa_task(tasks_dir: Path, team_roles: dict) -> bool:
    if not tasks_dir.is_dir():
        return False
    for p in tasks_dir.glob("*.md"):
        t = parse_task_file(p)
        if t.error or t.status not in ("open", "in_progress"):
            continue
        if str((team_roles.get(t.assignee) or {}).get("role") or "") == "qa":
            return True
    return False


class FinishSignal(Exception):
    """工具 finish 抛出的任务结束信号，payload 即结论 JSON 参数。"""

    def __init__(self, payload: dict) -> None:
        self.payload = payload
        super().__init__("finish")


def tool_finish(ctx: ToolContext, args: dict) -> str:
    """Agent 主动结束任务并给出结构化结论；由执行器捕获处理。"""
    action = str(args.get("action") or "").strip().lower()
    if action == "completed" and getattr(
            ctx, "rework_verification_required", False):
        entries = (ctx.evidence or {}).get("verification") or []
        ok = any(int(v.get("exit_code", -1)) == 0 for v in entries
                 if isinstance(v, dict))
        if not ok:
            return (
                "错误：这是返工轮，完成前必须运行相关测试/构建并留下成功证据"
                "（test/build/lint/typecheck，run_command 会自动记录）。"
                "如果项目确实没有可运行测试，请用 finish(action=\"blocked\") "
                "说明原因并交人工裁决；不要用 completed 假装验证通过。")
    raise FinishSignal(args)


def _chat_author(ctx: ToolContext) -> dict:
    """拆分/指派回写项目群聊时的作者：优先用当前成员显示名（如「项目经理 PM」）。"""
    role_name = ""
    if ctx.team_roles and ctx.current_role:
        role_name = str(ctx.team_roles.get(ctx.current_role, {}).get("name") or ctx.current_role)
    return {"type": "agent", "id": ctx.current_role or "agent",
            "name": role_name or "项目 Agent"}


def _notify_split_to_chat(ctx: ToolContext, task, prepared: list[dict]) -> None:
    """PM 拆分后把子任务逐条回显到项目群聊（用户不只看到「已创建任务」）。"""
    try:
        from orcsy.tasks.chat import append_chat
        lines = [f"已将任务「{task.title}」拆分为 {len(prepared)} 个子任务："]
        for p in prepared:
            a = f"（@{p.get('assignee')}）" if p.get("assignee") else ""
            lines.append(f"- {p['stem']} {p['title']}{a}")
        append_chat(Path(task.path).parent, ctx.project_name or "",
                    author=_chat_author(ctx), body="\n".join(lines),
                    mentions=[], kind="message")
    except Exception as e:  # noqa: BLE001 — 群聊回显是旁路，失败不影响拆分
        log.warning("拆分结果回写项目群聊失败（忽略）：%s", e)


def _notify_reassign_to_chat(ctx: ToolContext, task, assignee: str, note: str) -> None:
    """PM 直接指派（无需拆分）时回显到项目群聊。"""
    try:
        from orcsy.tasks.chat import append_chat
        body = f"已将任务「{task.title}」直接指派给 @{assignee}" + (f"：{note}" if note else "")
        append_chat(Path(task.path).parent, ctx.project_name or "",
                    author=_chat_author(ctx), body=body, mentions=[assignee], kind="message")
    except Exception as e:  # noqa: BLE001 — 群聊回显是旁路
        log.warning("指派结果回写项目群聊失败（忽略）：%s", e)
