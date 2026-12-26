"""create_tasks 拆单编排工具。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING

from orcsy.tasks.model import (
    append_progress,
    detect_dependency_cycle,
    extract_original_requirement,
    parse_task_file,
    priority_rank,
    task_original_requirement,
)

if TYPE_CHECKING:
    from orcsy.tools import ToolContext

from orcsy.tools.task.finish import _has_existing_enabled_qa_task, _notify_split_to_chat, _requirement_asks_qa, log


def tool_create_tasks(ctx: ToolContext, args: dict) -> str:
    """把当前任务拆分为若干子任务（写入本项目任务队列），并可选关闭当前任务。

    支持：
    - assignee：指派负责角色（项目小组模式下校验是否在已启用可指派角色内）；
    - depends_on / depends_on_refs：声明外部前置任务 ID 或批内下标依赖，落盘前校验环依赖；
    - estimate_minutes：预估耗时，供动态重规划（ORC-01）判断是否超时；
    - parent_id / split_depth / created_by：防递归无限拆分与链路追踪。
    """
    task = ctx.current_task
    if task is None or getattr(task, "path", None) is None:
        return "错误：无法确定当前任务（上下文未注入任务信息），不能拆分"
    items = args.get("tasks")
    if not isinstance(items, list) or not (1 <= len(items) <= 10):
        return "错误：tasks 必须是 1~10 个 {title, description?, priority?} 的数组"

    # 项目小组模式下的防无限递归拆分校验
    parent_depth = int(getattr(task, "split_depth", 0) or 0)
    if ctx.team_roles is not None and ctx.current_role:
        cur_info = ctx.team_roles.get(ctx.current_role, {})
        if cur_info.get("role") == "pm" and parent_depth >= max(1, int(ctx.max_split_depth or 1)):
            return (
                f"错误：当前任务拆分深度已达上限（split_depth={parent_depth}），"
                "禁止继续拆分，请使用 reassign_task 直接指派给执行角色。"
            )

    # 原始需求明确要求 QA/测试/验证时，防止 PM 漏建 QA 子任务（可用 skip_qa_reason 豁免）。
    if ctx.team_roles:
        has_qa_role = any(
            str((info or {}).get("role") or "") == "qa"
            for info in ctx.team_roles.values()
            if isinstance(info, dict)
        )
        if has_qa_role:
            try:
                root_req = (task_original_requirement(task)
                            or extract_original_requirement(getattr(task, "description", "")))
            except Exception:  # noqa: BLE001 — 守卫读取失败不阻塞拆分
                root_req = extract_original_requirement(getattr(task, "description", ""))
            if _requirement_asks_qa(root_req):
                qa_in_items = any(
                    isinstance(it, dict)
                    and str((ctx.team_roles.get(str(it.get("assignee") or "").strip())
                               or {}).get("role") or "") == "qa"
                    for it in items
                )
                skip_reason = str(args.get("skip_qa_reason") or "").strip()
                if (not qa_in_items
                        and not skip_reason
                        and not _has_existing_enabled_qa_task(
                            Path(task.path).parent, ctx.team_roles)):
                    return (
                        "错误：原始需求包含 QA/测试/验证/验收要求，且当前项目小组有可用的 QA 角色；"
                        "create_tasks 必须包含至少一个指派给 qa 角色的验收/测试子任务（通常依赖实现任务）。"
                        "如果确实不需要独立 QA 子任务，请传 skip_qa_reason 说明原因。"
                    )

    tasks_dir = Path(task.path).parent
    done_dir = tasks_dir / "done"
    existing_stems = {p.stem for p in tasks_dir.glob("*.md")} if tasks_dir.is_dir() else set()
    done_stems = {p.stem for p in done_dir.glob("*.md")} if done_dir.is_dir() else set()
    known_task_ids = existing_stems | done_stems
    used_stems = set(known_task_ids)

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
    default_priority = str(getattr(task, "priority", "") or "P2").upper()

    assignable_roles: set[str] | None = None
    if ctx.team_roles is not None:
        non_pm = {k for k, v in ctx.team_roles.items() if v.get("role") != "pm"}
        assignable_roles = non_pm if non_pm else set(ctx.team_roles.keys())

    # 第一遍：字段校验与文件名预分配
    prepared: list[dict] = []
    for idx, it in enumerate(items):
        if not isinstance(it, dict):
            return "错误：tasks 的每项必须是 {title, description?, priority?} 对象"
        title = str(it.get("title") or "").strip()
        if not title:
            return "错误：子任务 title 不能为空"
        if len(title) > 80:
            return f"错误：子任务 title 过长（≤80 字符）：{title[:30]}…"
        priority = str(it.get("priority") or default_priority).strip().upper()
        if priority_rank(priority) > 4:
            return f"错误：子任务优先级不合法：{priority}（P0~P3）"
        description = str(it.get("description") or "").strip()

        assignee = str(it.get("assignee") or "").strip()
        if assignable_roles is not None:
            if not assignee:
                return (
                    f"错误：第 {idx + 1} 个子任务「{title}」必须指定 assignee 负责角色。"
                    f"本项目当前可用角色：{', '.join(sorted(assignable_roles))}"
                )
            if assignee not in assignable_roles:
                return (
                    f"错误：第 {idx + 1} 个子任务指派的角色 {assignee!r} 不可用或未启用。"
                    f"本项目当前可用角色：{', '.join(sorted(assignable_roles))}"
                )
            role_type = str((ctx.team_roles.get(assignee) or {}).get("role") or "")
            if role_type in ("qa", "ui_critic", "security") and len(description) < 20:
                return (
                    f"错误：第 {idx + 1} 个子任务「{title}」指派给 {role_type}，"
                    "必须提供 description 说明审查范围与验收标准（至少 20 字）。"
                    "QA 写清模块/页面范围与验收命令；UI 审查写清 路由/页面清单 × "
                    "视口(1440/375) × 主题(明/暗) 的覆盖矩阵，避免每轮重新猜审查范围。"
                )
            if role_type == "architect" and len(description) < 20:
                return (
                    f"错误：第 {idx + 1} 个子任务「{title}」指派给 architect，"
                    "必须提供 description 写明完整需求、技术约束、交付物与验收标准（至少 20 字）。"
                )

        labels_raw = it.get("labels")
        labels: list[str] = []
        if isinstance(labels_raw, list):
            labels = [str(x).strip() for x in labels_raw if str(x).strip()]

        # 执行前人工审批标注（三态）：True 必等、False 必不等、缺省继承全局开关
        rha_raw = it.get("requires_human_approval")
        if rha_raw is not None and not isinstance(rha_raw, bool):
            return (f"错误：第 {idx + 1} 个子任务的 requires_human_approval "
                    "必须是布尔值（true/false）或省略")
        requires_human_approval: bool | None = rha_raw

        ext_deps_raw = it.get("depends_on")
        ext_deps: list[str] = []
        if isinstance(ext_deps_raw, list):
            ext_deps = [str(x).strip() for x in ext_deps_raw if str(x).strip()]

        refs_raw = it.get("depends_on_refs")
        refs: list[int] = []
        if refs_raw is not None:
            if not isinstance(refs_raw, list):
                return f"错误：第 {idx + 1} 个子任务的 depends_on_refs 必须是整数下标数组"
            for r in refs_raw:
                if not isinstance(r, int) or isinstance(r, bool) or not (0 <= r < len(items)):
                    return f"错误：第 {idx + 1} 个子任务的 depends_on_refs 下标 {r!r} 越界（有效 0~{len(items) - 1}）"
                if r == idx:
                    return f"错误：第 {idx + 1} 个子任务不能依赖自身（depends_on_refs={r}）"
                refs.append(r)

        estimate_raw = it.get("estimate_minutes")
        estimate: int | None = None
        if estimate_raw is not None:
            if (isinstance(estimate_raw, bool) or not isinstance(estimate_raw, int)
                    or not 1 <= estimate_raw <= 1440):
                return f"错误：第 {idx + 1} 个子任务的 estimate_minutes 应为 1~1440 的整数"
            estimate = estimate_raw

        slug = re.sub(r"\s+", "-", title)
        slug = re.sub(r"[^\w\-]", "", slug).strip("-")[:40].strip("-") or "task"
        base = f"{priority}-{slug}"
        stem, n = base, 2
        while stem in used_stems:
            stem = f"{base}-{n}"
            n += 1
        used_stems.add(stem)

        prepared.append({
            "stem": stem,
            "title": title,
            "priority": priority,
            "description": description,
            "assignee": assignee,
            "labels": labels,
            "requires_human_approval": requires_human_approval,
            "ext_deps": ext_deps,
            "refs": refs,
            "estimate_minutes": estimate,
        })

    # 第二遍：翻译批内下标依赖 depends_on_refs + 校验存在性 + 环检测
    planned_stems = {p["stem"] for p in prepared}
    all_valid_ids = known_task_ids | planned_stems
    extra_edges: dict[str, list[str]] = {}
    for p in prepared:
        merged_deps: list[str] = []
        seen_d: set[str] = set()
        for r in p["refs"]:
            target = prepared[r]["stem"]
            if target not in seen_d:
                seen_d.add(target)
                merged_deps.append(target)
        for d in p["ext_deps"]:
            if d == p["stem"]:
                return f"错误：子任务 {p['stem']} 不能依赖自身"
            if d not in all_valid_ids:
                return f"错误：子任务「{p['title']}」引用的前置任务 {d!r} 不存在"
            if d not in seen_d:
                seen_d.add(d)
                merged_deps.append(d)
        p["depends_on"] = merged_deps
        if merged_deps:
            extra_edges[p["stem"]] = merged_deps

    if extra_edges:
        cyc = detect_dependency_cycle(tasks_dir, extra_edges=extra_edges)
        if cyc:
            return f"错误：子任务依赖存在循环（{' -> '.join(cyc)}），请调整 depends_on / depends_on_refs"

    # 第三遍：统一落盘
    created: list[str] = []
    for p in prepared:
        t_val = p["title"]
        t_yaml = (json.dumps(t_val, ensure_ascii=False)
                  if any(ch in t_val for ch in (":", "#", "[", "]", "{", "}", '"', "'"))
                  else t_val)
        fm = [
            "---",
            f"title: {t_yaml}",
            f"priority: {p['priority']}",
            "status: open",
            f"order: {next_order}",
        ]
        if p["assignee"]:
            fm.append(f"assignee: {p['assignee']}")
        if p["labels"]:
            fm.append("labels: [" + ", ".join(p["labels"]) + "]")
        if p["depends_on"]:
            fm.append("depends_on: [" + ", ".join(p["depends_on"]) + "]")
        if p.get("estimate_minutes"):
            fm.append(f"estimate_minutes: {p['estimate_minutes']}")
        if p["requires_human_approval"] is not None:
            fm.append(f"requires_human_approval: "
                      f"{'true' if p['requires_human_approval'] else 'false'}")
        if ctx.team_roles is not None or parent_depth > 0:
            fm.append(f"parent_id: {task.id}")
            fm.append(f"split_depth: {parent_depth + 1}")
            if ctx.current_role:
                fm.append(f"created_by: {ctx.current_role}")
        fm.append("---")
        next_order += 1
        body = p["description"] or p["title"]
        (tasks_dir / f"{p['stem']}.md").write_text(
            "\n".join(fm) + "\n\n" + body + "\n", encoding="utf-8")
        created.append(p["stem"])

    _notify_split_to_chat(ctx, task, prepared)
    try:
        from orcsy.runtime.replanning import record_split
        record_split(tasks_dir, task, prepared, created)
    except Exception:  # noqa: BLE001 — 计划快照是旁路
        pass

    lines = [f"已创建 {len(created)} 个子任务（status=open，按优先级与手动序领取）："
             + "、".join(created)]
    if bool(args.get("close_current", True)):
        # 不在这里提前把任务文件改成 done：执行线程尚未结束，看门狗每 10s 巡检
        # 发现「执行中但状态不是 in_progress」会判定状态漂移并强制停止，导致
        # 拆分成功的任务被误记为 cancelled（实测 create_tasks 后 1~8 秒必现）。
        # 状态写回与归档统一由执行器收到 finish(action="split") 后完成。
        append_progress(Path(task.path),
                        f"✂ 已成功拆分为 {len(created)} 个子任务：{'、'.join(created)}"
                        "（等待 finish(split) 归档交接，由子任务接力推进）")
        lines.append(f"已创建 {len(created)} 个子任务并指派。原任务已圆满完成拆分，"
                     "请立即调用 finish(action=\"split\", summary=一句话拆分总结) 进行归档交接。")
    else:
        lines.append("当前任务保持原状态。")
    log.info("create_tasks：%s（当前任务 %s）", created, task.id)
    return "\n".join(lines)
