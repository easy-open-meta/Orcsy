"""finish 参数不完整时的自动重试（模型补齐）测试。

验证：
1. 正常循环：缺少 summary / JSON 截断时先作为工具错误回给模型重试，补齐后正常完成；
2. 连续不完整达到上限才 blocked 兜底，备注明确缺失字段；
3. 同一轮混合其他工具调用时仍保持 tool_call/tool_result 配对；
4. 强制收尾轮同样允许补齐 finish 参数后重试；
5. finish_response 对不完整参数的兜底提示包含缺失原因。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.config import LLMConfig
from orcsy.llm import (
    AgentResponse,
    LLMClient,
    LLMResponseError,
    finish_response,
    finish_validation_error,
)
from orcsy.tools import FinishSignal, ToolContext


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


def _client(steps: list[tuple[dict, list[tuple[str, str, str]], str]]) -> tuple[LLMClient, list[int]]:
    client = LLMClient(LLMConfig(
        api_key="k", base_url="http://example.invalid/v1", model="test-model"))
    client.reset("system")
    seen: list[int] = []

    def fake_step(use_tools: bool):
        index = len(seen)
        seen.append(index)
        if index >= len(steps):
            raise AssertionError("model step script exhausted")
        return steps[index]

    client._step_openai = fake_step  # type: ignore[method-assign]
    return client, seen


def _run_loop(client: LLMClient, ctx: ToolContext, **kwargs):
    try:
        return client.run_task_loop("do the task", ctx, **kwargs)
    except FinishSignal as sig:
        return finish_response(sig.payload)


def check_incomplete_finish_then_retry() -> None:
    with tempfile.TemporaryDirectory() as td:
        ctx = ToolContext(root=Path(td))
        client, seen = _client([
            (_assistant([("c1", "finish", '{"action":"completed"}')]),
             [("c1", "finish", '{"action":"completed"}')], ""),
            (_assistant([("c2", "finish",
                          '{"action":"completed","summary":"implemented and verified","files_changed":[]}')]),
             [("c2", "finish",
               '{"action":"completed","summary":"implemented and verified","files_changed":[]}')], ""),
        ])
        resp = _run_loop(client, ctx, max_turns=5)
        assert resp.action == "completed", (resp.action, resp.notes)
        assert resp.summary == "implemented and verified"
        assert len(seen) == 2, seen
        # 第一轮的错误作为 tool 结果回到模型，提示补齐 summary 后重新 finish
        tool_msgs = [m for m in client.messages if m.get("role") == "tool"]
        assert len(tool_msgs) == 1, tool_msgs
        content = tool_msgs[0]["content"]
        assert "finish call was incomplete" in content
        assert "Call the finish tool again" in content
        assert "summary" in content
        print("ok: finish 缺 summary 先重试补齐再完成")


def check_truncated_json_finish_then_retry() -> None:
    with tempfile.TemporaryDirectory() as td:
        ctx = ToolContext(root=Path(td))
        truncated = '{"action":"completed","summary":'
        client, seen = _client([
            (_assistant([("c1", "finish", truncated)]),
             [("c1", "finish", truncated)], ""),
            (_assistant([("c2", "finish",
                          '{"action":"blocked","summary":"repo unavailable","notes":"network down"}')]),
             [("c2", "finish",
               '{"action":"blocked","summary":"repo unavailable","notes":"network down"}')], ""),
        ])
        resp = _run_loop(client, ctx, max_turns=5)
        assert resp.action == "blocked" and resp.summary == "repo unavailable", resp
        assert len(seen) == 2
        tool = [m for m in client.messages if m.get("role") == "tool"][0]
        assert "finish call was incomplete" in tool["content"]
        assert "action=" in tool["content"]
        print("ok: finish JSON 被截断先重试补齐再完成")


def check_repeated_invalid_finish_blocks_with_reason() -> None:
    with tempfile.TemporaryDirectory() as td:
        ctx = ToolContext(root=Path(td))
        bad = '{"action":"completed"}'
        steps = [
            (_assistant([(f"c{i}", "finish", bad)]),
             [(f"c{i}", "finish", bad)], "")
            for i in range(3)
        ]
        client, seen = _client(steps)
        resp = _run_loop(client, ctx, max_turns=10)
        assert resp.action == "blocked", resp.action
        assert "模型未按协议给出结论" in resp.notes
        assert "summary must be a non-empty" in resp.notes, resp.notes
        assert len(seen) == 3, seen
        # 前两次作为工具错误重试，第三次达到上限才终止
        tool_msgs = [m for m in client.messages if m.get("role") == "tool"]
        assert len(tool_msgs) == 2, len(tool_msgs)
        print("ok: 连续 3 次 finish 不完整才 blocked，且备注写明缺失原因")


def check_mixed_tool_call_pairing() -> None:
    with tempfile.TemporaryDirectory() as td:
        ctx = ToolContext(root=Path(td))
        bad = '{"action":"completed"}'
        calls = [("c1", "finish", bad), ("c2", "unknown_tool", "{}")]
        client, seen = _client([
            (_assistant(calls), calls, ""),
            (_assistant([("c3", "finish",
                          '{"action":"completed","summary":"ok"}')]),
             [("c3", "finish", '{"action":"completed","summary":"ok"}')], ""),
        ])
        resp = _run_loop(client, ctx, max_turns=5)
        assert resp.action == "completed" and resp.summary == "ok", resp
        assert len(seen) == 2
        tool_msgs = [m for m in client.messages if m.get("role") == "tool"]
        assert [m.get("tool_call_id") for m in tool_msgs] == ["c1", "c2"], tool_msgs
        assert "finish call was incomplete" in tool_msgs[0]["content"]
        assert "unknown_tool" in tool_msgs[1]["content"]
        print("ok: 混合工具调用轮面 finish 不完整时补齐所有 tool_result 配对")


def check_forced_closing_retry() -> None:
    with tempfile.TemporaryDirectory() as td:
        ctx = ToolContext(root=Path(td))
        bad = '{"action":"completed"}'
        good = '{"action":"completed","summary":"forced close ok"}'
        client, seen = _client([
            (_assistant([("c1", "finish", bad)]),
             [("c1", "finish", bad)], ""),
            (_assistant([("c2", "finish", bad)]),
             [("c2", "finish", bad)], ""),
            (_assistant([("c3", "finish", good)]),
             [("c3", "finish", good)], ""),
        ])
        # max_turns=1：第一轮 finish 不完整 → 进入强制收尾；收尾第 1 次仍不完整 → 重试后完成
        resp = _run_loop(client, ctx, max_turns=1)
        assert resp.action == "completed" and resp.summary == "forced close ok", resp
        assert len(seen) == 3, seen
        print("ok: 强制收尾轮 finish 不完整也会重试补齐")


def check_malformed_response_retry() -> None:
    """HTTP 200 但空内容/结构异常：先原地重试，成功则继续；耗尽才上抛 LLMError。"""
    with tempfile.TemporaryDirectory() as td:
        ctx = ToolContext(root=Path(td))
        good_args = '{"action":"completed","summary":"recovered after malformed response"}'
        good_step = (_assistant([("c1", "finish", good_args)]),
                     [("c1", "finish", good_args)], "")
        client = LLMClient(LLMConfig(
            api_key="k", base_url="http://example.invalid/v1", model="test-model"))
        client.reset("system")
        client.retry_backoff = (0, 0, 0)
        calls = {"n": 0}

        def flaky_step(use_tools: bool):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise LLMResponseError("大模型返回了空内容")
            return good_step

        client._step_openai = flaky_step  # type: ignore[method-assign]
        resp = _run_loop(client, ctx, max_turns=5)
        assert resp.action == "completed", (resp.action, resp.notes)
        assert resp.summary == "recovered after malformed response"
        assert calls["n"] == 2 + 1, calls

        # 连续 3 次（首次 + 2 次响应重试）仍异常才上抛，由执行器转 blocked
        client2 = LLMClient(LLMConfig(
            api_key="k", base_url="http://example.invalid/v1", model="test-model"))
        client2.reset("system")
        client2.retry_backoff = (0, 0, 0)
        bad_calls = {"n": 0}

        def always_bad(use_tools: bool):
            bad_calls["n"] += 1
            raise LLMResponseError("OpenAI 响应结构异常：{}")

        client2._step_openai = always_bad  # type: ignore[method-assign]
        try:
            client2.run_task_loop("do the task", ToolContext(root=Path(td)), max_turns=5)
            raise AssertionError("持续响应异常应上抛 LLMResponseError")
        except LLMResponseError as e:
            assert "响应结构异常" in str(e)
        assert bad_calls["n"] == 3, bad_calls
        print("ok: 空内容/结构异常响应先原地重试，耗尽才上抛")


def check_review_protocol_failure_is_error_not_fail() -> None:
    """审查模型未给出有效结论（fallback/强制收尾）应判 error 待补审，不误触发返工。"""
    import orcsy.runtime.review as review_mod
    from orcsy.config import ProjectConfig
    from orcsy.runtime.review import VERDICT_ERROR, VERDICT_FAIL, review_task
    from orcsy.tasks.model import Task

    def run_with(response: AgentResponse):
        class FakeClient:
            def __init__(self, cfg):
                self.usage = {"turns": 1, "prompt_tokens": 0,
                              "completion_tokens": 0, "cached_tokens": 0,
                              "cache_write_tokens": 0}
                self.budget = None
                self.event_sink = None

            def reset(self, system_prompt):
                pass

            def run_task_loop(self, task_prompt, ctx, max_turns=10,
                              on_progress=None):
                return response

        orig = review_mod.LLMClient
        review_mod.LLMClient = FakeClient
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                proj = ProjectConfig(name="p", path=root)
                task = Task(id="T-REV", path=root / "T-REV.md",
                            title="review", description="body")
                return review_task(
                    proj, task, root, "agent summary", "agent notes",
                    "diff --git a/app.py b/app.py", LLMConfig(
                        api_key="k", base_url="http://x/v1",
                        model="reviewer-model"),
                    max_turns=10)
        finally:
            review_mod.LLMClient = orig

    fallback = AgentResponse.fallback(
        "finish 参数不完整：summary must be a non-empty one-sentence conclusion")
    r1 = run_with(fallback)
    assert r1.verdict == VERDICT_ERROR, (r1.verdict, r1.summary, r1.error)
    assert "未给出有效结论" in r1.error and "finish 参数不完整" in r1.error

    forced = AgentResponse(
        action="blocked", summary="", files_changed=[], commit_message="",
        notes="forced termination (maximum work turns 10 reached): the model did not give a finish conclusion")
    r2 = run_with(forced)
    assert r2.verdict == VERDICT_ERROR, (r2.verdict, r2.error)
    assert "forced termination" in r2.error

    # 正常 blocked 结论（有 summary）仍应是审查不通过 fail，而非 error
    real_block = AgentResponse(
        action="blocked", summary="发现 1 个未修复缺陷", files_changed=[],
        commit_message="", notes="")
    r3 = run_with(real_block)
    assert r3.verdict == VERDICT_FAIL, (r3.verdict, r3.summary)
    print("ok: 审查协议失败判 error 待补审，正常 blocked 仍判 fail")


def check_review_preserves_outer_control() -> None:
    """执行器外层已注册停止信号时，review_task 复用而非覆盖/提前注销。"""
    import orcsy.runtime.review as review_mod
    from orcsy.config import ProjectConfig
    from orcsy.runtime.review import review_task
    from orcsy.tasks.control import TaskControls
    from orcsy.tasks.model import Task

    controls = TaskControls()
    outer = controls.begin("p", "T-CTRL")
    seen: list[object] = []

    class FakeClient:
        def __init__(self, cfg):
            self.usage = {"turns": 1, "prompt_tokens": 0,
                          "completion_tokens": 0, "cached_tokens": 0,
                          "cache_write_tokens": 0}
            self.budget = None
            self.event_sink = None

        def reset(self, system_prompt):
            pass

        def run_task_loop(self, task_prompt, ctx, max_turns=10, on_progress=None):
            seen.append(controls.event("p", "T-CTRL"))
            return AgentResponse(action="completed", summary="review ok",
                                 files_changed=[], commit_message="", notes="")

    orig_client = review_mod.LLMClient
    orig_controls = review_mod.get_task_controls
    review_mod.LLMClient = FakeClient
    review_mod.get_task_controls = lambda: controls
    try:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = ProjectConfig(name="p", path=root)
            task = Task(id="T-CTRL", path=root / "T-CTRL.md",
                        title="review", description="body")
            res = review_task(proj, task, root, "s", "n", "diff",
                              LLMConfig(api_key="k", base_url="http://x/v1",
                                        model="reviewer"))
            assert res.verdict == "pass", (res.verdict, res.error)
        assert seen and seen[0] is outer, "审查期间应沿用执行器注册的停止事件"
        assert controls.event("p", "T-CTRL") is outer, "审查结束不应注销外层控制"
    finally:
        review_mod.LLMClient = orig_client
        review_mod.get_task_controls = orig_controls
        controls.end("p", "T-CTRL")
    print("ok: 审查复用外层任务控制信号，不在审查结束时提前注销")


def check_validation_helper() -> None:
    assert finish_validation_error({}) != ""
    assert "summary" not in finish_validation_error(
        {"action": "completed", "summary": "ok"})
    assert finish_validation_error({"action": "completed", "summary": "ok"}) == ""
    r = finish_response({"action": "completed"})
    assert r.action == "blocked" and "summary must be a non-empty" in r.notes
    print("ok: finish_validation_error / finish_response 兜底原因")


def main() -> int:
    check_incomplete_finish_then_retry()
    check_truncated_json_finish_then_retry()
    check_repeated_invalid_finish_blocks_with_reason()
    check_mixed_tool_call_pairing()
    check_forced_closing_retry()
    check_malformed_response_retry()
    check_review_protocol_failure_is_error_not_fail()
    check_review_preserves_outer_control()
    check_validation_helper()
    print("\nfinish 参数不完整自动重试测试全部通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
