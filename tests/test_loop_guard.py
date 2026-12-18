"""死循环分层护栏自检。

覆盖 2026-12-07/08 生产事故暴露的全部失效点：
1. 参数每次变、结果相同（browser_eval ?x=N）——连续相同结果熔断。
2. 参数/结果完全相同——「第 N 次」警告不再污染结果指纹，必须真正熔断。
3. A/B 交替结果——滑动窗口识别，不能靠「连续」计数漏掉。
4. 多轮无新信息 / 正文复读——无进展兜底。
5. 时间戳/耗时/UUID/临时路径等噪声——归一化后仍算相同结果。
6. 成功写文件重置计数——TDD「改代码→跑测试」不能被误杀。
7. 轮询工具豁免——browser_snapshot 等反复等待不触发熔断。
8. 合法长任务（持续产生新信息）不被误杀，-1 不限轮数语义不变。

运行：uv run python tests/test_loop_guard.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.config import LLMConfig
from orcsy.llm import LLMClient, finish_response
from orcsy.loop_guard import (
    LoopGuard,
    LoopGuardLimits,
    canonical_args,
    normalize_result,
    result_digest,
)
from orcsy.tools import TOOLS, FinishSignal, ToolContext


class _ScriptedLLM(LLMClient):
    """按脚本返回工具调用；script(turn) -> (tool, args_dict, content)。"""

    def __init__(self, cfg: LLMConfig, script) -> None:
        super().__init__(cfg)
        self._script = script
        self.n = 0

    def _step_openai(self, use_tools: bool):  # type: ignore[override]
        self.n += 1
        self.usage["turns"] = self.n
        name, args, content = self._script(self.n)
        if name == "finish":
            payload = json.dumps({"action": "completed", "summary": "完成"})
            return (
                {"role": "assistant", "content": content or None,
                 "tool_calls": [{"id": "cf", "type": "function",
                                 "function": {"name": "finish",
                                              "arguments": payload}}]},
                [("cf", "finish", payload)],
                "",
            )
        args_json = json.dumps(args, ensure_ascii=False)
        return (
            {"role": "assistant", "content": content or None,
             "tool_calls": [{"id": f"c{self.n}", "type": "function",
                             "function": {"name": name, "arguments": args_json}}]},
            [(f"c{self.n}", name, args_json)],
            "",
        )


def _run_script(script, tmp: Path, enabled: set[str],
                produces_code: bool = False):
    ctx = ToolContext(root=tmp, produces_code=produces_code,
                      enabled_tools=frozenset(enabled))
    client = _ScriptedLLM(
        LLMConfig(api_key="k", base_url="http://localhost:9", model="m"), script)
    client.reset("你是测试助手。")
    try:
        resp = client.run_task_loop("验证循环护栏", ctx, max_turns=-1)
    except FinishSignal as sig:
        resp = finish_response(sig.payload)
    return resp, client


def _with_tool(name: str, result):
    """临时替换工具实现；result 可以是常量或 (ctx,args)->str。"""
    saved = TOOLS.get(name)
    if callable(result):
        TOOLS[name] = ("fake", {}, result)
    else:
        TOOLS[name] = ("fake", {}, lambda ctx, args: result)

    def restore() -> None:
        if saved is None:
            TOOLS.pop(name, None)
        else:
            TOOLS[name] = saved

    return restore


def test_same_result_with_changing_args() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        restore = _with_tool("browser_eval", "ok:/home")

        def script(n):
            if n > 20:
                return "finish", {}, None
            return "browser_eval", {"expression": f"push('/x?x={n}')"}, None

        try:
            resp, client = _run_script(script, Path(tmp),
                                       {"browser_eval", "finish"})
        finally:
            restore()
        assert resp.action == "blocked", (resp.action, resp.notes)
        assert "repeated tool-result loop detected" in (resp.notes or ""), resp.notes
        assert client.usage["turns"] <= 10, client.usage["turns"]
    print("ok: 参数变化 + 相同结果 → 连续相同结果熔断")


def test_identical_args_hard_stop() -> None:
    """回归：旧实现把「第 N 次」警告拼进结果，导致同参调用永远不熔断。"""
    counter = {"n": 0}

    def changing_output(ctx, args):
        counter["n"] += 1
        return f"tick {counter['n']}"  # 结果每次都变，但参数完全相同

    with tempfile.TemporaryDirectory() as tmp:
        restore = _with_tool("run_command", changing_output)

        def script(n):
            if n > 20:
                return "finish", {}, None
            return "run_command", {"command": ["echo", "x"]}, None

        try:
            resp, client = _run_script(script, Path(tmp),
                                       {"run_command", "finish"})
        finally:
            restore()
        assert resp.action == "blocked", (resp.action, resp.notes)
        assert "repeated tool-call loop detected" in (resp.notes or ""), resp.notes
        assert client.usage["turns"] <= 14, client.usage["turns"]
    print("ok: 完全相同参数 → 同参重复熔断（警告不污染指纹）")


def test_identical_args_and_result_old_bug() -> None:
    """旧事故原形：完全相同的参数 + 完全相同的结果。

    旧实现把「第 N 次」警告拼进结果后再比较，N 每轮递增导致结果永远不同；
    本用例必须真正熔断（同结果或同参任一命中均可）。
    """
    with tempfile.TemporaryDirectory() as tmp:
        restore = _with_tool("run_command", "退出码 0\nx\n")

        def script(n):
            if n > 20:
                return "finish", {}, None
            return "run_command", {"command": ["echo", "x"]}, None

        try:
            resp, client = _run_script(script, Path(tmp),
                                       {"run_command", "finish"})
        finally:
            restore()
        assert resp.action == "blocked", (resp.action, resp.notes)
        assert "loop detected" in (resp.notes or ""), resp.notes
        assert client.usage["turns"] <= 13, client.usage["turns"]
    print("ok: 同参 + 同结果旧事故原形 → 真正熔断（警告不再污染指纹）")


def test_run_command_polling_has_headroom() -> None:
    """run_command 轮询服务就绪：同一失败结果允许 10 次，之后熔断。"""
    guard = LoopGuard()
    stop_at = 0
    for i in range(1, 14):
        guard.begin_turn()
        verdict = guard.observe_tool(
            "run_command",
            {"command": ["curl", f"http://127.0.0.1:3000/health?x={i}"]},
            "错误：connection refused")
        guard.end_turn("", progressed=False)
        if verdict.should_stop:
            stop_at = i
            break
    assert stop_at == 10, stop_at
    print("ok: run_command 轮询同结果放宽到 10 次（避免等待服务时误杀）")


def test_alternating_results_stop() -> None:
    """A/B 交替（A B A B…）不能靠「连续相同」计数，必须用滑动窗口。"""
    counter = {"n": 0}

    def alternating(ctx, args):
        counter["n"] += 1
        return "ok:/a" if counter["n"] % 2 else "ok:/b"

    with tempfile.TemporaryDirectory() as tmp:
        restore = _with_tool("browser_eval", alternating)

        def script(n):
            if n > 30:
                return "finish", {}, None
            return "browser_eval", {"expression": f"push('/x?x={n}')"}, None

        try:
            resp, client = _run_script(script, Path(tmp),
                                       {"browser_eval", "finish"})
        finally:
            restore()
        assert resp.action == "blocked", (resp.action, resp.notes)
        assert "alternating repeat loop detected" in (resp.notes or ""), resp.notes
        assert client.usage["turns"] <= 14, client.usage["turns"]
    print("ok: A/B 交替结果 → 滑动窗口熔断")


def test_progress_resets_loop_counters() -> None:
    """改代码（成功写文件）后，重复观测计数重置；TDD 循环不误杀。"""
    with tempfile.TemporaryDirectory() as tmp:
        restore = _with_tool("browser_eval", "ok:/same")

        def script(n):
            if n == 4:
                return "write_file", {"path": "app.py", "content": "x = 1\n"}, None
            if n >= 8:
                return "finish", {}, None
            return "browser_eval", {"expression": f"push('/x?x={n}')"}, None

        try:
            resp, client = _run_script(
                script, Path(tmp), {"browser_eval", "write_file", "finish"})
        finally:
            restore()
        assert resp.action == "completed", (resp.action, resp.notes)
        assert client.usage["turns"] == 8, client.usage["turns"]
    print("ok: 成功写文件重置计数，TDD 循环不误杀")


def test_polling_tools_exempt() -> None:
    """browser_snapshot 等轮询工具反复返回同一快照，不应触发熔断。"""
    with tempfile.TemporaryDirectory() as tmp:
        restore = _with_tool("browser_snapshot", "页面快照：未变化")

        def script(n):
            if n >= 30:
                return "finish", {}, None
            return "browser_snapshot", {}, None

        try:
            resp, client = _run_script(script, Path(tmp),
                                       {"browser_snapshot", "finish"})
        finally:
            restore()
        assert resp.action == "completed", (resp.action, resp.notes)
        assert client.usage["turns"] == 30, client.usage["turns"]
    print("ok: 轮询工具豁免，30 次相同快照不误杀")


def test_result_normalization() -> None:
    a = ("写入成功\n耗时 0.42s\n时间 2026-12-08 01:02:03\n"
         "id=550e8400-e29b-41d4-a716-446655440000\n"
         "C:\\Users\\x\\AppData\\Local\\Temp\\t1\\out.txt")
    b = ("写入成功\n耗时 12.7s\n时间 2026-12-08 09:11:59\n"
         "id=123e4567-e89b-12d3-a456-426614174000\n"
         "C:\\Users\\x\\AppData\\Local\\Temp\\t2\\out.txt")
    assert normalize_result(a) == normalize_result(b), (
        normalize_result(a), normalize_result(b))
    assert result_digest(a) == result_digest(b)
    assert canonical_args('{"b": 1, "a": 2}') == canonical_args('{"a":2,"b":1}')
    # git SHA / 长十六进制串不归一化：不同提交是有效信息
    assert normalize_result("a" * 40) != normalize_result("b" * 40)
    print("ok: 时间戳/耗时/UUID/临时路径/JSON 键序归一化")


def test_polling_streak_bounded() -> None:
    """纯轮询工具不能无限刷：连续 60 次截图/等待/日志必须收口。"""
    guard = LoopGuard()
    stop_at = 0
    for i in range(1, 70):
        guard.begin_turn()
        verdict = guard.observe_tool("browser_snapshot", {}, "页面快照：未变化")
        guard.end_turn("", progressed=False)
        if verdict.should_stop:
            stop_at = i
            break
    assert stop_at == guard.limits.polling_stop, stop_at
    print(f"ok: 纯轮询 {stop_at} 次后熔断（正常等待请用 browser_wait）")


def test_generic_ok_result_has_higher_threshold() -> None:
    """点击/填写常统一返回 ok：不同动作的相同 ok 不应在 6 次就误杀。"""
    guard = LoopGuard()
    stop_at = 0
    for i in range(1, 15):
        guard.begin_turn()
        verdict = guard.observe_tool(
            "browser_click", {"selector": f"#btn-{i}"}, "ok")
        guard.end_turn("", progressed=False)
        if verdict.should_stop:
            stop_at = i
            break
    assert stop_at == guard.limits.same_result_stop * 2, stop_at
    print(f"ok: 低信息量 ok 结果放宽到 {stop_at} 次才熔断（不误杀正常点击）")


def test_unlimited_new_info_no_false_positive() -> None:
    """-1 长任务：每轮都有新命令/新结果，护栏不得熔断。"""
    guard = LoopGuard()
    for i in range(200):
        guard.begin_turn()
        verdict = guard.observe_tool(
            "run_command", {"command": ["echo", str(i)]}, f"输出 {i}")
        assert not verdict.should_stop, (i, verdict.stop_reason)
        end = guard.end_turn(f"第 {i} 步完成", progressed=False)
        assert not end.should_stop, (i, end.stop_reason)
    print("ok: 200 轮持续新信息不误杀（不限轮数语义保持）")


def test_stale_and_content_guards() -> None:
    """无新信息兜底 + 复读兜底：用收紧阈值隔离验证。"""
    limits = LoopGuardLimits(
        repeat_stop=99, same_result_stop=99, window_repeat_stop=99,
        stale_warn=3, stale_stop=5, content_warn=2, content_stop=3,
        content_min_chars=10)
    guard = LoopGuard(limits)
    same_text = "我先检查一下页面结构，然后再决定下一步怎么处理这个问题。"
    stops: list[str] = []
    for _ in range(5):
        guard.begin_turn()
        guard.observe_tool("browser_eval", {"expression": "check()"}, "ok:/home")
        verdict = guard.end_turn(same_text, progressed=False)
        if verdict.should_stop:
            stops.append(verdict.stop_reason)
            break
    assert stops and "repetition loop detected" in stops[0], stops

    limits2 = LoopGuardLimits(
        repeat_stop=99, same_result_stop=99, window_repeat_stop=99,
        stale_warn=2, stale_stop=4, content_stop=99)
    guard2 = LoopGuard(limits2)
    stops2: list[str] = []
    for _ in range(6):
        guard2.begin_turn()
        # 结果与首轮相同（无新信息），但不连续同结果/不在窗口重复阈值内
        guard2.observe_tool("browser_eval", {"expression": "check()"}, "ok:/home")
        verdict = guard2.end_turn("推进中，没有复读内容需要比较。", progressed=False)
        if verdict.should_stop:
            stops2.append(verdict.stop_reason)
            break
    assert stops2 and "no-progress loop detected" in stops2[0], stops2
    print("ok: 无新信息 / 复读兜底熔断")


class _MultiCallOnceLLM(LLMClient):
    """第一轮一次性发起 8 个 browser_eval 调用，用于验证多调用轮的中途熔断配对。"""

    def __init__(self, cfg: LLMConfig) -> None:
        super().__init__(cfg)
        self.n = 0

    def _step_openai(self, use_tools: bool):  # type: ignore[override]
        self.n += 1
        if self.n == 1:
            calls = []
            for i in range(8):
                args = json.dumps({"expression": f"push('/x?x={i}')"})
                calls.append((f"c{i}", "browser_eval", args))
            msg = {
                "role": "assistant", "content": None,
                "tool_calls": [
                    {"id": cid, "type": "function",
                     "function": {"name": name, "arguments": args}}
                    for cid, name, args in calls
                ],
            }
            return msg, calls, ""
        payload = json.dumps({"action": "completed", "summary": "完成"})
        return (
            {"role": "assistant", "content": None,
             "tool_calls": [{"id": "cf", "type": "function",
                             "function": {"name": "finish",
                                          "arguments": payload}}]},
            [("cf", "finish", payload)],
            "",
        )


def test_multi_call_turn_keeps_tool_result_pairing() -> None:
    """一轮内多调用时中途熔断：未执行的 call 也必须补 tool 结果，保持协议完整。"""
    with tempfile.TemporaryDirectory() as tmp:
        restore = _with_tool("browser_eval", "ok:/home")
        ctx = ToolContext(root=Path(tmp),
                          enabled_tools=frozenset({"browser_eval", "finish"}))
        client = _MultiCallOnceLLM(
            LLMConfig(api_key="k", base_url="http://localhost:9", model="m"))
        client.reset("你是测试助手。")
        try:
            resp = client.run_task_loop("验证多调用轮熔断", ctx, max_turns=-1)
        except FinishSignal as sig:
            resp = finish_response(sig.payload)
        finally:
            restore()
        assert resp.action == "completed", (resp.action, resp.notes)
        result_ids = {m.get("tool_call_id") for m in client.messages
                      if m.get("role") == "tool"}
        expected = {f"c{i}" for i in range(8)}
        assert expected <= result_ids, (expected, result_ids)
    print("ok: 一轮多调用中途熔断仍补齐 tool 结果（协议配对完整）")


def test_identical_args_interleaved_not_stopped() -> None:
    """回归 2026-12-08：QA 多轮回归里分散的登录点击不是「连续同参」死循环。

    生产任务在 233 轮里点了 8 次 ``{"ref":"e3"}``，中间隔着快照/网络/读文件/
    命令等真实排查调用；旧的累计计数把它判成连续 8 次并强制收尾。
    """
    guard = LoopGuard()
    click_result = "已成功点击元素 'e3' (位于坐标 [374, 489])"
    for i in range(1, 13):
        guard.begin_turn()
        v1 = guard.observe_tool("browser_click", {"ref": "e3"}, click_result)
        assert not v1.should_stop, (i, v1.stop_reason)
        v2 = guard.observe_tool(
            "browser_eval", {"expression": f"inspect({i})"},
            f'{{"path":"/signin","probe":{i},"token":false}}')
        assert not v2.should_stop, (i, v2.stop_reason)
        guard.end_turn("继续排查登录流程", progressed=False)
    print("ok: 同参点击被真实排查调用打断 → 不判死循环（2026-12-08 误判回归）")


def test_click_snapshot_loop_still_stops() -> None:
    """点同一元素 + 反复快照：轮询不打断 streak，纯打转仍要收口。"""
    guard = LoopGuard()
    stop_at = 0
    for i in range(1, 10):
        guard.begin_turn()
        verdict = guard.observe_tool(
            "browser_click", {"ref": "e3"}, "已成功点击元素 'e3'")
        if verdict.should_stop:
            stop_at = i
            break
        guard.observe_tool("browser_snapshot", {"max_chars": 1200}, f"快照 {i}")
        guard.end_turn("", progressed=False)
    # 第 3 次先命中同参警告（警告提前返回，不推进同结果 streak），第 7 次同结果熔断
    assert stop_at and stop_at <= LoopGuardLimits().repeat_stop, stop_at
    print("ok: 点击→快照纯打转仍在同参/同结果阈值内收口")


def main() -> int:
    _stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(_stdout_reconfigure):
        _stdout_reconfigure(encoding="utf-8", errors="replace")
    test_same_result_with_changing_args()
    test_identical_args_hard_stop()
    test_identical_args_and_result_old_bug()
    test_run_command_polling_has_headroom()
    test_alternating_results_stop()
    test_progress_resets_loop_counters()
    test_polling_tools_exempt()
    test_polling_streak_bounded()
    test_generic_ok_result_has_higher_threshold()
    test_identical_args_interleaved_not_stopped()
    test_click_snapshot_loop_still_stops()
    test_multi_call_turn_keeps_tool_result_pairing()
    test_result_normalization()
    test_unlimited_new_info_no_false_positive()
    test_stale_and_content_guards()
    print("\n死循环分层护栏自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
