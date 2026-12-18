"""OBS-02 模型路由能力检查测试：能力标签、允许/降级/拒绝、路由账本与 RunLog 切换记录。"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.config import LLMConfig, ProjectConfig
from orcsy.executor import TaskExecutor
from orcsy.llm import AgentResponse
from orcsy.model_capabilities import (
    evaluate_route, model_capabilities, record_route_decision,
)
from orcsy.runlog import RunStore
from orcsy.task_model import Task


def _task(desc: str = "Do the requested change.") -> Task:
    return Task(id="T-1", path=Path("/tmp/T-1.md"), title="Fix bug", description=desc)


def check_capability_tags() -> None:
    known = model_capabilities(LLMConfig(
        model="gpt-4o", max_context_tokens=131072, max_tokens=8192))
    tags = known["tags"]
    assert tags["context_tokens"] == 128000  # 已知规格 cap
    assert tags["max_output_tokens"] == 8192  # 用户配置更小则取小
    assert tags["tool_calling"] == "native"
    assert tags["output_stability"] == "stable" and tags["known_model_spec"] is True

    unknown = model_capabilities(LLMConfig(
        model="my-private-model", max_context_tokens=32768, max_tokens=4096,
        tool_protocol="text"))
    ut = unknown["tags"]
    assert ut["context_tokens"] == 32768 and ut["max_output_tokens"] == 4096
    assert ut["tool_calling"] == "text_fallback"
    assert ut["output_stability"] == "unverified"
    assert ut["known_model_spec"] is False
    print("ok: 能力标签（上下文/输出/工具协议/输出稳定性）")


def check_route_decisions() -> None:
    task = _task("short task")
    allow = evaluate_route(task, LLMConfig(model="gpt-4o"))
    assert allow["action"] == "allow" and allow["allowed"] is True
    assert allow["reasons"] == []

    deg = evaluate_route(task, LLMConfig(model="my-private-model"))
    assert deg["action"] == "degrade" and deg["allowed"] is True
    assert "output_stability_unverified" in deg["reasons"]

    deg_text = evaluate_route(task, LLMConfig(
        model="my-private-model", tool_protocol="text"))
    assert deg_text["action"] == "degrade"
    assert "tool_calling_text_fallback" in deg_text["reasons"]

    rej_ctx = evaluate_route(task, LLMConfig(
        model="gpt-4o", max_context_tokens=4096))
    assert rej_ctx["action"] == "reject" and rej_ctx["allowed"] is False
    assert any("context_window_insufficient" in r for r in rej_ctx["hard_reasons"])

    rej_out = evaluate_route(task, LLMConfig(
        model="gpt-4o", max_context_tokens=131072, max_tokens=256))
    assert rej_out["action"] == "reject"
    assert any("max_output_tokens_insufficient" in r for r in rej_out["hard_reasons"])

    rej_unknown_ctx = evaluate_route(task, LLMConfig(
        model="my-private-model", max_context_tokens=0))
    assert rej_unknown_ctx["action"] == "reject"
    assert "context_window_unknown" in rej_unknown_ctx["hard_reasons"]

    # 路由账本留痕：可区分模型切换与降级原因
    with tempfile.TemporaryDirectory() as td:
        tasks = Path(td) / "tasks"
        rec = record_route_decision(
            tasks, "p", "T-1", deg, previous_model="gpt-4o",
            run_id="r1", role="backend", source="task")
        assert rec["action"] == "degrade" and rec["model_changed"] is True
        assert rec["previous_model"] == "gpt-4o"
        lines = (tasks / ".routes" / "decisions.jsonl").read_text(
            encoding="utf-8").splitlines()
        assert len(lines) == 1
        data = json.loads(lines[0])
        assert data["action"] == "degrade" and data["tags"]["output_stability"] == "unverified"
    print("ok: 路由决策 allow/degrade/reject 原因 + JSONL 账本")


def check_executor_route_reject() -> None:
    with tempfile.TemporaryDirectory() as td:
        proj_dir = Path(td) / "proj"
        tasks = proj_dir / "tasks"
        tasks.mkdir(parents=True, exist_ok=True)
        task_path = tasks / "T-REJ.md"
        task_path.write_text(
            "---\ntitle: too big\npriority: P2\nstatus: open\n---\n\nbody\n",
            encoding="utf-8")
        proj = ProjectConfig(name="p-reject", path=proj_dir)
        llm = LLMConfig(api_key="k", model="my-private-model",
                        base_url="http://127.0.0.1:9/v1",
                        max_context_tokens=4096, max_tokens=256)
        ex = TaskExecutor(proj, llm, produces_code=False)
        ex._agent_loop = lambda *a, **k: (_ for _ in ()).throw(  # type: ignore[method-assign]
            AssertionError("rejected route must not enter agent loop"))
        task = Task(id="T-REJ", path=task_path, title="too big", priority="P2",
                    description="body")
        res = ex.run_task(task, "# Guide\n- test")
        assert res.outcome == "blocked"
        assert res.block_reason == "capability_mismatch"
        assert "能力" in res.notes or "capability" in res.notes.lower()
        lines = (tasks / ".routes" / "decisions.jsonl").read_text(
            encoding="utf-8").splitlines()
        data = json.loads(lines[-1])
        assert data["action"] == "reject" and data["task_id"] == "T-REJ"
        assert any("context_window_insufficient" in r or "max_output_tokens_insufficient" in r
                   for r in data["reasons"])
        print("ok: 执行器路由前拒绝 → blocked(capability_mismatch) + 路由账本")


def check_executor_model_switch_runlog() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        proj_dir = root / "proj"
        tasks = proj_dir / "tasks"
        tasks.mkdir(parents=True, exist_ok=True)
        task_path = tasks / "T-SW.md"
        task_path.write_text(
            "---\ntitle: switch\npriority: P2\nstatus: open\n---\n\nbody\n",
            encoding="utf-8")
        store = RunStore(root / "runs")
        prev = store.new_run("p-sw", "T-SW", model="old-model", role="", agent_name="")
        assert prev is not None
        prev.finish("done", "completed")

        proj = ProjectConfig(name="p-sw", path=proj_dir)
        llm = LLMConfig(api_key="k", model="new-model",
                        base_url="http://127.0.0.1:9/v1",
                        max_context_tokens=65536, max_tokens=4096)

        def fake_loop(task, guide, skills, usage_out=None, on_progress=None, **kw):
            if on_progress:
                on_progress("第 1 轮 · edit_file · x.py")
            if usage_out is not None:
                usage_out.update({"turns": 1, "prompt_tokens": 10,
                                  "completion_tokens": 5})
            return AgentResponse(action="completed", summary="done",
                                 files_changed=[], commit_message="", notes="")

        with mock.patch("orcsy.runlog.get_run_store", return_value=store):
            ex = TaskExecutor(proj, llm, produces_code=False)
            ex._agent_loop = fake_loop  # type: ignore[method-assign]
            task = Task(id="T-SW", path=task_path, title="switch", priority="P2",
                        description="body")
            res = ex.run_task(task, "# Guide\n- test")
        assert res.outcome == "done", (res.outcome, res.notes)
        runs = store.list_runs("p-sw", task_id="T-SW", limit=5)
        assert len(runs) >= 2, runs
        latest = next(r for r in runs if r["model"] == "new-model")
        detail = store.load_run("p-sw", latest["run_id"])
        events = detail["events"]
        route_events = [e for e in events if e.get("type") == "model_route"]
        switch_events = [e for e in events if e.get("type") == "model_switch"]
        assert route_events, "model_route event missing"
        assert route_events[-1]["data"]["previous_model"] == "old-model"
        assert route_events[-1]["data"]["model_changed"] is True
        assert switch_events, "model_switch event missing"
        assert switch_events[-1]["data"]["from_model"] == "old-model"
        assert switch_events[-1]["data"]["to_model"] == "new-model"
        # 状态外化也落盘
        state_file = tasks / ".state" / "T-SW.json"
        assert state_file.is_file()
        st = json.loads(state_file.read_text(encoding="utf-8"))
        assert st["phase"] == "done" and st["revision"] >= 2
        print("ok: 模型切换写 RunLog（model_route/model_switch）+ 状态落盘")


def main() -> int:
    check_capability_tags()
    check_route_decisions()
    check_executor_route_reject()
    check_executor_model_switch_runlog()
    print("\nOBS-02 模型路由能力检查测试全部通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
