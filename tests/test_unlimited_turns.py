"""测试 max_turns=-1 真正不限轮数（不得被任何隐式硬上限截断）。

回归背景：为防 1788 轮死循环，曾在 unlimited 模式加过 120 轮硬上限
sanity_ceiling，导致用户显式配置 -1 的 QA 全流程 E2E 在第 121 轮被误杀。
修复后 -1 只有 finish / 停止信号 / 具体防死循环护栏能结束循环，无整体轮数墙。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.config import LLMConfig
from orcsy.llm import LLMClient, TaskStopped, finish_response
from orcsy.tasks.model import Task
from orcsy.tools import FinishSignal, ToolContext


class _ManyTurnsLLM(LLMClient):
    """替身：连续 N 轮写入不同文件（每轮都有实质进展，不触发循环护栏），最后 finish。"""

    def __init__(self, cfg: LLMConfig) -> None:
        super().__init__(cfg)
        self._scripted_turn = 0

    def _step_openai(self, use_tools: bool):  # type: ignore[override]
        self._scripted_turn += 1
        self.usage["turns"] = self._scripted_turn
        if self._scripted_turn < 130:
            i = self._scripted_turn
            args = json.dumps({"path": f"out{i}.py", "content": f"x = {i}\n"})
            return (
                {"role": "assistant", "content": None,
                 "tool_calls": [{"id": f"c{i}", "type": "function",
                                 "function": {"name": "write_file",
                                              "arguments": args}}]},
                [(f"c{i}", "write_file", args)],
                "",
            )
        return (
            {"role": "assistant", "content": None,
             "tool_calls": [{"id": "cf", "type": "function",
                             "function": {"name": "finish",
                                          "arguments": json.dumps(
                                              {"action": "completed", "summary": "完成"})}}]},
            [("cf", "finish", json.dumps({"action": "completed", "summary": "完成"}))],
            "",
        )


def test_unlimited_not_capped_at_120() -> None:
    """max_turns=-1：跑到第 130 轮仍能继续（不被 120 硬墙截断），最终正常 finish。"""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        ctx = ToolContext(root=Path(tmp), enabled_tools=frozenset({"write_file", "finish"}))
        client = _ManyTurnsLLM(LLMConfig(api_key="k", base_url="http://localhost:9",
                                         model="m"))
        client.reset("sys")
        # -1 = 不限轮数：130 轮后应仍能 finish（而非 120 轮被强制收尾 blocked）
        try:
            resp = client.run_task_loop("do it", ctx, max_turns=-1)
        except FinishSignal as sig:  # 与 executor 一致：捕获后转结构化结论
            resp = finish_response(sig.payload)
        assert resp.action == "completed", (resp.action, resp.summary)
        assert client.usage["turns"] >= 130, client.usage["turns"]
    print("ok: max_turns=-1 跑到 130 轮不被截断，正常 finish")


def test_finite_max_turns_still_caps() -> None:
    """有限轮数（如 10）仍然严格生效（保持既有语义）。"""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        ctx = ToolContext(root=Path(tmp), enabled_tools=frozenset({"write_file", "finish"}))
        client = _ManyTurnsLLM(LLMConfig(api_key="k", base_url="http://localhost:9",
                                         model="m"))
        client.reset("sys")
        resp = client.run_task_loop("do it", ctx, max_turns=10)
        # 10 轮后被强制收尾（fallback/blocked），不会跑到 130
        assert resp.action != "completed", resp.action
        assert client.usage["turns"] <= 11, client.usage["turns"]
    print("ok: 有限轮数 max_turns=10 仍严格生效")


def test_stop_event_breaks_unlimited() -> None:
    """unlimited + 强停信号：能被打断（不会永久挂死）。"""
    import tempfile
    import threading
    with tempfile.TemporaryDirectory() as tmp:
        stop = threading.Event()
        stop.set()
        ctx = ToolContext(root=Path(tmp), stop_event=stop,
                          enabled_tools=frozenset({"run_command", "finish"}))
        client = _ManyTurnsLLM(LLMConfig(api_key="k", base_url="http://localhost:9",
                                         model="m"))
        client.reset("sys")
        try:
            client.run_task_loop("do it", ctx, max_turns=-1)
            raise AssertionError("强停信号应抛出 TaskStopped")
        except TaskStopped:
            pass
    print("ok: unlimited 模式强停信号仍可秒级打断")


def test_read_loop_still_guarded_under_unlimited() -> None:
    """-1 不限轮数下，「永远重读同一文件」仍被护栏熔断（不会真的无限跑）。

    回归背景：护栏 1（同文件 >5 次拦截）的 continue 曾跳过护栏 2 的连读计数，
    导致被拦截的重读不累计，-1 模式下模型永远达不到熔断阈值而无限空转。
    修复后拦截也计入连读轮次；首次落盘前的代码任务按勘察预算（60 次）熔断。
    """
    import tempfile

    class _ReadLoopLLM(LLMClient):
        def __init__(self, cfg: LLMConfig) -> None:
            super().__init__(cfg)
            self.n = 0

        def _step_openai(self, use_tools: bool):  # type: ignore[override]
            self.n += 1
            self.usage["turns"] = self.n
            args = json.dumps({"path": "target.py"})
            return (
                {"role": "assistant", "content": None,
                 "tool_calls": [{"id": f"c{self.n}", "type": "function",
                                 "function": {"name": "read_file", "arguments": args}}]},
                [(f"c{self.n}", "read_file", args)], "",
            )

    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "target.py").write_text("x = 1\n", encoding="utf-8")
        ctx = ToolContext(root=Path(tmp), produces_code=True,
                          enabled_tools=frozenset({"read_file", "finish"}))
        client = _ReadLoopLLM(LLMConfig(api_key="k", base_url="http://localhost:9",
                                        model="m"))
        client.reset("sys")
        try:
            resp = client.run_task_loop("loop", ctx, max_turns=-1)
        except FinishSignal as sig:
            resp = finish_response(sig.payload)
        assert 20 < client.usage["turns"] < 80, \
            f"同文件重读应在勘察预算（60 次）内熔断，实际 {client.usage['turns']} 轮"
        assert resp.action == "blocked"
        # 熔断文案不得出现「最大轮数 -1」误导
        assert "-1" not in (resp.notes or ""), resp.notes
        assert "read-only loop detected" in (resp.notes or ""), resp.notes
    print("ok: -1 模式下同文件重读死循环被护栏提前熔断（文案无 -1 误导）")


def test_read_command_alternation_still_guarded() -> None:
    """read_file 与扫描类 run_command 交替调用也不能绕过只读熔断。

    回归背景：run_command 曾被当作写操作重置连续只读计数，模型只要在
    read_file 之间穿插 PowerShell 扫描命令就能无限空转（实际事故）。
    """
    import tempfile

    class _ReadCommandLoopLLM(LLMClient):
        def __init__(self, cfg: LLMConfig) -> None:
            super().__init__(cfg)
            self.n = 0

        def _step_openai(self, use_tools: bool):  # type: ignore[override]
            self.n += 1
            self.usage["turns"] = self.n
            if self.n % 2:
                name = "read_file"
                args = json.dumps({"path": "target.py"})
            else:
                name = "run_command"
                # 每轮命令输出都不同：避免触发「相同参数/相同结果」循环护栏，
                # 专门验证 run_command 不能重置只读熔断计数。
                args = json.dumps({"command": ["echo", f"scan-{self.n}"]})
            return (
                {"role": "assistant", "content": None,
                 "tool_calls": [{"id": f"c{self.n}", "type": "function",
                                 "function": {"name": name, "arguments": args}}]},
                [(f"c{self.n}", name, args)], "",
            )

    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "target.py").write_text("x = 1\n", encoding="utf-8")
        ctx = ToolContext(root=Path(tmp), produces_code=True,
                          enabled_tools=frozenset({"read_file", "run_command", "finish"}))
        client = _ReadCommandLoopLLM(LLMConfig(
            api_key="k", base_url="http://localhost:9", model="m"))
        client.reset("sys")
        try:
            resp = client.run_task_loop("loop", ctx, max_turns=-1)
        except FinishSignal as sig:
            resp = finish_response(sig.payload)
        assert 20 < client.usage["turns"] < 140, \
            f"read_file + run_command 交替也应被熔断，实际 {client.usage['turns']} 轮"
        assert resp.action == "blocked", (resp.action, resp.summary)
        assert "read-only loop detected" in (resp.notes or ""), resp.notes
    print("ok: read_file/run_command 交替空转被只读熔断（勘察预算 60 次）")


def test_coding_survey_grace_before_first_edit() -> None:
    """代码任务首次落盘前允许 60 次勘察；25 次读取不应被 20 次阈值误杀。

    真实案例：backend 补齐 CRUD 测试时先读控制器 / DTO / 既有测试写法，
    连续 20 个不同文件的正常勘察被旧阈值当成死循环熔断。
    """
    import tempfile

    class _SurveyThenWriteLLM(LLMClient):
        def __init__(self, cfg: LLMConfig) -> None:
            super().__init__(cfg)
            self.n = 0

        def _step_openai(self, use_tools: bool):  # type: ignore[override]
            self.n += 1
            self.usage["turns"] = self.n
            if self.n <= 25:
                name, args = "read_file", json.dumps({"path": f"f{self.n}.py"})
            elif self.n == 26:
                name, args = "write_file", json.dumps(
                    {"path": "out.py", "content": "x = 1\n"})
            elif self.n <= 36:
                name, args = "read_file", json.dumps({"path": f"f{self.n}.py"})
            else:
                name, args = "finish", json.dumps(
                    {"action": "completed", "summary": "done"})
            return (
                {"role": "assistant", "content": None,
                 "tool_calls": [{"id": f"c{self.n}", "type": "function",
                                 "function": {"name": name, "arguments": args}}]},
                [(f"c{self.n}", name, args)], "",
            )

    with tempfile.TemporaryDirectory() as tmp:
        for i in range(1, 45):
            Path(tmp, f"f{i}.py").write_text("x = 1\n", encoding="utf-8")
        task = Task(id="B-1", path=Path(tmp) / "B-1.md",
                    labels=["backend", "testing"])
        ctx = ToolContext(root=Path(tmp), current_task=task, produces_code=True,
                          enabled_tools=frozenset({"read_file", "write_file", "finish"}))
        client = _SurveyThenWriteLLM(LLMConfig(
            api_key="k", base_url="http://localhost:9", model="m"))
        client.reset("sys")
        try:
            resp = client.run_task_loop("survey then write", ctx, max_turns=-1)
        except FinishSignal as sig:
            resp = finish_response(sig.payload)
        assert resp.action == "completed", (resp.action, resp.notes)
        assert client.usage["turns"] >= 37, client.usage["turns"]
        assert "read-only loop detected" not in (resp.notes or ""), resp.notes
    print("ok: 代码任务首次落盘前 25 次勘察不被 20 次阈值误杀")


def test_post_edit_strict_read_loop_still_breaks() -> None:
    """产生过文件改动后，连续 20 次只读仍按严格阈值熔断。"""
    import tempfile

    class _EditThenReadLoopLLM(LLMClient):
        def __init__(self, cfg: LLMConfig) -> None:
            super().__init__(cfg)
            self.n = 0

        def _step_openai(self, use_tools: bool):  # type: ignore[override]
            self.n += 1
            self.usage["turns"] = self.n
            if self.n == 1:
                name, args = "write_file", json.dumps(
                    {"path": "out.py", "content": "x = 1\n"})
            else:
                name, args = "read_file", json.dumps({"path": f"f{self.n}.py"})
            return (
                {"role": "assistant", "content": None,
                 "tool_calls": [{"id": f"c{self.n}", "type": "function",
                                 "function": {"name": name, "arguments": args}}]},
                [(f"c{self.n}", name, args)], "",
            )

    with tempfile.TemporaryDirectory() as tmp:
        for i in range(1, 50):
            Path(tmp, f"f{i}.py").write_text("x = 1\n", encoding="utf-8")
        task = Task(id="B-2", path=Path(tmp) / "B-2.md", labels=["backend"])
        ctx = ToolContext(root=Path(tmp), current_task=task, produces_code=True,
                          enabled_tools=frozenset({"read_file", "write_file", "finish"}))
        client = _EditThenReadLoopLLM(LLMConfig(
            api_key="k", base_url="http://localhost:9", model="m"))
        client.reset("sys")
        try:
            resp = client.run_task_loop("edit then loop", ctx, max_turns=-1)
        except FinishSignal as sig:
            resp = finish_response(sig.payload)
        assert resp.action == "blocked", (resp.action, resp.summary)
        assert 20 <= client.usage["turns"] <= 30, client.usage["turns"]
        assert "read-only loop detected" in (resp.notes or ""), resp.notes
    print("ok: 首次落盘后连续 20 次只读进入检查点，仍按严格阈值熔断")


def test_doc_task_gets_higher_read_threshold() -> None:
    """docs/analysis 标签任务允许更多只读调研（60 次），但仍会熔断。"""
    import tempfile

    class _ReadLoopLLM(LLMClient):
        def __init__(self, cfg: LLMConfig) -> None:
            super().__init__(cfg)
            self.n = 0

        def _step_openai(self, use_tools: bool):  # type: ignore[override]
            self.n += 1
            self.usage["turns"] = self.n
            args = json.dumps({"path": "target.py"})
            return (
                {"role": "assistant", "content": None,
                 "tool_calls": [{"id": f"c{self.n}", "type": "function",
                                 "function": {"name": "read_file", "arguments": args}}]},
                [(f"c{self.n}", "read_file", args)], "",
            )

    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "target.py").write_text("x = 1\n", encoding="utf-8")
        task = Task(id="DOC-1", path=Path(tmp) / "DOC-1.md", labels=["docs"])
        ctx = ToolContext(root=Path(tmp), current_task=task, produces_code=True,
                          enabled_tools=frozenset({"read_file", "finish"}))
        client = _ReadLoopLLM(LLMConfig(
            api_key="k", base_url="http://localhost:9", model="m"))
        client.reset("sys")
        try:
            resp = client.run_task_loop("loop", ctx, max_turns=-1)
        except FinishSignal as sig:
            resp = finish_response(sig.payload)
        assert client.usage["turns"] > 20, \
            f"docs 任务不应在 20 次就被误杀，实际 {client.usage['turns']} 轮"
        assert client.usage["turns"] < 80, \
            f"docs 任务仍应有 60 次熔断上限，实际 {client.usage['turns']} 轮"
        assert resp.action == "blocked"
        assert "read-only loop detected" in (resp.notes or ""), resp.notes
    print("ok: docs/analysis 任务使用更高只读阈值（60 次）")


def main() -> int:
    test_unlimited_not_capped_at_120()
    test_finite_max_turns_still_caps()
    test_stop_event_breaks_unlimited()
    test_read_loop_still_guarded_under_unlimited()
    test_read_command_alternation_still_guarded()
    test_coding_survey_grace_before_first_edit()
    test_post_edit_strict_read_loop_still_breaks()
    test_doc_task_gets_higher_read_threshold()
    print("\nmax_turns=-1 真正不限轮数全部测试通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
