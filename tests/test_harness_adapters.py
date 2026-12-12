"""M3 具名 adapter 自检：Claude Code / Codex 事件映射、失败收敛与凭据目录隔离。

运行：uv run python tests/test_harness_adapters.py

覆盖：
- Claude `result` 事件 → Orcsy 终结状态（成功/错误/轮次上限/未知 subtype/非零退出）
- Claude usage 合并缓存读写 token
- Codex v2 事件流 → 终结状态（turn.completed/failed、缺完成、非零退出、错误项）
- 两个 CLI 照抄 Orcsy JSON 终结协议时，摘要提取为人类可读文本
- POSIX 下真实启动 fake CLI，验证 --claude-home / --codex-home 注入子进程环境
  （Windows 无 shebang 可执行语义，该段跳过）
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.harness_adapters.claude_code import interpret_result as claude_interpret
from orcsy.harness_adapters.codex import interpret_events as codex_interpret
from orcsy.harness_adapters._common import stderr_tail


def check_stderr_tail() -> None:
    text = ("error: unexpected argument '--bad' found\n\n"
            "Usage: codex exec [OPTIONS]\nFor more information, try '--help'.")
    assert stderr_tail(text).startswith("error: unexpected argument"), stderr_tail(text)
    assert stderr_tail("warning: deprecation\n") == "warning: deprecation"
    assert stderr_tail("") == ""
    print("① stderr 关键错误行提取：优先 error/login/network 提示 ✅")


def check_claude_mapping() -> None:
    status, summary, usage = claude_interpret({
        "type": "result", "subtype": "success", "is_error": False,
        "result": "完成修复",
        "usage": {"input_tokens": 100, "cache_read_input_tokens": 20,
                  "cache_creation_input_tokens": 5, "output_tokens": 7},
    }, 0)
    assert (status, summary) == ("completed", "完成修复"), (status, summary)
    assert usage == {"prompt_tokens": 125, "completion_tokens": 7}, usage

    status, summary, _ = claude_interpret({
        "type": "result", "subtype": "error_max_turns", "result": "轮次用尽",
    }, 0)
    assert status == "blocked" and "轮次用尽" in summary and "error_max_turns" in summary

    status, summary, _ = claude_interpret({
        "type": "result", "subtype": "success", "is_error": True,
        "result": "Invalid API key · Please run /login",
    }, 0)
    assert status == "error" and "Invalid API key" in summary, (status, summary)

    status, _, _ = claude_interpret({
        "type": "result", "subtype": "success", "is_error": False, "result": "假成功",
    }, 3)
    assert status == "error", "退出码非 0 不得映射为 completed"

    status, summary, _ = claude_interpret({
        "type": "result", "subtype": "weird_future_subtype", "result": "x",
    }, 0)
    assert status == "error" and "weird_future_subtype" in summary

    # CLI 照抄提示词里的 JSON 终结协议时，提取其中 summary，避免摘要是一行 JSON
    _, summary, _ = claude_interpret({
        "type": "result", "subtype": "success", "is_error": False,
        "result": '```json\n{"type":"result","status":"completed","summary":"真实摘要"}\n```',
    }, 0)
    assert summary == "真实摘要", summary
    print("② Claude 映射：成功/错误/轮次上限/未知 subtype/非零退出/JSON 摘要 ✅")


def check_codex_mapping() -> None:
    status, summary, usage, diags = codex_interpret([
        {"type": "thread.started"},
        {"type": "item.completed",
         "item": {"type": "agent_message", "text": "修复完成"}},
        {"type": "turn.completed",
         "usage": {"input_tokens": 321, "output_tokens": 45}},
    ], 0)
    assert (status, summary) == ("completed", "修复完成"), (status, summary)
    assert usage == {"prompt_tokens": 321, "completion_tokens": 45}, usage
    assert diags == []

    status, summary, _, _ = codex_interpret([
        {"type": "turn.failed", "error": {"message": "stream error: connection refused"}},
    ], 1)
    assert status == "error" and "connection refused" in summary, (status, summary)

    status, summary, _, _ = codex_interpret([], 1)
    assert status == "error" and "退出码 1" in summary, (status, summary)

    status, summary, _, diags = codex_interpret([
        {"type": "item.completed", "item": {"type": "error", "message": "auth required"}},
    ], 0)
    assert status == "error" and "auth required" in diags, (status, diags)
    assert summary == "auth required", summary

    status, summary, _, _ = codex_interpret([{"type": "thread.started"}], 0)
    assert status == "error" and "未返回 turn.completed" in summary, summary

    # CLI 只往 stderr 报错（登录/网络）时，原因进入摘要而不是只剩退出码
    status, summary, _, _ = codex_interpret(
        [], 2, stderr_tail="login required: no credentials found\n")
    assert status == "error" and "login required" in summary, summary

    # 提示词协议被照抄进最终消息：取 JSON 内的 summary
    status, summary, _, _ = codex_interpret([
        {"type": "item.completed", "item": {
            "type": "agent_message",
            "text": '{"type":"result","status":"completed","summary":"Codex 摘要"}'}},
        {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}},
    ], 0)
    assert status == "completed" and summary == "Codex 摘要", summary
    print("③ Codex 映射：完成/失败/缺完成/非零退出/错误项/JSON 摘要 ✅")


FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys
prompt = sys.stdin.read()
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "result": "home=" + os.environ.get("CLAUDE_CONFIG_DIR", ""),
                  "usage": {"input_tokens": 3, "output_tokens": 1}}), flush=True)
'''

FAKE_CODEX = r'''#!/usr/bin/env python3
import json, os, sys
prompt = sys.stdin.read()
print(json.dumps({"type": "thread.started"}), flush=True)
print(json.dumps({"type": "item.completed", "item": {
    "type": "agent_message", "text": "home=" + os.environ.get("CODEX_HOME", "")}}), flush=True)
print(json.dumps({"type": "turn.completed",
                  "usage": {"input_tokens": 4, "output_tokens": 2}}), flush=True)
'''

FAKE_CODEX_FAIL = r'''#!/usr/bin/env python3
import sys
sys.stderr.write("login required: no credentials found\n")
sys.exit(2)
'''

FAKE_CLAUDE_FAIL = r'''#!/usr/bin/env python3
import sys
sys.stderr.write("Invalid API key · Please run /login\n")
sys.exit(1)
'''


def _run_adapter(module: str, args: list[str], prompt: str) -> dict:
    env = dict(os.environ)
    proc = subprocess.run(
        [sys.executable, "-m", module] + args,
        input=prompt, text=True, encoding="utf-8", errors="replace",
        capture_output=True, timeout=60, env=env, check=False,
    )
    lines = [ln for ln in (proc.stdout or "").splitlines() if ln.strip()]
    assert lines, (proc.returncode, proc.stdout, proc.stderr)
    return json.loads(lines[-1]), proc


def check_posix_end_to_end() -> None:
    if os.name == "nt":
        print("④ fake CLI 端到端：Windows 跳过（POSIX shebang 专用）")
        return
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        claude = tmp / "fake-claude"
        claude.write_text(FAKE_CLAUDE, encoding="utf-8")
        claude.chmod(0o755)
        home = tmp / "claude-home"
        home.mkdir()
        payload, proc = _run_adapter(
            "orcsy.harness_adapters.claude_code",
            ["--claude", str(claude), "--claude-home", str(home)], "任务")
        assert payload["status"] == "completed", (payload, proc.stderr)
        assert payload["summary"] == f"home={home}", payload

        codex = tmp / "fake-codex"
        codex.write_text(FAKE_CODEX, encoding="utf-8")
        codex.chmod(0o755)
        chome = tmp / "codex-home"
        chome.mkdir()
        payload, proc = _run_adapter(
            "orcsy.harness_adapters.codex",
            ["--codex", str(codex), "--codex-home", str(chome)], "任务")
        assert payload["status"] == "completed", (payload, proc.stderr)
        assert payload["summary"] == f"home={chome}", payload

        broken = tmp / "broken-codex"
        broken.write_text(FAKE_CODEX_FAIL, encoding="utf-8")
        broken.chmod(0o755)
        payload, _ = _run_adapter(
            "orcsy.harness_adapters.codex", ["--codex", str(broken)], "任务")
        assert payload["status"] == "error", payload
        assert "login required" in payload["summary"], payload

        broken_claude = tmp / "broken-claude"
        broken_claude.write_text(FAKE_CLAUDE_FAIL, encoding="utf-8")
        broken_claude.chmod(0o755)
        payload, _ = _run_adapter(
            "orcsy.harness_adapters.claude_code",
            ["--claude", str(broken_claude)], "任务")
        assert payload["status"] == "error", payload
        assert "Invalid API key" in payload["summary"], payload
    print("④ fake CLI 端到端：成功映射 + --claude-home/--codex-home + 失败原因回填 ✅")


def main() -> int:
    check_stderr_tail()
    check_claude_mapping()
    check_codex_mapping()
    check_posix_end_to_end()
    print("\nM3 具名 adapter 自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
