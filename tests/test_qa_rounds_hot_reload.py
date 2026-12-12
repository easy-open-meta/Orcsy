"""QA 回归轮数热重载自检。

覆盖 2026-12-08 用户反馈：看板修改「QA 最大回归轮数」后必须重启才生效。
1. 任务收尾判定时从调度器当前配置读取（旧 Agent 也能立即拿到新值）；
2. 调高上限后，历史因轮次超限受阻的任务自动重新入队（无需手动点重新入队）。

运行：uv run python tests/test_qa_rounds_hot_reload.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.agent import ProjectAgent
from orcsy.config import (
    LLMConfig,
    ProjectConfig,
    ProjectTeamConfig,
    validate_project_team,
)
from orcsy.task_model import parse_task_file
from orcsy.task_service import requeue_qa_blocked_tasks


def _write_task(proj: ProjectConfig, tid: str, *, status: str = "blocked",
                qa_round: int = 3, block_reason: str = "",
                block_notes: str = "", body: str = "回归验证") -> Path:
    tasks = proj.path / proj.tasks_dir
    tasks.mkdir(parents=True, exist_ok=True)
    lines = ["---", f"title: {tid}", "priority: P1", f"status: {status}",
             f"qa_round: {qa_round}"]
    if block_reason:
        lines.append(f"block_reason: {block_reason}")
    if block_notes:
        lines.append(f"block_notes: {block_notes}")
    lines += ["---", "", body]
    path = tasks / f"{tid}.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def test_requeue_on_cap_increase() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        proj = ProjectConfig(name="p", path=Path(tmp),
                             team=ProjectTeamConfig(enabled=True, max_qa_rounds=3))
        path = _write_task(proj, "P1-qa", qa_round=3,
                           block_reason="qa_rounds_exceeded",
                           block_notes="QA 联调回归已达上限（3/3 轮），转人工裁决")
        ids = requeue_qa_blocked_tasks(proj, 5)
        assert ids == ["P1-qa"], ids
        task = parse_task_file(path)
        assert task.status == "open", task.status
        assert task.requeue_seq > 0, task.requeue_seq
        assert task.block_reason == "" and task.block_notes == "", (
            task.block_reason, task.block_notes)
        assert "自动重新入队" in task.description, task.description[-200:]
    print("ok: 调高 QA 上限后 blocked 任务自动重新入队（block 字段清空 + 插队）")


def test_requeue_skips_when_not_applicable() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        proj = ProjectConfig(name="p", path=Path(tmp),
                             team=ProjectTeamConfig(enabled=True, max_qa_rounds=3))
        # 已达新上限 → 不重开
        _write_task(proj, "P1-at-cap", qa_round=5,
                    block_reason="qa_rounds_exceeded",
                    block_notes="QA 联调回归已达上限（5/5 轮）")
        # 非 QA 轮次受阻 → 不动
        _write_task(proj, "P1-other", qa_round=1,
                    block_reason="budget_exceeded", block_notes="预算超限")
        # 已完成的 → 不动
        _write_task(proj, "P1-done", status="done", qa_round=1,
                    block_reason="qa_rounds_exceeded")
        assert requeue_qa_blocked_tasks(proj, 5) == []
        assert parse_task_file(proj.path / proj.tasks_dir / "P1-at-cap.md").status != "open"
        assert parse_task_file(proj.path / proj.tasks_dir / "P1-other.md").status == "blocked"
        assert parse_task_file(proj.path / proj.tasks_dir / "P1-done.md").status == "done"
    print("ok: 未超限/非 QA 受阻/已完成任务不会被误重新入队")


def test_historical_qa_block_marker() -> None:
    """旧版本未写 block_reason：按结果节里的固定文案兼容识别。"""
    with tempfile.TemporaryDirectory() as tmp:
        proj = ProjectConfig(name="p", path=Path(tmp),
                             team=ProjectTeamConfig(enabled=True, max_qa_rounds=3))
        path = _write_task(
            proj, "P1-legacy", qa_round=2, body=(
                "## Agent 处理结果\n\n- 结果：blocked\n"
                "- 原因：QA 联调回归已达上限（2/3 轮），转人工裁决"))
        ids = requeue_qa_blocked_tasks(proj, 4)
        assert ids == ["P1-legacy"], ids
        assert parse_task_file(path).status == "open"
    print("ok: 历史 QA 超限受阻任务（无 block_reason）也能自动重新入队")


def test_unlimited_cap_requeues_any_round() -> None:
    """-1 = 不设上限：任意 qa_round 的超限受阻任务都应重新入队。"""
    with tempfile.TemporaryDirectory() as tmp:
        proj = ProjectConfig(name="p", path=Path(tmp),
                             team=ProjectTeamConfig(enabled=True, max_qa_rounds=3))
        path = _write_task(proj, "P1-qa-deep", qa_round=50,
                           block_reason="qa_rounds_exceeded",
                           block_notes="QA 联调回归已达上限（50/50 轮）")
        ids = requeue_qa_blocked_tasks(proj, -1)
        assert ids == ["P1-qa-deep"], ids
        task = parse_task_file(path)
        assert task.status == "open"
        assert "不设上限" in task.description
    print("ok: 设为 -1（不设上限）后任意轮次超限任务自动重新入队")


def test_validation_accepts_unlimited() -> None:
    base = {"enabled": True, "members": [{"id": "qa", "role": "qa"}]}
    cfg = LLMConfig(api_key="k", base_url="http://localhost:9", model="m")
    team = validate_project_team({**base, "max_qa_rounds": -1}, {}, cfg)
    assert team.max_qa_rounds == -1
    for bad in (0, 101):
        try:
            validate_project_team({**base, "max_qa_rounds": bad}, {}, cfg)
            raise AssertionError(f"应拒绝 max_qa_rounds={bad}")
        except ValueError as e:
            assert "不设上限" in str(e), e
    print("ok: max_qa_rounds 接受 -1 不设上限，拒绝 0/101")


def test_live_max_qa_rounds() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        proj = ProjectConfig(name="p", path=Path(tmp),
                             team=ProjectTeamConfig(enabled=True, max_qa_rounds=4))
        agent = ProjectAgent(proj, LLMConfig(api_key="k", base_url="http://localhost:9",
                                             model="m"),
                             state_dir=Path(tmp) / "state")
        assert agent._max_qa_rounds() == 4

        # 调度器把新配置塞进 provider：旧 Agent 立即读到新值（不等重建）
        new_proj = ProjectConfig(name="p", path=Path(tmp),
                                 team=ProjectTeamConfig(enabled=True, max_qa_rounds=6))
        agent._config_provider = lambda: SimpleNamespace(projects=[new_proj])
        assert agent._max_qa_rounds() == 6

        # 小组关闭：回退默认 3
        new_proj.team.enabled = False
        assert agent._max_qa_rounds() == 3

        # -1 = 不设上限：原样透传，由执行器判定永不超限
        new_proj.team.enabled = True
        new_proj.team.max_qa_rounds = -1
        assert agent._max_qa_rounds() == -1
    print("ok: QA 上限判定时读取当前配置（无需重建 Agent，支持 -1 不设上限）")


def main() -> int:
    _stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(_stdout_reconfigure):
        _stdout_reconfigure(encoding="utf-8", errors="replace")
    test_requeue_on_cap_increase()
    test_requeue_skips_when_not_applicable()
    test_historical_qa_block_marker()
    test_unlimited_cap_requeues_any_round()
    test_validation_accepts_unlimited()
    test_live_max_qa_rounds()
    print("\nQA 回归轮数热重载自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
