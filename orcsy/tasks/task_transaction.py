"""任务事务的人工回滚服务（SEC-01）。

从 RunLog 的 `transaction.json` 找到任务最近一次事务，重建 `TaskTransaction`
并把 worktree 还原到该次基线；同时清理事务登记的进程/端口。只处理仍保留
worktree 的任务（审查失败/回滚失败/受阻等）；worktree 已删除时明确报错。
"""

from __future__ import annotations

import json
from pathlib import Path

from orcsy.runlog import get_run_store
from orcsy.runtime.logging_setup import get_logger
from orcsy.tasks.approval import find_task
from orcsy.tasks.control import get_task_controls
from orcsy.tasks.model import append_progress
from orcsy.tasks.transaction import TaskTransaction

log = get_logger("task_transaction")

ROLLBACKABLE_STATUS = ("running", "committed", "rollback_failed")


def _load_record(project: str, run_id: str) -> dict | None:
    try:
        data, _mime = get_run_store().read_artifact(
            project, run_id, "transaction.json")
        record = json.loads(data.decode("utf-8"))
    except (FileNotFoundError, ValueError, OSError):
        return None
    return record if isinstance(record, dict) else None


def latest_transaction(agents: dict, project: str, task_id: str,
                       run_id: str = "") -> tuple[dict, str]:
    """返回 (transaction.json, run_id)；没有可回滚记录时抛 ValueError。"""
    if project not in agents:
        raise ValueError(f"未知项目：{project}")
    store = get_run_store()
    if not store.enabled:
        raise ValueError("运行台账未启用（runlog.enabled=false），无法定位事务记录")
    runs = store.list_runs(project, task_id, limit=50)
    if run_id:
        runs = [r for r in runs if str(r.get("run_id") or "") == run_id]
        if not runs:
            raise ValueError(f"运行记录不存在：{run_id}")
    for run in runs:
        record = _load_record(project, str(run.get("run_id") or ""))
        if record and str(record.get("base_commit") or "").strip():
            return record, str(run.get("run_id") or "")
    raise ValueError("该任务没有可回滚的事务记录（事务沙盒未启用或该 run 未建立事务）")


def _worktree_for(agent, task, record: dict | None = None) -> Path:
    """定位事务 worktree：优先用事务记录里的 work_root（配置变更后仍可回滚）。"""
    project_root = Path(agent.project.path).resolve()
    stored = str((record or {}).get("work_root") or "").strip()
    if stored:
        path = Path(stored).expanduser().resolve()
        try:
            path.relative_to(project_root)
        except ValueError as e:
            raise ValueError("事务 worktree 越出项目目录，拒绝回滚") from e
    else:
        try:
            path = Path(agent.executor.worktree_mgr.task_worktree(task)).resolve()
        except Exception as e:  # noqa: BLE001 — 构建/旧任务缺少执行器
            raise ValueError(f"无法定位任务 worktree：{e}") from e
        try:
            path.relative_to(project_root)
        except ValueError as e:
            raise ValueError("事务 worktree 越出项目目录，拒绝回滚") from e
    if not path.is_dir() or not (path / ".git").exists():
        raise ValueError(f"任务 worktree 已不存在：{path}")
    return path


def transaction_info(agents: dict, project: str, task_id: str,
                     run_id: str = "") -> dict:
    """事务摘要（看板按钮态用）；没有事务时返回 exists=false，不抛错。"""
    try:
        record, run_id = latest_transaction(agents, project, task_id, run_id)
    except ValueError as e:
        return {"ok": True, "exists": False, "reason": str(e)}
    found = find_task(agents, project, task_id)
    worktree_exists = False
    if found is not None:
        try:
            _worktree_for(agents[project], found[1], record)
            worktree_exists = True
        except ValueError:
            worktree_exists = False
    running = get_task_controls().event(project, task_id) is not None
    status = str(record.get("status") or "")
    rollbackable = (status in ROLLBACKABLE_STATUS and worktree_exists and not running)
    reason = ""
    if running:
        reason = "任务正在执行，请先停止/等待结束"
    elif status == "rolled_back":
        reason = "该事务已回滚"
    elif not worktree_exists:
        reason = "任务 worktree 已不存在（成功/取消后已清理）"
    return {
        "ok": True,
        "exists": True,
        "run_id": run_id,
        "transaction": record,
        "status": status,
        "rollbackable": rollbackable,
        "worktree_exists": worktree_exists,
        "running": running,
        "reason": reason,
    }


def rollback_task(agents: dict, project: str, task_id: str, *,
                  run_id: str = "", actor: str = "") -> dict:
    """人工回滚任务最近一次（或指定 run 的）事务。"""
    if project not in agents:
        raise ValueError(f"未知项目：{project}")
    found = find_task(agents, project, task_id)
    if found is None:
        raise ValueError(f"任务不存在：{task_id}")
    task_path, task = found
    if get_task_controls().event(project, task_id) is not None:
        raise ValueError("任务正在执行，无法回滚；请先强制停止或等待本轮结束")
    record, run_id = latest_transaction(agents, project, task_id, run_id)
    status = str(record.get("status") or "")
    if status == "rolled_back":
        raise ValueError("该事务已经回滚过，无需重复操作")
    agent = agents[project]
    work_root = _worktree_for(agent, task, record)
    tx = TaskTransaction.from_record(
        record, work_root=work_root, project=project, task_id=task_id,
        branch=str(record.get("branch") or ""))
    if tx is None:
        raise ValueError("事务记录缺少 base_commit，无法回滚")
    result = tx.rollback("manual")
    store = get_run_store()
    try:
        store.append_event(
            project, run_id, "transaction_manual_rollback", actor=actor or "user",
            transaction_id=result.transaction_id, status=result.status,
            base_commit=result.base_commit, head_after=result.head_after,
            restored_files=result.restored_files, removed_files=result.removed_files,
            processes_killed=result.processes_killed,
            ports_released=result.ports_released, error=result.error[:500])
    except Exception:  # noqa: BLE001 — 台账旁路
        log.warning("人工回滚事件写入失败（忽略）", exc_info=True)
    try:
        store.write_artifact(project, run_id, "transaction.json",
                             json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    except Exception:  # noqa: BLE001 — 台账旁路
        log.warning("事务工件更新失败（忽略）", exc_info=True)
    if result.status != "rolled_back":
        raise ValueError(f"回滚失败：{result.error or '未知错误'}；worktree 已保留现场")
    try:
        append_progress(
            task_path,
            f"↩ 人工回滚事务 {result.transaction_id}：恢复 {result.restored_files} 个文件、"
            f"删除 {result.removed_files} 个未跟踪文件、终止 {result.processes_killed} 个进程、"
            f"释放 {result.ports_released} 个端口")
    except Exception:  # noqa: BLE001 — 任务文件写回旁路
        log.warning("人工回滚进度写回失败（忽略）", exc_info=True)
    log.warning("任务 %s/%s 事务已人工回滚（%s）", project, task_id, result.transaction_id)
    return {
        "ok": True,
        "run_id": run_id,
        "transaction": result.to_dict(),
        "message": (f"已回滚到 {result.base_commit[:8]}：恢复 {result.restored_files} 个文件、"
                    f"删除 {result.removed_files} 个未跟踪文件、"
                    f"终止 {result.processes_killed} 个进程、"
                    f"释放 {result.ports_released} 个端口"),
    }


__all__ = ["latest_transaction", "rollback_task", "transaction_info"]
