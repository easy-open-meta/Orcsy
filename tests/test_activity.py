"""OBS-04 实时 Agent 行动轨迹自检。

覆盖：
1. ActivityRegistry 生命周期、有界步骤、过滤、脱敏截断、并发与父子关联；
2. describe_activity 工具语义化映射（测试/构建/文件/搜索/子代理等）；
3. LLM 循环在模型等待与工具执行期间实时可见、结束后落 steps；
4. 审查 Agent 独立活动行与父任务关联；
5. 子代理独立活动行、RunLog 生命周期事件；
6. TaskExecutor 包装层正常/异常路径清理。

运行：uv run python tests/test_activity.py
"""

from __future__ import annotations

import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.activity import (
    MAX_STEPS,
    build_model_metrics,
    describe_activity,
    get_activity_registry,
    reset_activity_registry,
)
from orcsy.config import LLMConfig, ProjectConfig
from orcsy.executor import TaskExecutor, TaskResult
from orcsy.llm import AgentResponse, LLMClient
from orcsy.runtime.subagent import SubagentTask, _run_single_subagent
from orcsy.tools import FinishSignal, ToolContext


def check_registry_lifecycle() -> None:
    reg = reset_activity_registry()
    h = reg.begin_agent(project="proj-a", task_id="T-1", task_title="Task one",
                        run_id="run-1", role="backend", agent_name="后端开发",
                        model="test-model")
    snap = reg.snapshot()
    assert snap["summary"]["active_agents"] == 1
    assert snap["summary"]["active_tasks"] == 1
    assert snap["agents"][0]["role"] == "backend"
    assert snap["agents"][0]["status"] == "running"

    h.set_run_id("run-2")
    a = h.start(action="call_model", target="test-model · 第 1 轮",
                phase="waiting", turn=1)
    snap = reg.snapshot()
    assert snap["agents"][0]["current"]["action"] == "call_model"
    assert snap["agents"][0]["current"]["status"] == "running"

    b = h.start(action="run_test", tool="run_command", target="pytest -q",
                phase="testing", turn=1)
    snap = reg.snapshot()
    ag = snap["agents"][0]
    assert ag["current"]["action"] == "run_test"
    assert len(ag["steps"]) == 1 and ag["steps"][0]["action"] == "call_model"
    assert ag["steps"][0]["status"] == "ok"
    assert ag["turn"] == 1
    assert a and b

    h.finish(b, ok=True, summary="3 passed")
    snap = reg.snapshot()
    ag = snap["agents"][0]
    assert ag["current"] is None
    assert ag["last_result"]["ok"] is True
    assert ag["last_result"]["summary"] == "3 passed"
    assert ag["steps"][-1]["duration_ms"] is not None

    # stage waiting_approval sets top-level status; finishing stage resumes running
    h.stage(phase="approval", action="wait_approval", target="风险审批",
            status="waiting_approval")
    snap = reg.snapshot()
    assert snap["summary"]["waiting_approval"] == 1
    assert snap["agents"][0]["status"] == "waiting_approval"
    h.stage(phase="merging", action="merge_code", target="合入 main")
    snap = reg.snapshot()
    assert snap["summary"]["waiting_approval"] == 0
    assert snap["agents"][0]["status"] == "running"

    # bounded ring: 25 completed steps -> last MAX_STEPS retained
    for i in range(25):
        aid = h.start(action="read_file", tool="read_file",
                      target=f"src/f{i}.py", phase="exploring")
        h.finish(aid, ok=True, summary="ok")
    snap = reg.snapshot()
    assert len(snap["agents"][0]["steps"]) == MAX_STEPS
    assert snap["agents"][0]["steps"][-1]["target"] == "src/f24.py"

    # per-turn model metrics (throughput / cache hit) stored on step + last_model_metrics
    hm = reg.begin_agent(project="p-metrics", task_id="T-M", task_title="metrics",
                         run_id="r-m", role="backend", model="m")
    am = hm.start(action="call_model", target="m · 第 1 轮", phase="waiting", turn=1)
    hm.finish(am, ok=True, summary="输入 100 / 输出 20 tokens", turn=1,
              metrics=build_model_metrics(duration_ms=2000, prompt_tokens=100,
                                          completion_tokens=20,
                                          cached_tokens=60))
    mstep = reg.snapshot(project="p-metrics")["agents"][0]["steps"][-1]
    assert mstep["metrics"]["input_tps"] == 50.0
    assert mstep["metrics"]["output_tps"] == 10.0
    assert mstep["metrics"]["cache_hit_rate"] == 0.6
    assert reg.snapshot(project="p-metrics")["agents"][0]["last_model_metrics"]["prompt_tokens"] == 100
    hm.end(status="done", summary="done")

    # end removes from active, keeps recent for short window
    h.end(status="done", summary="done")
    assert reg.snapshot()["summary"]["active_agents"] == 0
    recent = reg.snapshot(project="proj-a", include_recent=True)
    assert recent["summary"]["recent_agents"] == 1
    assert recent["agents"][0]["status"] == "done"
    assert recent["agents"][0]["is_recent"] is True

    # idempotent/no-op after end
    assert h.start(action="read_file", target="x") == ""
    h.finish(None, ok=False, summary="ignored")
    h.end(status="error", summary="ignored")
    assert reg.snapshot(include_recent=True)["agents"][0]["status"] == "done"
    print("ok: 活动注册表生命周期 / waiting 状态 / 有界步骤 / recent 窗口")


def check_registry_filters_and_safety() -> None:
    reg = reset_activity_registry()
    h1 = reg.begin_agent(project="p1", task_id="T-1", task_title="One",
                         run_id="r1", role="backend")
    h2 = reg.begin_agent(project="p2", task_id="T-2", task_title="Two",
                         run_id="r2", role="qa")
    h1.start(action="run_command", tool="run_command",
             target="A" * 500 + "\nsecond line", phase="testing")
    h2.start(action="edit_file", tool="edit_file", target="x.py",
             phase="editing")
    snap = reg.snapshot(project="p1", max_steps=5)
    assert len(snap["agents"]) == 1
    assert snap["agents"][0]["project"] == "p1"
    cur = snap["agents"][0]["current"]
    assert cur["target"].endswith("…") and len(cur["target"]) <= 121
    assert "\n" not in cur["target"]
    assert reg.snapshot(max_steps=1)["agents"][0]["project"] == "p1"

    # parent/child association
    child = h1.spawn_child(display_name="探索A", focus="查找 foo", model="m")
    snap = reg.snapshot(project="p1")
    kinds = {a["agent_kind"]: a for a in snap["agents"]}
    assert kinds["subagent"]["parent_agent_id"] == h1.agent_id
    assert kinds["subagent"]["focus"] == "查找 foo"
    child.end(status="done", summary="found")
    assert len(reg.snapshot(project="p1")["agents"]) == 1
    assert reg.snapshot(include_recent=True, project="p1")["summary"]["recent_agents"] == 1
    h1.end(); h2.end()
    print("ok: 项目过滤 / max_steps / 目标截断无换行 / 父子关联")


def check_registry_concurrency() -> None:
    reg = reset_activity_registry()
    errors: list[str] = []

    def work(idx: int) -> None:
        try:
            for i in range(8):
                h = reg.begin_agent(project=f"p{idx % 2}", task_id=f"T{idx}-{i}",
                                    task_title=f"task {idx}-{i}", role="backend")
                for j in range(4):
                    aid = h.start(action="read_file", tool="read_file",
                                  target=f"f{j}.py", phase="exploring", turn=j)
                    if j % 2:
                        h.finish(aid, ok=True, summary="ok")
                        aid = h.start(action="run_test", tool="run_command",
                                      target="pytest -q", phase="testing")
                    h.finish(aid, ok=(j != 3), summary="ok" if j != 3 else "boom")
                h.end(status="done" if i % 2 == 0 else "error", summary="end")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=work, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    snap = reg.snapshot(include_recent=True)
    assert snap["summary"]["active_agents"] == 0
    assert len(snap["agents"]) <= 20
    assert snap["revision"] > 0
    print("ok: 多线程并发 begin/start/finish/end 无异常、无丢状态")


def check_descriptors() -> None:
    cases = [
        ("run_command", {"command": ["pytest", "tests/test_x.py", "-q"]}, "run_test"),
        ("run_command", {"command": "npm run build"}, "run_build"),
        ("run_command", {"command": "ruff check ."}, "run_lint"),
        ("run_command", {"command": "git status"}, "run_command"),
        ("edit_file", {"path": "orcsy/executor.py"}, "edit_file"),
        ("read_file", {"path": "README.md"}, "read_file"),
        ("grep", {"pattern": "ActivityRegistry", "path": "orcsy"}, "search_code"),
        ("find_files", {"pattern": "*.py", "path": "orcsy"}, "find_files"),
        ("delegate_explore", {"subagents": [{"name": "后端"}, {"name": "前端"}]}, "delegate_explore"),
        ("browser_navigate", {"url": "http://127.0.0.1:8080"}, "browser_action"),
        ("http_request", {"method": "GET", "url": "http://127.0.0.1:8080/api"}, "http_request"),
        ("finish", {"action": "completed", "summary": "done"}, "finish"),
        ("no_such_tool", {"x": 1}, "call_tool"),
    ]
    for tool, args, want in cases:
        action, name, target, phase = describe_activity(tool, args)
        assert action == want, (tool, action, want)
        assert name == tool
        assert phase and isinstance(target, str)
    action, _, target, _ = describe_activity("run_command", {"command": ["pytest", "tests/test_watchdog.py", "-q"]})
    assert action == "run_test" and "pytest" in target
    action, _, target, _ = describe_activity("delegate_explore", {"subagents": [{"name": "后端"}, {"name": "前端"}]})
    assert action == "delegate_explore" and "2 个" in target and "后端" in target
    action, _, target, _ = describe_activity("edit_file", {"path": "/tmp/x/.worktree-arranger/p/orcsy/executor.py"})
    assert target == "orcsy/executor.py" or target.endswith("orcsy/executor.py"), target
    print("ok: 工具动作语义化映射与目标归一化")


def check_model_metrics() -> None:
    m = build_model_metrics(duration_ms=2000, prompt_tokens=1000,
                            completion_tokens=200, cached_tokens=600,
                            cache_write_tokens=50)
    assert m["prompt_tokens"] == 1000 and m["completion_tokens"] == 200
    assert m["input_tps"] == 500.0 and m["output_tps"] == 100.0
    assert m["cache_hit_rate"] == 0.6 and m["cache_write_tokens"] == 50
    zero = build_model_metrics(duration_ms=0, prompt_tokens=0,
                               completion_tokens=0)
    assert zero["input_tps"] == 0.0 and zero["output_tps"] == 0.0
    assert zero["cache_hit_rate"] == 0.0
    print("ok: 模型每轮吞吐（输入/输出 tok/s）与缓存命中率计算")


def _assistant(calls: list[tuple[str, str, str]]) -> dict:
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": cid, "type": "function",
             "function": {"name": name, "arguments": args}}
            for cid, name, args in calls
        ],
    }


def check_llm_activity_lifecycle() -> None:
    reg = reset_activity_registry()
    handle = reg.begin_agent(project="p", task_id="T-LLM", task_title="llm task",
                             run_id="r-llm", role="backend", agent_name="后端开发",
                             model="test-model")
    with tempfile.TemporaryDirectory() as td:
        ctx = ToolContext(root=Path(td), activity=handle)
        client = LLMClient(LLMConfig(api_key="k", base_url="http://example.invalid/v1",
                                     model="test-model"))
        client.reset("system")
        client.activity = handle
        seen: list[tuple[str, str]] = []
        step_no = [0]

        def fake_step(use_tools: bool):
            snap = reg.snapshot(project="p")
            cur = snap["agents"][0]["current"]
            seen.append(("model", cur["action"] if cur else ""))
            step_no[0] += 1
            _t0 = time.monotonic()
            while time.monotonic() - _t0 < 0.01:  # 本机 sleep 偶发立即返回，确保计时 >0
                pass
            client.usage["turns"] += 1
            client.usage["prompt_tokens"] += 100 * step_no[0]
            client.usage["completion_tokens"] += 20 * step_no[0]
            client.usage["cached_tokens"] += 60 * step_no[0]
            if step_no[0] == 1:
                return (_assistant([("c1", "read_file", '{"path":"src/a.py"}')]),
                        [("c1", "read_file", '{"path":"src/a.py"}')], "")
            if step_no[0] == 2:
                return (_assistant([("c2", "run_command", '{"command":["pytest","-q"]}')]),
                        [("c2", "run_command", '{"command":["pytest","-q"]}')], "")
            return (_assistant([("c3", "finish",
                                 '{"action":"completed","summary":"all good"}')]),
                    [("c3", "finish",
                      '{"action":"completed","summary":"all good"}')], "")

        client._step_openai = fake_step  # type: ignore[method-assign]

        import orcsy.llm.client as llm_mod
        orig_dispatch = llm_mod.dispatch_tool

        def fake_dispatch(c, name, args):
            snap = reg.snapshot(project="p")
            cur = snap["agents"][0]["current"]
            seen.append((name, cur["action"] if cur else ""))
            if name == "read_file":
                assert cur["tool"] == "read_file" and cur["target"] == "src/a.py"
                assert cur["status"] == "running"
                return "file-content"
            assert cur["tool"] == "run_command" and cur["target"] == "pytest -q"
            assert cur["action"] == "run_test"
            return "3 passed"

        llm_mod.dispatch_tool = fake_dispatch
        try:
            try:
                client.run_task_loop("do task", ctx, max_turns=5)
                raise AssertionError("finish should raise FinishSignal")
            except FinishSignal:
                pass
        finally:
            llm_mod.dispatch_tool = orig_dispatch

        assert seen == [
            ("model", "call_model"),
            ("read_file", "read_file"),
            ("model", "call_model"),
            ("run_command", "run_test"),
            ("model", "call_model"),
        ], seen
        snap = reg.snapshot(project="p")
        ag = snap["agents"][0]
        assert ag["current"] is None
        assert ag["last_result"]["ok"] is True
        actions = [s["action"] for s in ag["steps"]]
        assert "read_file" in actions and "run_test" in actions and "finish" in actions, actions
        assert all(s["status"] == "ok" for s in ag["steps"] if s["action"] != "call_model")
        model_steps = [s for s in ag["steps"] if s["action"] == "call_model"]
        assert len(model_steps) == 3
        m1 = model_steps[0]["metrics"]
        assert m1["prompt_tokens"] == 100 and m1["completion_tokens"] == 20
        assert m1["cached_tokens"] == 60 and m1["cache_hit_rate"] == 0.6
        assert m1["input_tps"] > 0 and m1["output_tps"] > 0, m1
        assert model_steps[-1]["metrics"]["prompt_tokens"] == 300
        assert ag["last_model_metrics"]["prompt_tokens"] == 300
        assert ag["last_model_metrics"]["cache_hit_rate"] == 0.6
        handle.end(status="done", summary="done")
        recent = reg.snapshot(include_recent=True, project="p")
        assert recent["agents"][0]["status"] == "done"

    # TaskStopped finishes the running current activity as stopped
    reg = reset_activity_registry()
    h2 = reg.begin_agent(project="p", task_id="T-STOP", task_title="stop",
                         run_id="r2", role="backend", model="m")
    with tempfile.TemporaryDirectory() as td:
        client2 = LLMClient(LLMConfig(api_key="k", base_url="http://example.invalid/v1",
                                      model="m"))
        client2.reset("system")
        client2.activity = h2
        from orcsy.llm import TaskStopped

        def stop_step(use_tools: bool):
            raise TaskStopped()

        client2._step_openai = stop_step  # type: ignore[method-assign]
        ctx2 = ToolContext(root=Path(td), activity=h2)
        try:
            client2.run_task_loop("do task", ctx2, max_turns=2)
            raise AssertionError("expected TaskStopped")
        except TaskStopped:
            pass
        snap = reg.snapshot(project="p")
        ag = snap["agents"][0]
        assert ag["current"] is None
        assert ag["steps"] and ag["steps"][-1]["status"] == "stopped"
        h2.end(status="stopped")
    print("ok: LLM 循环模型等待/工具进行中/完成后步骤与停止清理")


class _FakeReviewClient:
    def __init__(self, cfg):
        self.usage = {"turns": 1, "prompt_tokens": 10, "completion_tokens": 5,
                      "cached_tokens": 0, "cache_write_tokens": 0}
        self.budget = None
        self.event_sink = None
        self.activity = None

    def reset(self, system_prompt):
        pass

    def run_task_loop(self, task_prompt, ctx, max_turns=10, on_progress=None):
        snap = get_activity_registry().snapshot(project="p")
        reviews = [a for a in snap["agents"] if a["agent_kind"] == "review"]
        assert len(reviews) == 1, snap
        assert reviews[0]["role"] == "review" and reviews[0]["status"] == "running"
        assert ctx.activity is not None and ctx.activity.agent_id == reviews[0]["agent_id"]
        return AgentResponse(action="completed", summary="review passed",
                             files_changed=[], commit_message="", notes="")


def check_review_activity() -> None:
    import orcsy.runtime.review as review_mod
    from orcsy.runtime.review import review_task
    from orcsy.tasks.model import Task
    reg = reset_activity_registry()
    parent = reg.begin_agent(project="p", task_id="T-R", task_title="review task",
                             run_id="r-rev", role="backend", agent_name="后端开发")
    orig = review_mod.LLMClient
    review_mod.LLMClient = _FakeReviewClient
    try:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.py").write_text("x = 1\n", encoding="utf-8")
            proj = ProjectConfig(name="p", path=root)
            task = Task(id="T-R", path=root / "T-R.md", title="review task",
                        description="body")
            res = review_task(
                proj, task, root, "", "", "diff --git a/a.py b/a.py",
                LLMConfig(api_key="k", base_url="http://x/v1", model="reviewer"),
                parent_activity_id=parent.agent_id)
            assert res.verdict == "pass", (res.verdict, res.error)
            snap = reg.snapshot(include_recent=True, project="p")
            reviews = [a for a in snap["agents"] if a["agent_kind"] == "review"]
            assert len(reviews) == 1
            assert reviews[0]["parent_agent_id"] == parent.agent_id
            assert reviews[0]["is_recent"] is True
            assert reviews[0]["status"] == "done"
            assert "review passed" in reviews[0]["last_result"]["summary"]
    finally:
        review_mod.LLMClient = orig
        parent.end()
    print("ok: 审查 Agent 独立活动行与父任务关联 / 清理")


class _FakeSubClient:
    def __init__(self, cfg):
        self.usage = {"turns": 1, "prompt_tokens": 5, "completion_tokens": 2,
                      "cached_tokens": 0, "cache_write_tokens": 0}
        self.budget = None
        self.event_sink = None
        self.activity = None
        self._stop_event = None

    def reset(self, system_prompt):
        pass

    def run_task_loop(self, task_prompt, ctx, max_turns=6, on_progress=None):
        snap = get_activity_registry().snapshot(project="p")
        subs = [a for a in snap["agents"] if a["agent_kind"] == "subagent"]
        assert len(subs) == 1, snap
        assert subs[0]["display_name"] == "调研"
        assert ctx.activity is not None and ctx.activity.agent_id == subs[0]["agent_id"]
        aid = self.activity.start(action="search_code", tool="grep",
                                  target='"foo"（orcsy）', phase="exploring")
        self.activity.finish(aid, ok=True, summary="found", turn=1)
        return AgentResponse(action="completed", summary="found foo",
                             files_changed=[], commit_message="", notes="notes")


def check_subagent_activity() -> None:
    import orcsy.runtime.subagent as sub_mod
    reg = reset_activity_registry()
    parent = reg.begin_agent(project="p", task_id="T-SUB", task_title="sub task",
                             run_id="r-sub", role="pm", agent_name="PM")
    events: list[tuple[str, dict]] = []

    class Rec:
        def event(self, kind, **data):
            events.append((kind, data))

    orig = sub_mod.LLMClient
    sub_mod.LLMClient = _FakeSubClient
    try:
        with tempfile.TemporaryDirectory() as td:
            ctx = ToolContext(root=Path(td), activity=parent,
                              run_recorder=Rec(),
                              llm_config=LLMConfig(api_key="k", model="m"))
            task = SubagentTask(name="调研", focus="查找 foo", paths=["a.py"])
            res = _run_single_subagent(ctx, task,
                                       LLMConfig(api_key="k", model="m"))
            assert res.success and res.summary == "found foo"
            snap = reg.snapshot(include_recent=True, project="p")
            subs = [a for a in snap["agents"] if a["agent_kind"] == "subagent"]
            assert len(subs) == 1
            assert subs[0]["parent_agent_id"] == parent.agent_id
            assert subs[0]["status"] == "done" and subs[0]["is_recent"] is True
            assert subs[0]["steps"][0]["action"] == "search_code"
            kinds = [k for k, _ in events]
            assert "subagent_started" in kinds and "subagent_finished" in kinds
            assert any(k == "subagent_finished" and d.get("ok") for k, d in events)
    finally:
        sub_mod.LLMClient = orig
        parent.end()
    print("ok: 子代理独立活动行 / 父子关联 / RunLog 生命周期事件")


def check_executor_wrapper() -> None:
    reg = reset_activity_registry()
    with tempfile.TemporaryDirectory() as td:
        proj = ProjectConfig(name="p", path=Path(td))
        ex = TaskExecutor(proj, LLMConfig(api_key="k", base_url="http://x/v1",
                                          model="m"), team_role="backend",
                          agent_name="后端开发")
        task = SimpleNamespace(id="T-EX", title="executor task", path=Path(td) / "T-EX.md")

        def fake_ok(t, guide, skills=None):
            snap = reg.snapshot()
            assert snap["summary"]["active_agents"] == 1
            assert snap["agents"][0]["task_id"] == "T-EX"
            ex._activity_stage(phase="testing", action="run_test", target="pytest -q")
            return TaskResult(task_id=t.id, outcome="done", summary="finished")

        ex._run_task_impl = fake_ok  # type: ignore[method-assign]
        res = ex.run_task(task, "")
        assert res.outcome == "done"
        snap = reg.snapshot(include_recent=True)
        assert snap["summary"]["active_agents"] == 0
        assert snap["agents"][0]["status"] == "done"
        assert snap["agents"][0]["last_result"]["summary"] == "finished"

        def fake_boom(t, guide, skills=None):
            raise RuntimeError("boom")

        ex._run_task_impl = fake_boom  # type: ignore[method-assign]
        try:
            ex.run_task(task, "")
            raise AssertionError("exception should propagate")
        except RuntimeError:
            pass
        snap = reg.snapshot(include_recent=True)
        assert snap["summary"]["active_agents"] == 0
        assert snap["agents"][-1]["status"] == "error"
    print("ok: TaskExecutor 包装层正常/异常均结束活动，无幽灵条目")


def main() -> int:
    check_registry_lifecycle()
    check_registry_filters_and_safety()
    check_registry_concurrency()
    check_descriptors()
    check_model_metrics()
    check_llm_activity_lifecycle()
    check_review_activity()
    check_subagent_activity()
    check_executor_wrapper()
    print("\nAgent 行动轨迹测试全部通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
