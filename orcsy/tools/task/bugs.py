"""report_bug 缺陷提单与 reassign_task 指派工具。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING

from orcsy.tasks.model import (
    _set_frontmatter_field,
    append_progress,
    parse_task_file,
    priority_rank,
    set_task_file_assignee,
)

if TYPE_CHECKING:
    from orcsy.tools import ToolContext

from orcsy.tools.task.finish import _notify_reassign_to_chat, log


def tool_report_bug(ctx: ToolContext, args: dict) -> str:
    """测试工程师（QA）在联调中发现问题时，向项目任务队列新建 Bug 任务。"""
    task = ctx.current_task
    if task is None or getattr(task, "path", None) is None:
        return "错误：无法确定当前任务，不能创建 Bug 任务"

    items = args.get("bugs")
    if not isinstance(items, list) or not (1 <= len(items) <= 10):
        return "错误：bugs 必须是 1~10 个 Bug 描述对象的数组"

    tasks_dir = Path(task.path).parent
    done_dir = tasks_dir / "done"
    existing_stems = {p.stem for p in tasks_dir.glob("*.md")} if tasks_dir.is_dir() else set()
    done_stems = {p.stem for p in done_dir.glob("*.md")} if done_dir.is_dir() else set()
    used_stems = existing_stems | done_stems

    orders = []
    if tasks_dir.is_dir():
        for p in tasks_dir.glob("*.md"):
            try:
                o = parse_task_file(p).order
            except Exception:  # noqa: BLE001
                continue
            if o is not None:
                orders.append(o)
    next_order = (max(orders) + 1) if orders else 1

    fix_roles: set[str] | None = None
    if ctx.team_roles is not None:
        devs = {k for k, v in ctx.team_roles.items()
                if v.get("role") not in ("pm", "qa", "architect")}
        fix_roles = devs if devs else {k for k in ctx.team_roles if k != ctx.current_role}

    prepared: list[dict] = []
    for idx, it in enumerate(items):
        if not isinstance(it, dict):
            return "错误：bugs 每项必须是对象"
        title = str(it.get("title") or "").strip()
        if not title:
            return f"错误：第 {idx + 1} 个 Bug 缺少 title"
        if len(title) > 80:
            return f"错误：第 {idx + 1} 个 Bug 标题过长（≤80 字符）"
        repro = str(it.get("repro_steps") or "").strip()
        expected = str(it.get("expected") or "").strip()
        actual = str(it.get("actual") or "").strip()
        if not repro or not expected or not actual:
            return f"错误：第 {idx + 1} 个 Bug「{title}」必须填写 repro_steps、expected 与 actual"

        severity = str(it.get("severity") or "major").strip().lower()
        if severity not in ("blocker", "major", "minor"):
            return f"错误：第 {idx + 1} 个 Bug 的 severity 不合法：{severity}（应为 blocker/major/minor）"

        priority = str(it.get("priority") or "P1").strip().upper()
        if priority_rank(priority) > 4:
            return f"错误：第 {idx + 1} 个 Bug 优先级不合法：{priority}（P0~P3）"

        assignee = str(it.get("assignee") or "").strip()
        if fix_roles is not None:
            if not assignee:
                return (
                    f"错误：第 {idx + 1} 个 Bug「{title}」必须指派修复角色 assignee。"
                    f"可用开发角色：{', '.join(sorted(fix_roles))}"
                )
            if assignee not in fix_roles:
                return (
                    f"错误：第 {idx + 1} 个 Bug 指派的角色 {assignee!r} 无效或不可接 Bug。"
                    f"可用开发角色：{', '.join(sorted(fix_roles))}"
                )
        elif not assignee:
            assignee = "backend"

        evidence = str(it.get("evidence") or "").strip()
        slug = re.sub(r"\s+", "-", title)
        slug = re.sub(r"[^\w\-]", "", slug).strip("-")[:36].strip("-") or "issue"
        base = f"{priority}-bug-{slug}"
        stem, n = base, 2
        while stem in used_stems:
            stem = f"{base}-{n}"
            n += 1
        used_stems.add(stem)

        prepared.append({
            "stem": stem,
            "title": title,
            "priority": priority,
            "severity": severity,
            "assignee": assignee,
            "repro": repro,
            "expected": expected,
            "actual": actual,
            "evidence": evidence,
        })

    created: list[str] = []
    parent_depth = int(getattr(task, "split_depth", 0) or 0)
    for p in prepared:
        fm = [
            "---",
            f"title: {json.dumps('[Bug] ' + p['title'], ensure_ascii=False)}",
            f"priority: {p['priority']}",
            "status: open",
            f"order: {next_order}",
            f"assignee: {p['assignee']}",
            f"labels: [bug, qa-found, {p['severity']}]",
            f"parent_id: {task.id}",
            f"split_depth: {max(1, parent_depth)}",
            f"created_by: {ctx.current_role or 'qa'}",
            "---",
        ]
        next_order += 1
        body_parts = [
            f"## 缺陷说明\n\n- 来源联调任务：{task.id}\n- 严重程度：{p['severity']}\n- 责任角色：{p['assignee']}",
            f"## 复现步骤\n\n{p['repro']}",
            f"## 期望结果\n\n{p['expected']}",
            f"## 实际现象\n\n{p['actual']}",
        ]
        if p["evidence"]:
            body_parts.append(f"## 调试证据\n\n{p['evidence']}")
        (tasks_dir / f"{p['stem']}.md").write_text(
            "\n".join(fm) + "\n\n" + "\n\n".join(body_parts) + "\n",
            encoding="utf-8",
        )
        created.append(p["stem"])
        ctx.created_bugs.append(p["stem"])
        ctx.created_bug_severities.append(p["severity"])

    append_progress(
        Path(task.path),
        f"🐞 联调发现 {len(created)} 个 Bug 已派发：{'、'.join(created)}",
    )
    log.info("report_bug：%s（来源任务 %s）", created, task.id)
    summary_items = ", ".join(f"{p['stem']} -> {p['assignee']}" for p in prepared)
    return (
        f"已创建 {len(created)} 个 Bug 任务：{summary_items}。\n"
        "请结束本轮调试（如先停止临时开发服务），然后调用 "
        "finish(action=\"wait_retest\", summary=\"发现 Bug 已派发修复，等待回归验证\")，"
        "系统会自动将以上 Bug 挂靠为本测试任务的前置依赖，待修复完成后自动唤醒回归测试。"
    )


def tool_reassign_task(ctx: ToolContext, args: dict) -> str:
    """项目经理（PM）判定无需拆分时，直接将当前任务指派给对应开发/测试角色。"""
    task = ctx.current_task
    if task is None or getattr(task, "path", None) is None:
        return "错误：无法确定当前任务，不能直接指派"

    assignee = str(args.get("assignee") or "").strip()
    if not assignee:
        return "错误：assignee 不能为空"

    if ctx.team_roles is not None:
        non_pm = {k for k, v in ctx.team_roles.items() if v.get("role") != "pm"}
        valid = non_pm if non_pm else set(ctx.team_roles.keys())
        if assignee not in valid:
            return (
                f"错误：目标角色 {assignee!r} 不在本项目可用角色列表内。"
                f"可用角色：{', '.join(sorted(valid))}"
            )

    priority = str(args.get("priority") or "").strip().upper()
    if priority:
        if priority_rank(priority) > 4:
            return f"错误：优先级不合法：{priority}（P0~P3）"
        _set_frontmatter_field(Path(task.path), None, "priority", priority)

    note = str(args.get("note") or "").strip()
    if not set_task_file_assignee(Path(task.path), assignee):
        return "错误：写入任务指派字段失败"

    ctx.reassigned_to = assignee
    _notify_reassign_to_chat(ctx, task, assignee, note)
    msg = f"👑 项目经理直接指派给 [{assignee}]" + (f"：{note}" if note else "")
    append_progress(Path(task.path), msg)
    log.info("reassign_task：%s -> %s", task.id, assignee)
    return (
        f"已将当前任务直接指派给 {assignee}（无需拆分子任务）。"
        f"请立即调用 finish(action=\"split\", summary=\"单任务直接指派给 {assignee}\") 交接。"
    )
