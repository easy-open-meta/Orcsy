"""动态重规划（ORC-01）自检：计划快照、三类触发、下游阻断、次数上限。

运行：uv run python tests/test_replanning.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="surrogateescape")

from orcsy.config import ProjectConfig, ReplanConfig, resolve_replan, validate_replan
from orcsy.replanning import (apply_replan, consider_replan, list_plans,
                              load_plan, record_split)
from orcsy.task_model import parse_task_file


def _task(tasks_dir: Path, task_id: str, *, status: str = "open",
          deps: list[str] | None = None, parent: str = "P1-plan",
          assignee: str = "", estimate: int | None = None) -> object:
    fm = ["---", f"title: {task_id}", "priority: P2", f"status: {status}"]
    if deps:
        fm.append("depends_on: [" + ", ".join(deps) + "]")
    if parent:
        fm.append(f"parent_id: {parent}")
    if assignee:
        fm.append(f"assignee: {assignee}")
    if estimate:
        fm.append(f"estimate_minutes: {estimate}")
    fm.append("---")
    path = tasks_dir / f"{task_id}.md"
    path.write_text("\n".join(fm) + f"\n\n任务 {task_id} 正文\n", encoding="utf-8")
    return parse_task_file(path)


def _result(signature: str = "review_fail", *, notes: str = "", duration: float = 0.0):
    return SimpleNamespace(
        block_reason=signature if signature != "review_fail" else "",
        review=SimpleNamespace(verdict="fail") if signature == "review_fail" else None,
        llm_error="", notes=notes, summary="", duration_seconds=duration)


def _make_plan(tasks_dir: Path) -> dict:
    parent = _task(tasks_dir, "P1-plan", status="done")
    prepared = [
        {"title": "A", "assignee": "backend", "depends_on": [], "estimate_minutes": None},
        {"title": "B", "assignee": "frontend", "depends_on": ["P2-A"], "estimate_minutes": None},
        {"title": "C", "assignee": "backend", "depends_on": [], "estimate_minutes": None},
        {"title": "D", "assignee": "qa", "depends_on": ["P2-C"], "estimate_minutes": 1},
    ]
    ids = ["P2-A", "P2-B", "P2-C", "P2-D"]
    record_split(tasks_dir, parent, prepared, ids)
    return {"parent": parent, "ids": ids}


def check_triggers() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tasks_dir = Path(tmp)
        _make_plan(tasks_dir)
        a = _task(tasks_dir, "P2-A", parent="P1-plan")
        _task(tasks_dir, "P2-B", deps=["P2-A"], parent="P1-plan")
        c = _task(tasks_dir, "P2-C", parent="P1-plan", estimate=1)
        _task(tasks_dir, "P2-D", deps=["P2-C"], parent="P1-plan")

        # 单次失败（有下游）不触发
        assert consider_replan(tasks_dir, a, _result()) is None
        # 第二次同类型失败：触发 repeat_failure，下游 B/D 中 B 仍 open
        decision = consider_replan(tasks_dir, c, _result())
        assert decision and decision["trigger"] == "repeat_failure", decision
        assert "P2-D" in decision["downstream"]
        replan_id = apply_replan(tasks_dir, decision)
        assert (tasks_dir / f"{replan_id}.md").exists()
        body = (tasks_dir / f"{replan_id}.md").read_text(encoding="utf-8")
        assert "重规划" in body and "P2-D" in body
        assert parse_task_file(tasks_dir / "P2-D.md").status == "blocked"
        assert parse_task_file(tasks_dir / "P2-D.md").block_reason == "replan_pending"
        plan = load_plan(tasks_dir, "P1-plan")
        assert plan["replan_count"] == 1 and plan["history"][-1]["replan_task"] == replan_id
        listed = list_plans(tasks_dir)
        assert listed and listed[0]["parent_id"] == "P1-plan"
        assert listed[0]["replan_count"] == 1 and listed[0]["history"]
        assert any(t["id"] == "P2-A" for t in listed[0]["task_list"])
    print("① 连环同类型失败触发 / 下游阻断 / 重规划任务落盘 / 历史列表 ✅")


def check_marker_and_overtime() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tasks_dir = Path(tmp)
        a = _task(tasks_dir, "P2-A", parent="P1-plan")
        _task(tasks_dir, "P2-B", deps=["P2-A"], parent="P1-plan")
        prepared = [
            {"title": "A", "assignee": "backend", "depends_on": [], "estimate_minutes": 1},
            {"title": "B", "assignee": "frontend", "depends_on": ["P2-A"], "estimate_minutes": None},
        ]
        record_split(tasks_dir, _task(tasks_dir, "P1-plan", status="done"),
                     prepared, ["P2-A", "P2-B"])
        decision = consider_replan(tasks_dir, a, _result(notes="[PLAN_INVALID] 接口不兼容"))
        assert decision and decision["trigger"] == "assumption_invalid", decision

    with tempfile.TemporaryDirectory() as tmp:
        tasks_dir = Path(tmp)
        a = _task(tasks_dir, "P2-A", parent="P1-plan", estimate=1)
        _task(tasks_dir, "P2-B", deps=["P2-A"], parent="P1-plan")
        prepared = [
            {"title": "A", "assignee": "backend", "depends_on": [], "estimate_minutes": 1},
            {"title": "B", "assignee": "frontend", "depends_on": ["P2-A"], "estimate_minutes": None},
        ]
        record_split(tasks_dir, _task(tasks_dir, "P1-plan", status="done"),
                     prepared, ["P2-A", "P2-B"])
        decision = consider_replan(tasks_dir, a, _result(duration=200.0))
        assert decision and decision["trigger"] == "overtime", decision
    print("② 计划失效标记 / 耗时超预估倍数触发 ✅")


def check_no_downstream_and_cap() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tasks_dir = Path(tmp)
        a = _task(tasks_dir, "P2-A", parent="P1-plan")
        prepared = [{"title": "A", "assignee": "backend", "depends_on": [],
                     "estimate_minutes": 1}]
        record_split(tasks_dir, _task(tasks_dir, "P1-plan", status="done"),
                     prepared, ["P2-A"])
        # 单任务无下游：不触发
        assert consider_replan(tasks_dir, a, _result(notes="[PLAN_INVALID]")) is None

    with tempfile.TemporaryDirectory() as tmp:
        tasks_dir = Path(tmp)
        a = _task(tasks_dir, "P2-A", parent="P1-plan")
        _task(tasks_dir, "P2-B", deps=["P2-A"], parent="P1-plan")
        prepared = [
            {"title": "A", "assignee": "backend", "depends_on": [], "estimate_minutes": 1},
            {"title": "B", "assignee": "frontend", "depends_on": ["P2-A"], "estimate_minutes": None},
        ]
        record_split(tasks_dir, _task(tasks_dir, "P1-plan", status="done"),
                     prepared, ["P2-A", "P2-B"])
        plan = load_plan(tasks_dir, "P1-plan")
        plan["replan_count"] = 2
        (tasks_dir / ".plans" / "P1-plan.json").write_text(
            json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        assert consider_replan(tasks_dir, a, _result(notes="[PLAN_INVALID]"),
                               max_replans=2) is None
        plan2 = load_plan(tasks_dir, "P1-plan")
        assert plan2["history"][-1]["result"] == "skipped_max_replans"
    print("③ 无下游不触发 / 次数上限跳过 ✅")


def check_config() -> None:
    cfg = validate_replan({"enabled": True, "max_replans": 3, "time_multiplier": 1.5})
    assert cfg.enabled and cfg.max_replans == 3 and cfg.time_multiplier == 1.5
    assert validate_replan(None).enabled is False
    for bad in ({"max_replans": 0}, {"time_multiplier": 0.5}, {"enabled": "x"}):
        try:
            validate_replan(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"应报错：{bad}")
    proj = ProjectConfig(name="p", path=Path("."), replan={"max_replans": 3})
    assert resolve_replan(ReplanConfig(enabled=True), proj).max_replans == 3
    print("④ 配置校验 / 项目级覆盖 ✅")


def main() -> int:
    check_triggers()
    check_marker_and_overtime()
    check_no_downstream_and_cap()
    check_config()
    print("\n动态重规划（ORC-01）全部自检通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
