"""任务生命周期、拆单编排协议、缺陷提单与子代理并发探索工具集。

包含：
- create_tasks：将任务拆解为子任务并进行 DAG 依赖闭环/环检测；
- report_bug：QA 角色缺陷快速提单并挂靠回归前置依赖；
- reassign_task：PM 角色直接交接指派；
- post_task_comment：Agent 向当前任务评论区发表评论（人工评审/阻塞说明）；
- finish：任务结束协议信号；
- delegate_explore：派出只读子代理并行摸底。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING

from .logging_setup import get_logger
from .task_model import (
    _set_frontmatter_field,
    append_progress,
    detect_dependency_cycle,
    extract_original_requirement,
    parse_task_file,
    priority_rank,
    set_task_file_assignee,
    task_original_requirement,
)

if TYPE_CHECKING:
    from .tools import ToolContext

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
        from .project_chat import append_chat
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
        from .project_chat import append_chat
        body = f"已将任务「{task.title}」直接指派给 @{assignee}" + (f"：{note}" if note else "")
        append_chat(Path(task.path).parent, ctx.project_name or "",
                    author=_chat_author(ctx), body=body, mentions=[assignee], kind="message")
    except Exception as e:  # noqa: BLE001 — 群聊回显是旁路
        log.warning("指派结果回写项目群聊失败（忽略）：%s", e)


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
                    and str(((ctx.team_roles.get(str(it.get("assignee") or "").strip())
                               or {}).get("role") or "")) == "qa"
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
        from .replanning import record_split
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

    from .subagent import run_subagents_fan_out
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
        from .task_state import progress_summary, tasks_dir_for_path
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
        from .task_comments import MAX_BODY_CHARS, append_comment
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


TASK_TOOLS: dict[str, tuple[str, dict, object]] = {
    "post_task_comment": (
        "Post a comment to the current task's comment thread (visible to the human reviewer and teammates)."
        " Comments are asynchronous discussion only: they do not change task status, code, or files."
        " Use it to ask the human for a decision/approval on conflicting or infeasible fixed requirements,"
        " report a blocker, or record review notes before calling finish(action=\"blocked\", ...)."
        " When requesting approval, include the requirement, conflict/risk, options, and recommended option;"
        " write concise English unless the user/task explicitly requires another language.",
        {
            "type": "object",
            "properties": {
                "body": {
                    "type": "string",
                    "description": "Comment text (non-empty, <=4000 chars), plain text/Markdown with concrete context and requested decision.",
                },
            },
            "required": ["body"],
        },
        tool_post_task_comment,
    ),
    "read_task_state": (
        "Read the compact externalized progress state (revision, phase, summary, checkpoints) of the current task. Use it on resume or after context compaction to reload state without replaying the full conversation history.",
        {
            "type": "object",
            "properties": {},
            "required": [],
        },
        tool_read_task_state,
    ),
    "delegate_explore": (
        "Spawn 2-4 lightweight read-only subagents concurrently to explore different modules or investigate questions. The system aggregates their findings into one report. Best for broad code surveys, cross-stack architecture research, or comparative investigation; cuts serial reading turns and latency.",
        {
            "type": "object",
            "properties": {
                "subagents": {
                    "type": "array",
                    "description": "Subagent task list (2-4 recommended, max 4)",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "Short subtask title (e.g. \"Survey backend user data models\")"},
                            "focus": {"type": "string", "description": "Core focus and questions the subagent must answer"},
                            "paths": {"type": "array", "items": {"type": "string"}, "description": "Suggested relative file or directory paths (optional)"},
                        },
                        "required": ["name", "focus"],
                    },
                },
            },
            "required": ["subagents"],
        },
        tool_delegate_explore,
    ),
    "create_tasks": (
        "Split the current task into subtasks and enqueue them in the project (each becomes a standard task file,"
        " status open, priority inherited by default, appended after existing tasks). Use early (first few turns)"
        " when the task clearly exceeds one round's budget (15+ turns, many new files, or a design doc requiring"
        " 2+ days): split first, then finish(action=split); do not continue implementation after splitting."
        " Subtask titles should include an order prefix (e.g. \"1. Complete model layer\"); descriptions must state"
        " scope, relevant design-doc sections, and runnable acceptance commands (e.g. go build ./internal/model),"
        " and document verified current state (which files are done and usable) to avoid duplicate work or false damage."
        " Preserve explicit user constraints verbatim. If the original requirement asks for QA/testing/verification and"
        " a QA role is available, you MUST include a QA subtask (or pass skip_qa_reason explaining why none is needed).",
        {
            "type": "object",
            "properties": {
                "tasks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string",
                                      "description": "Subtask title (<=80 chars, preferably numbered)"},
                            "description": {"type": "string",
                                            "description": "Task body: scope / API contract / acceptance commands / known state"},
                            "priority": {"type": "string", "enum": ["P0", "P1", "P2", "P3"],
                                         "description": "Defaults to current task priority"},
                            "assignee": {"type": "string",
                                         "description": "Owning role ID (required in project team mode, e.g. backend / frontend / qa)"},
                            "depends_on": {"type": "array", "items": {"type": "string"},
                                           "description": "Existing prerequisite task IDs"},
                            "depends_on_refs": {"type": "array", "items": {"type": "integer"},
                                                "description": "0-based indices of other subtasks in this tasks array (e.g. [0, 1] depends on items 1 and 2)"},
                            "labels": {"type": "array", "items": {"type": "string"},
                                       "description": "Task labels (e.g. [\"backend\", \"api\"])"},
                            "requires_human_approval": {"type": "boolean",
                                                        "description": "Require human approval before execution: true=wait, false=no wait, omit=follow global setting (recommended true for high-risk/irreversible or disputed subtasks)"},
                            "estimate_minutes": {"type": "integer", "minimum": 1, "maximum": 1440,
                                                 "description": "Estimated duration (minutes); triggers dynamic replanning when exceeded by factor (ORC-01, when project enables replan)"},
                        },
                        "required": ["title"],
                    },
                    "description": "1-10 subtasks in suggested execution order",
                },
                "close_current": {"type": "boolean",
                                  "description": "Complete and archive the current task after splitting (default true)"},
                "skip_qa_reason": {"type": "string",
                                   "description": "Only when the original requirement mentions testing/QA/verification and you intentionally add no QA subtask: explain why a dedicated QA subtask is unnecessary."},
            },
            "required": ["tasks"],
        },
        tool_create_tasks,
    ),
    "report_bug": (
        "When QA finds a defect during integration testing, create a bug-fix task in the project queue"
        " and assign it to the owning developer role (backend/frontend etc). Must include reproduction steps, expected vs actual behavior.",
        {
            "type": "object",
            "properties": {
                "bugs": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "Short bug title (<=80 chars)"},
                            "assignee": {"type": "string", "description": "Owning developer role ID (e.g. backend / frontend)"},
                            "priority": {"type": "string", "enum": ["P0", "P1", "P2", "P3"],
                                         "description": "Priority (default P1)"},
                            "severity": {"type": "string", "enum": ["blocker", "major", "minor"],
                                         "description": "Severity (default major)"},
                            "repro_steps": {"type": "string", "description": "Detailed reproduction steps"},
                            "expected": {"type": "string", "description": "Expected behavior"},
                            "actual": {"type": "string", "description": "Actual faulty behavior"},
                            "evidence": {"type": "string", "description": "Evidence such as API status code/console errors/screenshot path"},
                        },
                        "required": ["title", "repro_steps", "expected", "actual"],
                    },
                    "description": "1-10 bugs to fix",
                },
            },
            "required": ["bugs"],
        },
        tool_report_bug,
    ),
    "reassign_task": (
        "When PM determines the requirement is already the right size and needs no subtasks, assign it directly"
        " to a target developer/test role to avoid extra task files.",
        {
            "type": "object",
            "properties": {
                "assignee": {"type": "string", "description": "Target owning role ID (e.g. backend / frontend)"},
                "note": {"type": "string", "description": "Technical assessment and handoff note (written to task progress)"},
                "priority": {"type": "string", "enum": ["P0", "P1", "P2", "P3"],
                             "description": "Optional priority override"},
            },
            "required": ["assignee"],
        },
        tool_reassign_task,
    ),
    "finish": (
        "Call when the task is complete or blocked to give the final conclusion. Must include action/summary etc.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string",
                           "enum": ["completed", "blocked", "cannot_do", "split", "wait_retest"],
                           "description": "completed=done and verified; blocked=blocked;"
                                          "cannot_do=beyond capability or needs human decision;"
                                          "split=task too large, already split via create_tasks;"
                                          "wait_retest=QA found bugs and dispatched fixes, waiting for regression"},
                "summary": {"type": "string"},
                "files_changed": {"type": "array", "items": {"type": "string"}},
                "commit_message": {"type": "string"},
                "notes": {"type": "string"},
                "issues": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "file": {"type": "string",
                                     "description": "File path relative to project root"},
                            "line": {"type": "integer",
                                     "description": "Line number (optional)"},
                            "severity": {"type": "string",
                                         "enum": ["blocker", "major", "minor"],
                                         "description": "blocker=blocks acceptance; major=functional defect; minor=minor issue"},
                            "message": {"type": "string",
                                        "description": "Issue description and suggestion"},
                            "criterion": {"type": "string",
                                          "description": "Violated requirement/acceptance criterion text (required for blocker/major)"},
                            "evidence": {"type": "string",
                                         "description": "Verifiable evidence: code path, repro command output, test failure (required for blocker/major)"},
                            "repro_command": {
                                "type": "array", "items": {"type": "string"},
                                "description": "Optional argv array reproducing the issue (test/build/static checks only; system reruns it)"},
                            "rebuttal": {"type": "string",
                                         "description": "If this issue is a prior-round dispute item: explain why the dispute is invalid"},
                        },
                        "required": ["file", "severity", "message"],
                    },
                    "description": "Structured issue list (review scenario; each has file/severity/message)",
                },
                "review_disputes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "issue_id": {"type": "string",
                                         "description": "[id:xxxxxxxx] after the review issue in the task body"},
                            "reason": {"type": "string",
                                       "description": "Why the review issue is invalid or should not be changed"},
                            "evidence": {"type": "string",
                                         "description": "Counter-evidence: test results, requirement text, call sites, existing behavior"},
                            "test_command": {
                                "type": "array", "items": {"type": "string"},
                                "description": "Optional argv array proving existing behavior is correct"},
                        },
                        "required": ["issue_id", "reason"],
                    },
                    "description": "Executor disputes against prior review issues (rework rounds, max 20)",
                },
            },
            "required": ["action", "summary"],
        },
        tool_finish,
    ),
}

__all__ = [
    "FinishSignal",
    "TASK_TOOLS",
    "tool_create_tasks",
    "tool_delegate_explore",
    "tool_finish",
    "tool_post_task_comment",
    "tool_read_task_state",
    "tool_reassign_task",
    "tool_report_bug",
]
