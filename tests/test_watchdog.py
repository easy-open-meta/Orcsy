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

from orcsy.runtime.scheduler import Scheduler
from orcsy.tasks.control import TaskControls, get_task_controls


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
    from orcsy.tasks.service import set_task_status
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


def check_create_tasks_keeps_running_status() -> None:
    """PM create_tasks 拆分后任务仍须保持 in_progress，避免看门狗把拆分误杀成 cancelled。"""
    from orcsy.tasks.model import parse_task_file
    from orcsy.tools import ToolContext, dispatch_tool
    with tempfile.TemporaryDirectory(prefix="orcsy-watchdog-") as td:
        root = Path(td)
        sched, tasks_dir, controls = _scheduler(root)
        path = tasks_dir / "T-6.md"
        path.write_text(_task_text("in_progress"), encoding="utf-8")
        ev = controls.begin("proj", "T-6")
        try:
            task = parse_task_file(path)
            out = dispatch_tool(
                ToolContext(root=root, current_task=task), "create_tasks",
                {"tasks": [{"title": "子任务 A"}, {"title": "子任务 B"}]})
            assert "已创建 2 个子任务" in out, out
            assert parse_task_file(path).status == "in_progress"
            sched._reap_orphan_runs(controls)
            assert not ev.is_set(), "create_tasks 后不应触发看门狗停止"
        finally:
            controls.end("proj", "T-6")
        print("ok: create_tasks 拆分后保持 in_progress → 不被看门狗误杀")


def check_partial_write_does_not_stop() -> None:
    """任务文件被高频非原子重写时可能瞬时半写/解析失败，看门狗不得因此误杀。"""
    with tempfile.TemporaryDirectory(prefix="orcsy-watchdog-") as td:
        sched, tasks_dir, controls = _scheduler(Path(td))
        path = tasks_dir / "T-7.md"
        path.write_text("", encoding="utf-8")  # 模拟 truncate 后尚未写完
        ev = controls.begin("proj", "T-7")
        try:
            sched._reap_orphan_runs(controls)
            assert not ev.is_set(), "瞬时空文件不得触发看门狗停止"
            path.write_text("---" + chr(10) + "title: 半写" + chr(10), encoding="utf-8")
            sched._reap_orphan_runs(controls)
            assert not ev.is_set(), "半写 frontmatter 不得触发看门狗停止"
        finally:
            controls.end("proj", "T-7")
        print("ok: 任务文件瞬时半写/解析失败 → 看门狗跳过不误杀")


def check_running_task_mutations_rejected() -> None:
    """执行中的任务禁止通过看板服务编辑/删除/清空，必须先显式强制停止。"""
    from types import SimpleNamespace

    import orcsy.tasks.service as task_service
    with tempfile.TemporaryDirectory(prefix="orcsy-watchdog-") as td:
        tasks_dir = Path(td) / "tasks"
        tasks_dir.mkdir(parents=True)
        path = tasks_dir / "T-8.md"
        path.write_text(_task_text("in_progress"), encoding="utf-8")
        agent = SimpleNamespace(
            project=SimpleNamespace(name="proj"), tasks_dir=tasks_dir,
            claims=None, team_enabled=False, members=[])
        agents = {"proj": agent}
        controls = get_task_controls()
        ev = controls.begin("proj", "T-8")
        try:
            for label, fn in (
                ("edit", lambda: task_service.create_or_update_task(agents, {
                    "project": "proj", "id": "T-8", "title": "改标题",
                    "priority": "P2", "status": "open", "description": "x"})),
                ("delete", lambda: task_service.delete_task(
                    agents, {"project": "proj", "id": "T-8"})),
                ("clear", lambda: task_service.clear_tasks(
                    agents, {"project": "proj"})),
            ):
                try:
                    fn()
                    raise AssertionError(f"运行中任务 {label} 应被拒绝")
                except ValueError as e:
                    assert "正在执行" in str(e), e
            res = task_service.delete_tasks_batch(
                agents, {"project": "proj", "ids": ["T-8"]})
            assert res["deleted"] == 0 and res["failed"], res
            assert "正在执行" in str(res["failed"][0]), res
            assert path.is_file(), "运行中任务文件不应被删除"
            assert not ev.is_set(), "守卫拒绝不应置停止信号"
        finally:
            controls.end("proj", "T-8")
        print("ok: 执行中任务禁止编辑/删除/清空（先强制停止）")


def check_pending_review_not_reaped() -> None:
    """补审期间任务保持 in_progress，不得被看门狗判定状态漂移而误杀。

    回归背景（2026-12-30 生产）：补审路径（`_rescan_pending_reviews`）
    从不把任务标成 in_progress，任务文件恒为 open；审查期间执行线程是活的
    （`review_task` 内部注册停止信号），看门狗每 10 秒巡检判定「状态漂移」
    并强制停止 → 审查以 TaskStopped 收场（verdict=error）→ 下轮补审再被
    同样杀掉，形成自旋：任务 P0-1-Architecture 被误杀 500+ 次，审查轮次
    无限自增，下游 7 个任务全部卡在 waiting。
    """
    from orcsy.agent import ProjectAgent
    from orcsy.config import LLMConfig, ProjectConfig
    from orcsy.tasks.model import parse_task_file

    with tempfile.TemporaryDirectory(prefix="orcsy-watchdog-") as td:
        root = Path(td)
        proj_dir = root / "proj"
        (proj_dir / "tasks").mkdir(parents=True)
        (proj_dir / "AGENT.md").write_text("指引。\n", encoding="utf-8")
        task_path = proj_dir / "tasks" / "T-pending.md"
        task_path.write_text(
            "---\ntitle: 待补审任务\npriority: P1\nstatus: open\n"
            "review_pending: true\n---\n\n正文。\n", encoding="utf-8")

        proj = ProjectConfig(name="proj", path=proj_dir, tasks_dir="tasks",
                             guide_file="AGENT.md")
        llm = LLMConfig(api_key="k", base_url="http://localhost:9", model="m")
        agent = ProjectAgent(proj, llm, state_dir=root / "state")

        # 补审开工前必须标 in_progress：否则看门狗会把补审当状态漂移误杀。
        task = parse_task_file(task_path)
        agent._mark_pending_review_in_progress(task)
        after = parse_task_file(task_path)
        assert after.status == "in_progress", after.status

        # 看门狗巡检：补审中的任务不得被停止。
        sched = Scheduler.__new__(Scheduler)
        sched.agents = [SimpleNamespace(
            project=SimpleNamespace(name="proj"),
            tasks_dir=proj_dir / "tasks")]
        controls = get_task_controls()
        ev = controls.begin("proj", "T-pending")
        try:
            sched._reap_orphan_runs(controls)
            assert not ev.is_set(), "补审中的任务不应被看门狗误停"
        finally:
            controls.end("proj", "T-pending")
        print("ok: 补审期间任务为 in_progress → 看门狗不误杀")


def check_stop_source_recorded() -> None:
    """停止信号须记住来源：看板点击 vs 看门狗兜底，日志/回报不得混为一谈。"""
    from orcsy.tasks.control import TaskControls
    controls = TaskControls()
    controls.begin("proj", "T-1")
    assert controls.stop_source("proj", "T-1") == ""
    controls.stop("proj", "T-1", source="看板")
    assert controls.stop_source("proj", "T-1") == "看板", \
        controls.stop_source("proj", "T-1")
    controls.end("proj", "T-1")
    assert controls.stop_source("proj", "T-1") == "", "注销后应清掉来源记录"
    print("ok: 停止来源如实记录（看板 / 看门狗）")


def check_pending_review_error_falls_back_to_open() -> None:
    """补审抛异常时任务必须回退 open+pending，不能永远卡在 in_progress。

    任务卡在 in_progress 意味着：普通扫描不认（只扫 open）、依赖链全卡在
    waiting、再无人补审——等于任务被静默吞掉。
    """
    from orcsy.agent import ProjectAgent
    from orcsy.config import LLMConfig, ProjectConfig
    from orcsy.tasks.model import parse_task_file

    with tempfile.TemporaryDirectory(prefix="orcsy-watchdog-") as td:
        root = Path(td)
        proj_dir = root / "proj"
        (proj_dir / "tasks").mkdir(parents=True)
        (proj_dir / "AGENT.md").write_text("指引。\n", encoding="utf-8")
        task_path = proj_dir / "tasks" / "T-pending.md"
        task_path.write_text(
            "---\ntitle: 待补审任务\npriority: P1\nstatus: open\n"
            "review_pending: true\n---\n\n正文。\n", encoding="utf-8")

        proj = ProjectConfig(name="proj", path=proj_dir, tasks_dir="tasks",
                             guide_file="AGENT.md")
        llm = LLMConfig(api_key="k", base_url="http://localhost:9", model="m")
        agent = ProjectAgent(proj, llm, state_dir=root / "state")

        def boom(task):
            raise RuntimeError("模拟补审崩溃")

        agent._review_pending_task = boom
        agent._rescan_pending_reviews()
        after = parse_task_file(task_path)
        assert after.status == "open", f"异常后应回退 open，实为 {after.status}"
        assert after.review_pending is True, "异常后应保持 pending 等下轮补审"
        print("ok: 补审异常回退 open+pending（不卡在 in_progress）")


def main() -> int:
    _stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(_stdout_reconfigure):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    check_reap_by_status()
    check_keep_in_progress()
    check_reap_missing_or_archived()
    check_running_status_guard()
    check_create_tasks_keeps_running_status()
    check_partial_write_does_not_stop()
    check_running_task_mutations_rejected()
    check_pending_review_not_reaped()
    check_stop_source_recorded()
    check_pending_review_error_falls_back_to_open()
    print("\n任务看门狗自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
