"""任务看门狗自检：执行线程还挂着、但任务状态已改走/文件已删时必须停止。

背景（2026-12-07 生产）：LLM 请求 timeout=-1 挂起后，用户把任务状态改回 open，
执行线程仍在等原请求，整轮扫描被永久占住。看门狗独立于调度线程巡检，
发现状态漂移即置停止信号（执行器按 cancelled 收尾，调度恢复）。

运行：uv run python tests/test_watchdog.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.scheduler import Scheduler
from orcsy.task_control import TaskControls, get_task_controls


def _task_text(status: str) -> str:
    return f"---\ntitle: 看门狗演示\npriority: P2\nstatus: {status}\n---\n\n正文。\n"


def _scheduler(tmp: Path) -> tuple[object, Path, TaskControls]:
    tasks_dir = tmp / "tasks"
    tasks_dir.mkdir(parents=True)
    sched = Scheduler.__new__(Scheduler)
    sched.agents = [SimpleNamespace(
        project=SimpleNamespace(name="proj"), tasks_dir=tasks_dir)]
    return sched, tasks_dir, TaskControls()


def check_reap_by_status() -> None:
    with tempfile.TemporaryDirectory(prefix="orcsy-watchdog-") as td:
        sched, tasks_dir, controls = _scheduler(Path(td))
        path = tasks_dir / "T-1.md"
        path.write_text(_task_text("open"), encoding="utf-8")
        ev = controls.begin("proj", "T-1")
        sched._reap_orphan_runs(controls)
        assert ev.is_set(), "状态 open 的执行中任务应被看门狗停止"
        print("ok: 状态已改为 open → 看门狗置停止信号")


def check_keep_in_progress() -> None:
    with tempfile.TemporaryDirectory(prefix="orcsy-watchdog-") as td:
        sched, tasks_dir, controls = _scheduler(Path(td))
        path = tasks_dir / "T-2.md"
        path.write_text(_task_text("in_progress"), encoding="utf-8")
        ev = controls.begin("proj", "T-2")
        sched._reap_orphan_runs(controls)
        assert not ev.is_set(), "正常执行中的任务不能被看门狗误停"
        print("ok: 状态 in_progress → 不误停")


def check_reap_missing_or_archived() -> None:
    with tempfile.TemporaryDirectory(prefix="orcsy-watchdog-") as td:
        sched, tasks_dir, controls = _scheduler(Path(td))
        ev = controls.begin("proj", "T-3")
        sched._reap_orphan_runs(controls)
        assert ev.is_set(), "任务文件已删 → 应停止执行"

        (tasks_dir / "done").mkdir()
        (tasks_dir / "done" / "T-4.md").write_text(_task_text("done"), encoding="utf-8")
        ev2 = controls.begin("proj", "T-4")
        sched._reap_orphan_runs(controls)
        assert ev2.is_set(), "任务已归档 → 应停止执行"
        print("ok: 文件删除/已归档 → 停止执行")


def check_running_status_guard() -> None:
    """执行中的任务不能被状态接口直接改走（避免失去「强制停止」入口）。"""
    from orcsy.task_service import set_task_status
    with tempfile.TemporaryDirectory(prefix="orcsy-watchdog-") as td:
        tasks_dir = Path(td) / "tasks"
        tasks_dir.mkdir(parents=True)
        (tasks_dir / "T-5.md").write_text(_task_text("in_progress"), encoding="utf-8")
        agent = SimpleNamespace(project=SimpleNamespace(name="proj"),
                                tasks_dir=tasks_dir, claims=None)
        controls = get_task_controls()
        ev = controls.begin("proj", "T-5")
        try:
            set_task_status({"proj": agent}, {"project": "proj", "id": "T-5",
                                              "status": "open"})
        except ValueError as e:
            assert "正在执行" in str(e), e
        else:
            raise AssertionError("执行中的任务不应允许直接改状态")
        assert not ev.is_set(), "状态接口不应顺带停止任务（用户应显式点强制停止）"
        controls.end("proj", "T-5")
        assert set_task_status({"proj": agent}, {"project": "proj", "id": "T-5",
                                                "status": "open"})["ok"] is True
        print("ok: 执行中禁止直接改状态；停止后可改")


def main() -> int:
    _stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(_stdout_reconfigure):
        _stdout_reconfigure(encoding="utf-8", errors="replace")
    check_reap_by_status()
    check_keep_in_progress()
    check_reap_missing_or_archived()
    check_running_status_guard()
    print("\n任务看门狗自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
