"""Codex adapter 事件收敛单测（不依赖真实 Codex/网络）。

直跑：uv run python tests/test_codex_adapter.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.harness_adapters.codex import interpret_events


def check_completed_with_warning() -> None:
    events = [
        {"type": "thread.started"},
        {"type": "item.completed",
         "item": {"type": "error", "message": "Model metadata not found"}},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "Done."}},
        {"type": "turn.completed",
         "usage": {"input_tokens": 1234, "output_tokens": 56}},
    ]
    status, summary, usage, diag = interpret_events(events, 0)
    assert status == "completed" and summary == "Done."
    assert usage == {"prompt_tokens": 1234, "completion_tokens": 56}
    assert diag == ["Model metadata not found"]
    print("ok: completed 收敛（忽略非致命 error item，usage 映射）")


def check_failed() -> None:
    events = [
        {"type": "turn.started"},
        {"type": "turn.failed", "error": {"message": "context window exceeded"}},
    ]
    status, summary, _, _ = interpret_events(events, 1)
    assert status == "error" and "context window exceeded" in summary
    print("ok: turn.failed 映射为 error")


def check_exit_code_without_turn_completed() -> None:
    events = [{"type": "error", "message": "network down"}]
    status, summary, _, _ = interpret_events(events, 2)
    assert status == "error" and "退出码 2" in summary and "network down" in summary
    print("ok: 非零退出码 + 无 turn.completed 映射为 error")


def check_protocol_echo_cleaned() -> None:
    """CLI 照抄 Orcsy 终结协议时，摘要应取其中的 summary 而不是整行 JSON。"""
    echoed = '{"type":"result","status":"completed","summary":"修好了，测试通过"}'
    events = [
        {"type": "item.completed", "item": {"type": "agent_message", "text": echoed}},
        {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 2}},
    ]
    status, summary, _, _ = interpret_events(events, 0)
    assert status == "completed" and summary == "修好了，测试通过", (status, summary)
    print("ok: 照抄终结协议时提取 summary")


def main() -> int:
    check_completed_with_warning()
    check_failed()
    check_exit_code_without_turn_completed()
    check_protocol_echo_cleaned()
    print("\nCodex adapter 事件收敛测试全部通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
