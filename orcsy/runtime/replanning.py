"""动态重规划（ORC-01）：计划快照、失败信号与重规划触发。

v1 范围：
- PM 拆单时把计划快照写入 ``tasks/.plans/<parent_id>.json``；
- 任务最终受阻时记录失败签名，按三类条件触发重规划：
  1) 连续两次同类型失败（假设可能失效）；
  2) 任务正文/备注带 ``[PLAN_INVALID]`` / ``【计划失效】`` 标记；
  3) 实际耗时超过预估 ``estimate_minutes`` 的倍数（默认 2 倍）；
- 触发后创建一条 PM 重规划任务，并把依赖失败任务的下游 open 任务置为
  ``blocked + block_reason=replan_pending``，阻止错误沿 DAG 传播；
- 每个计划最多重规划 N 次（默认 2），防止循环；历史写入计划快照。

单任务失败但无下游依赖时**不**触发全局重规划（避免误伤）。
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from orcsy.tasks.model import append_progress, parse_task_file, set_task_file_block_reason, set_task_file_status

PLAN_DIR = ".plans"
PLAN_INVALID_MARKERS = ("[PLAN_INVALID]", "【计划失效】", "计划假设失效", "外部依赖失效")


def plan_path(tasks_dir: Path, parent_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", parent_id or "root")[:80]
    return tasks_dir / PLAN_DIR / f"{safe}.json"


def load_plan(tasks_dir: Path, parent_id: str) -> dict | None:
    path = plan_path(tasks_dir, parent_id)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_plan(tasks_dir: Path, parent_id: str, plan: dict) -> None:
    path = plan_path(tasks_dir, parent_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def record_split(tasks_dir: Path, parent_task, prepared: list[dict],
                 created_ids: list[str]) -> None:
    """PM 拆单后记录计划快照（幂等：同 parent 已存在时合并任务列表）。"""
    parent_id = str(getattr(parent_task, "id", "") or "")
    if not parent_id:
        return
    plan = load_plan(tasks_dir, parent_id) or {
        "parent_id": parent_id,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "tasks": [],
        "failures": [],
        "replan_count": 0,
        "history": [],
    }
    existing = {t.get("id") for t in plan.get("tasks") or []}
    for item, task_id in zip(prepared, created_ids, strict=False):
        if task_id in existing:
            continue
        plan["tasks"].append({
            "id": task_id,
            "title": item.get("title", ""),
            "assignee": item.get("assignee", ""),
            "depends_on": list(item.get("depends_on") or []),
            "estimate_minutes": item.get("estimate_minutes"),
        })
    save_plan(tasks_dir, parent_id, plan)


def failure_signature(result) -> str:
    """把任务结果收敛成可比较的失败类型（不含自由文本）。"""
    reason = str(getattr(result, "block_reason", "") or "").strip()
    if reason:
        return reason
    review = getattr(result, "review", None)
    verdict = str(getattr(review, "verdict", "") or "")
    if verdict == "fail":
        return "review_fail"
    if verdict == "error":
        return "review_error"
    if getattr(result, "llm_error", ""):
        return "llm_error"
    return "blocked"


def _task_states(tasks_dir: Path, plan: dict) -> dict[str, dict]:
    states: dict[str, dict] = {}
    for item in plan.get("tasks") or []:
        task_id = str(item.get("id") or "")
        path = tasks_dir / f"{task_id}.md"
        status = "missing"
        deps = list(item.get("depends_on") or [])
        if path.is_file():
            try:
                task = parse_task_file(path)
                status = task.status
                deps = list(task.depends_on) or deps
            except Exception:  # noqa: BLE001 — 快照容错
                status = "error"
        states[task_id] = {"status": status, "depends_on": deps}
    return states


def _downstream(plan: dict, states: dict[str, dict], failed_id: str) -> list[str]:
    affected = {failed_id}
    changed = True
    while changed:
        changed = False
        for task_id, info in states.items():
            if task_id in affected:
                continue
            if any(dep in affected for dep in info.get("depends_on") or []):
                affected.add(task_id)
                changed = True
    return [tid for tid in affected
            if tid != failed_id and states.get(tid, {}).get("status") in ("open", "in_progress")]


def _trigger_reason(plan: dict, task, result, time_multiplier: float) -> str:
    notes = f"{getattr(result, 'notes', '')}\n{getattr(result, 'summary', '')}"
    if any(marker in notes for marker in PLAN_INVALID_MARKERS):
        return "assumption_invalid"
    estimate = getattr(task, "estimate_minutes", None)
    duration = float(getattr(result, "duration_seconds", 0) or 0)
    if estimate and duration > estimate * 60 * max(1.0, time_multiplier):
        return "overtime"
    failures = plan.get("failures") or []
    if len(failures) >= 2:
        last_two = failures[-2:]
        if (last_two[0].get("signature") == last_two[1].get("signature")
                and last_two[0].get("task_id") != last_two[1].get("task_id")):
            return "repeat_failure"
    return ""


def consider_replan(tasks_dir: Path, task, result, *,
                    max_replans: int = 2,
                    time_multiplier: float = 2.0) -> dict | None:
    """记录失败并在满足条件时返回重规划决策；不修改任务（由 apply 执行）。"""
    parent_id = str(getattr(task, "parent_id", "") or "")
    if not parent_id:
        return None
    plan = load_plan(tasks_dir, parent_id)
    if not plan:
        return None
    signature = failure_signature(result)
    plan.setdefault("failures", []).append({
        "task_id": task.id,
        "signature": signature,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_seconds": float(getattr(result, "duration_seconds", 0) or 0),
        "block_reason": str(getattr(result, "block_reason", "") or ""),
        "notes": str(getattr(result, "notes", "") or "")[:300],
    })
    states = _task_states(tasks_dir, plan)
    downstream = _downstream(plan, states, task.id)
    reason = _trigger_reason(plan, task, result, time_multiplier)
    if not reason or not downstream:
        save_plan(tasks_dir, parent_id, plan)
        return None
    if int(plan.get("replan_count", 0)) >= max(1, int(max_replans)):
        plan.setdefault("history", []).append({
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "trigger": reason,
            "failed": task.id,
            "result": "skipped_max_replans",
        })
        save_plan(tasks_dir, parent_id, plan)
        return None
    save_plan(tasks_dir, parent_id, plan)
    return {"parent_id": parent_id, "trigger": reason,
            "signature": signature, "failed": task.id,
            "downstream": downstream, "plan": plan,
            "max_replans": max(1, int(max_replans))}


def _unique_task_id(tasks_dir: Path, base: str) -> str:
    stem, n = base, 2
    while (tasks_dir / f"{stem}.md").exists() or (tasks_dir / "done" / f"{stem}.md").exists():
        stem = f"{base}-{n}"
        n += 1
    return stem


def apply_replan(tasks_dir: Path, decision: dict) -> str:
    """创建 PM 重规划任务并阻断下游；返回新任务 ID。"""
    plan = decision["plan"]
    parent_id = decision["parent_id"]
    failed = decision["failed"]
    reason = decision["trigger"]
    downstream = list(decision.get("downstream") or [])
    replan_no = int(plan.get("replan_count", 0)) + 1
    base = f"P1-重规划-{re.sub(r'[^A-Za-z0-9._-]+', '-', parent_id)[:24]}-{replan_no}"
    task_id = _unique_task_id(tasks_dir, base)
    has_pm = any(str(t.get("assignee") or "") == "pm" for t in plan.get("tasks") or [])
    max_replans = max(1, int(decision.get("max_replans", 2)))
    fm = [
        "---",
        f"title: 【重规划】{parent_id} 第 {replan_no} 次",
        "priority: P1",
        "status: open",
    ]
    if has_pm:
        fm.append("assignee: pm")
    fm += [
        f"parent_id: {parent_id}",
        "labels: [replan]",
        "created_by: system",
        "---",
    ]
    reason_label = {
        "assumption_invalid": "计划假设失效（Agent 明确标注）",
        "repeat_failure": "连续两个子任务以同一类型失败",
        "overtime": "执行耗时超过预估倍数",
    }.get(reason, reason)
    lines = [
        f"# 动态重规划请求（第 {replan_no}/{max_replans} 次）",
        "",
        f"- 触发原因：{reason_label}",
        f"- 失败任务：{failed}",
        f"- 失败类型：{decision.get('signature', '')}",
        f"- 受影响的下游任务：{', '.join(downstream) if downstream else '（无）'}",
        "",
        "## 计划快照",
        "",
    ]
    for item in plan.get("tasks") or []:
        lines.append(f"- {item.get('id')}｜{item.get('assignee') or '-'}｜"
                     f"{item.get('title')}｜依赖: {', '.join(item.get('depends_on') or []) or '-'}")
    lines += [
        "",
        "## 要求",
        "",
        "1. 先分析失败原因是否推翻了剩余计划假设；不要原样重试失败任务。",
        "2. 用 create_tasks / reassign_task 重新分解剩余工作，并更新依赖关系。",
        "3. 已被暂停的下游任务（block_reason=replan_pending）不要直接重新入队；"
        "由新计划覆盖或显式取消。",
        f"4. 每个计划最多重规划 {max_replans} 次；超过后由人工裁决。",
    ]
    body = "\n".join(lines).rstrip() + "\n"
    (tasks_dir / f"{task_id}.md").write_text("\n".join(fm) + "\n\n" + body, encoding="utf-8")
    for tid in downstream:
        path = tasks_dir / f"{tid}.md"
        if not path.exists():
            continue
        set_task_file_status(path, "blocked")
        set_task_file_block_reason(path, "replan_pending")
        append_progress(path, f"⏸ 计划重规划中（{reason}），暂停本任务等待新计划")
    plan["replan_count"] = replan_no
    plan.setdefault("history", []).append({
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "trigger": reason,
        "failed": failed,
        "signature": decision.get("signature", ""),
        "downstream": downstream,
        "replan_task": task_id,
    })
    save_plan(tasks_dir, parent_id, plan)
    return task_id


def list_plans(tasks_dir: Path, *, limit: int = 100) -> list[dict]:
    """列出项目计划快照与重规划历史（ORC-01 看板展示用）。

    只读 sidecar；坏 JSON/目录缺失返回空列表，不抛异常。
    """
    folder = Path(tasks_dir) / PLAN_DIR
    if not folder.is_dir():
        return []
    out: list[dict] = []
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        history = [h for h in data.get("history") or [] if isinstance(h, dict)]
        out.append({
            "parent_id": str(data.get("parent_id") or path.stem),
            "created_at": str(data.get("created_at") or ""),
            "tasks": len(data.get("tasks") or []),
            "failures": len(data.get("failures") or []),
            "replan_count": int(data.get("replan_count") or 0),
            "history": history[-50:],
            "task_list": [
                {"id": str(t.get("id") or ""), "title": str(t.get("title") or ""),
                 "assignee": str(t.get("assignee") or ""),
                 "depends_on": list(t.get("depends_on") or []),
                 "estimate_minutes": t.get("estimate_minutes")}
                for t in data.get("tasks") or [] if isinstance(t, dict)
            ],
        })
    out.sort(key=lambda x: (x.get("created_at") or "", x.get("parent_id") or ""),
             reverse=True)
    return out[:max(1, min(int(limit or 100), 500))]


__all__ = ["PLAN_DIR", "PLAN_INVALID_MARKERS", "plan_path", "load_plan",
           "save_plan", "record_split", "failure_signature", "consider_replan",
           "apply_replan", "list_plans"]
