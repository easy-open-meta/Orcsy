"""任务 DAG 依赖状态、完成摘要与依赖概览。"""

from __future__ import annotations

import re
from pathlib import Path

# 优先级 P0 最高，数字越大越低；无法解析时视为 P9
from orcsy.tasks.model.core import Task, parse_task_file


def collect_task_statuses(tasks_dir: Path) -> tuple[dict[str, str], set[str]]:
    """收集项目任务目录的状态映射与已完成集合（含 tasks/done/）。

    返回 (all_statuses, done_ids)：
    - done_ids: tasks/done/*.md 的文件名 stem，以及 tasks/*.md 中 status=="done" 的 ID；
    - all_statuses: 所有已知任务的 {task_id: status}（done/ 内固定为 "done"）。
    """
    all_statuses: dict[str, str] = {}
    done_ids: set[str] = set()
    if not tasks_dir.is_dir():
        return all_statuses, done_ids

    done_dir = tasks_dir / "done"
    if done_dir.is_dir():
        for f in done_dir.glob("*.md"):
            done_ids.add(f.stem)
            all_statuses[f.stem] = "done"

    for f in tasks_dir.glob("*.md"):
        t = parse_task_file(f)
        if t.error:
            all_statuses[f.stem] = "error"
        else:
            all_statuses[f.stem] = t.status
            if t.status == "done":
                done_ids.add(f.stem)
    return all_statuses, done_ids


def evaluate_task_dependencies(
    task: Task,
    all_statuses: dict[str, str],
    done_ids: set[str],
) -> dict:
    """评估单个任务的依赖就绪状态。

    返回字典：
    - dep_state: "ready"（可领取）| "waiting"（等待前置进行中）| "upstream_blocked"（前置受阻/取消/解析失败）
    - blocking_deps: 尚未满足的前置任务列表 [{"id": str, "status": str}]
    - done_count: 已完成前置数量
    - total_deps: 总前置数量
    """
    deps = task.depends_on
    if not deps:
        return {
            "dep_state": "ready",
            "blocking_deps": [],
            "done_count": 0,
            "total_deps": 0,
        }

    done_count = 0
    blocking_deps: list[dict[str, str]] = []
    has_upstream_blocked = False
    for dep_id in deps:
        if dep_id in done_ids:
            done_count += 1
        else:
            st = all_statuses.get(dep_id, "missing")
            blocking_deps.append({"id": dep_id, "status": st})
            if st in ("blocked", "cancelled", "error"):
                has_upstream_blocked = True

    if done_count == len(deps):
        dep_state = "ready"
    elif has_upstream_blocked:
        dep_state = "upstream_blocked"
    else:
        dep_state = "waiting"

    return {
        "dep_state": dep_state,
        "blocking_deps": blocking_deps,
        "done_count": done_count,
        "total_deps": len(deps),
    }


def detect_dependency_cycle(
    tasks_dir: Path,
    extra_edges: dict[str, list[str]] | None = None,
) -> list[str] | None:
    """检查任务依赖图是否存在环。无环返回 None，有环返回环路径列表 [a, b, ..., a]。"""
    adj: dict[str, list[str]] = {}
    if tasks_dir.is_dir():
        for f in tasks_dir.glob("*.md"):
            t = parse_task_file(f)
            if not t.error:
                adj[t.id] = list(t.depends_on)
    if extra_edges:
        for k, v in extra_edges.items():
            adj[k] = list(v)

    state: dict[str, int] = {}  # 0=未访问, 1=访问中, 2=已完成
    stack: list[str] = []

    def dfs(node: str) -> list[str] | None:
        state[node] = 1
        stack.append(node)
        for nxt in adj.get(node, ()):
            st = state.get(nxt, 0)
            if st == 1:
                idx = stack.index(nxt)
                return stack[idx:] + [nxt]
            if st == 0:
                cyc = dfs(nxt)
                if cyc:
                    return cyc
        stack.pop()
        state[node] = 2
        return None

    for nid in list(adj):
        if state.get(nid, 0) == 0:
            cyc = dfs(nid)
            if cyc:
                return cyc
    return None


def _agent_result_summary(description: str, max_chars: int) -> str:
    """从任务正文提取「## Agent 处理结果」节；超过上限截断。"""
    body = description or ""
    heading = "## Agent 处理结果"
    idx = body.find(heading)
    if idx >= 0:
        rest = body[idx + len(heading):]
        nxt = re.search(r"\n## (?!Agent 处理结果)", rest)
        section = rest[:nxt.start()].strip() if nxt else rest.strip()
        # 系统结果节的起止标记（HTML 注释）不属于摘要内容
        section = re.sub(r"<!--\s*orcsy:[^>]*-->\s*", "", section).strip()
    else:
        section = body.strip()
    if len(section) > max_chars:
        section = section[:max_chars].rstrip() + "\n…（已截断）"
    return section


def read_done_summaries(
    tasks_dir: Path,
    dep_ids: list[str],
    max_chars_per_dep: int = 1500,
) -> list[dict[str, str]]:
    """读取前置已完成任务的「## Agent 处理结果」摘要（供下游任务契约对齐）。"""
    out: list[dict[str, str]] = []
    if not dep_ids or not tasks_dir.is_dir():
        return out

    for dep_id in dep_ids:
        cand = tasks_dir / "done" / f"{dep_id}.md"
        if not cand.is_file():
            cand = tasks_dir / f"{dep_id}.md"
        if not cand.is_file():
            continue
        t = parse_task_file(cand)
        if t.error:
            continue
        out.append({
            "id": dep_id,
            "title": t.title,
            "assignee": t.assignee,
            "summary": _agent_result_summary(t.description, max_chars_per_dep),
        })
    return out


def read_dependency_overview(
    tasks_dir: Path,
    dep_ids: list[str],
    max_summary_chars: int = 600,
) -> list[dict]:
    """读取前置任务概览（看板任务详情用）：状态 + 是否归档 + 成果摘要。

    与 `read_done_summaries` 不同：不存在的依赖也返回 missing 条目，前端可
    提示「任务已删除」；未完成的任务只给状态，不把整段需求正文当成果展示。
    """
    out: list[dict] = []
    if not dep_ids:
        return out
    for dep_id in dep_ids:
        done_path = tasks_dir / "done" / f"{dep_id}.md"
        active_path = tasks_dir / f"{dep_id}.md"
        archived = done_path.is_file()
        path = done_path if archived else active_path
        if not path.is_file():
            out.append({
                "id": dep_id, "title": "", "status": "missing",
                "assignee": "", "archived": False, "missing": True,
                "summary": "", "qa_round": 0, "parent_id": "",
            })
            continue
        t = parse_task_file(path)
        summary = ""
        if not t.error and t.status == "done":
            summary = _agent_result_summary(t.description, max_summary_chars)
        out.append({
            "id": dep_id,
            "title": t.title,
            "status": t.status,
            "assignee": t.assignee,
            "archived": archived,
            "missing": False,
            "summary": summary,
            "qa_round": t.qa_round,
            "parent_id": t.parent_id,
        })
    return out
