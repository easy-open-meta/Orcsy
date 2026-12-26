"""delegate_explore / read_task_state / post_task_comment 工具。"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from orcsy.tools import ToolContext

from orcsy.tools.task.finish import _chat_author, log


def tool_delegate_explore(ctx: ToolContext, args: dict) -> str:
    """并发派生多个轻量只读子代理，执行并行代码检索与架构摸底。"""
    if ctx.is_subagent:
        return (
            "错误：当前已处于子代理执行环境中，严禁递归派生更多子代理（深度上限=1）。"
            "请使用基础只读工具（list_dir / grep / read_file）完成本次调研并 finish。"
        )

    if ctx.subagent_call_count >= 2:
        return "错误：当前任务内子代理并发探索已达上限（已调用 2 批次）。请基于已有探索报告推进后续开发或拆单决策。"

    subagents_data = args.get("subagents")
    if not isinstance(subagents_data, list) or not subagents_data:
        return "错误：必须通过 subagents 数组指定 1~4 个子代理任务（每项包含 name 和 focus）。"

    if len(subagents_data) > 4:
        return f"错误：单次最多允许派生 4 个子代理（当前：{len(subagents_data)} 项）。请合并精简后重试。"

    llm_cfg = getattr(ctx, "llm_config", None)
    if not llm_cfg:
        return "错误：当前执行环境未绑定大模型配置，无法派生子代理。"

    from orcsy.runtime.subagent import run_subagents_fan_out
    ctx.subagent_call_count += 1
    report, usage = run_subagents_fan_out(
        parent_ctx=ctx,
        subagents_data=subagents_data,
        llm_cfg=llm_cfg,  # type: ignore[arg-type]
    )

    if ctx.subagent_usage is not None:
        ctx.subagent_usage["turns"] += usage["turns"]
        ctx.subagent_usage["prompt_tokens"] += usage["prompt_tokens"]
        ctx.subagent_usage["completion_tokens"] += usage["completion_tokens"]

    return report


def tool_read_task_state(ctx: ToolContext, args: dict) -> str:
    """Read compact externalized progress state for the current task (CTX-03)."""
    task = ctx.current_task
    if task is None or not getattr(task, "path", None):
        return "Error: no active task is available to read progress state for."
    try:
        from orcsy.tasks.state import progress_summary, tasks_dir_for_path
        summary = progress_summary(tasks_dir_for_path(Path(task.path)), task.id)
    except Exception as e:  # noqa: BLE001 — state read is best-effort
        return f"Error: failed to read task progress state: {e}"
    if not summary:
        return f"No externalized progress state recorded yet for task {task.id}."
    return summary


def tool_post_task_comment(ctx: ToolContext, args: dict) -> str:
    """Append an Agent-authored comment to the current task's comment thread.

    Commenting is communication only: it does not alter task status or code.
    Use it before finish(action="blocked") when a human decision/approval is needed.
    """
    task = ctx.current_task
    if task is None or getattr(task, "path", None) is None:
        return "Error: no active task is available to comment on."
    task_path = Path(task.path)
    if task_path.parent.name == "done" or str(getattr(task, "status", "") or "") in ("done", "cancelled"):
        return "Error: archived or terminal tasks are read-only; cannot post a comment."
    body = str(args.get("body") or "").strip()
    if not body:
        return "Error: body must be a non-empty string."
    try:
        from orcsy.tasks.comments import MAX_BODY_CHARS, append_comment
    except Exception as e:  # noqa: BLE001
        return f"Error: task comment module unavailable: {e}"
    if len(body) > MAX_BODY_CHARS:
        return f"Error: comment is too long ({len(body)} chars); maximum is {MAX_BODY_CHARS}."
    author = _chat_author(ctx)
    try:
        rec = append_comment(
            task_path.parent, task.id,
            author=author, body=body, mentions=[], kind="comment",
            run_id=str(getattr(ctx.run_recorder, "run_id", "") or ""),
        )
    except Exception as e:  # noqa: BLE001
        return f"Error: failed to save task comment: {e}"
    log.info("post_task_comment：%s/%s 由 %s（%d 字）",
             ctx.project_name or "-", task.id, author.get("id") or "agent", len(body))
    return (
        f"Comment posted to task {task.id} (comment id: {rec['id']}). "
        "Task state is unchanged. If you need a human decision, call finish(action=\"blocked\", ...) next."
    )
