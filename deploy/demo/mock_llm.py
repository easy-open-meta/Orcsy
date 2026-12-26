#!/usr/bin/env python3
"""Standalone mock OpenAI-compatible LLM for the public Orcsy demo.

It never calls a real model provider and never accepts a real API key: it only
returns deterministic tool calls that complete the two demo tasks in
`demo-calc` (and passes the review gate). Runs on the private Compose network
only; no host port is published.
"""

from __future__ import annotations

import json
import os
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

HOST = os.environ.get("DEMO_LLM_HOST", "0.0.0.0")
PORT = int(os.environ.get("DEMO_LLM_PORT", "8000"))
DELAY = float(os.environ.get("DEMO_LLM_DELAY", "0.35"))
MODELS = ("orcsy-demo", "orcsy-demo-review")

CALC_DIVIDE_FIXED = '''"""Tiny calculator used by the Orcsy demo project."""


def add(a, b):
    return a + b


def divide(a, b):
    if b == 0:
        raise ValueError("division by zero")
    return a / b
'''

TEST_DIVIDE_FIXED = '''import unittest

from calc import add, divide


class CalcTest(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)

    def test_divide(self):
        self.assertEqual(divide(6, 3), 2)

    def test_divide_by_zero(self):
        with self.assertRaisesRegex(ValueError, "division by zero"):
            divide(1, 0)


if __name__ == "__main__":
    unittest.main()
'''

CALC_WITH_SUBTRACT = '''"""Tiny calculator used by the Orcsy demo project."""


def add(a, b):
    return a + b


def subtract(a, b):
    return a - b


def divide(a, b):
    if b == 0:
        raise ValueError("division by zero")
    return a / b
'''

TEST_WITH_SUBTRACT = '''import unittest

from calc import add, divide, subtract


class CalcTest(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)

    def test_subtract_positive(self):
        self.assertEqual(subtract(5, 3), 2)

    def test_subtract_negative(self):
        self.assertEqual(subtract(3, 5), -2)

    def test_divide(self):
        self.assertEqual(divide(6, 3), 2)

    def test_divide_by_zero(self):
        with self.assertRaisesRegex(ValueError, "division by zero"):
            divide(1, 0)


if __name__ == "__main__":
    unittest.main()
'''


def _tool_call(call_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
    }


def _chat_response(model: str, *, text: str | None = None,
                   tool_calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": text}
    finish = "stop"
    if tool_calls:
        message["tool_calls"] = tool_calls
        finish = "tool_calls"
    return {
        "id": "chatcmpl-orcsy-demo",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{
            "index": 0,
            "message": message,
            "finish_reason": finish,
        }],
        "usage": {
            "prompt_tokens": 128,
            "completion_tokens": 24,
            "total_tokens": 152,
        },
    }


def _all_text(payload: dict[str, Any]) -> str:
    chunks: list[str] = []
    for msg in payload.get("messages") or []:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if isinstance(content, str):
            chunks.append(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict):
                    chunks.append(str(part.get("text") or ""))
    return "\n".join(chunks)


def _tool_count(messages: list[Any]) -> int:
    return sum(1 for m in messages if isinstance(m, dict) and m.get("role") == "tool")


def _next_reply(payload: dict[str, Any]) -> dict[str, Any]:
    model = str(payload.get("model") or MODELS[0])
    messages = payload.get("messages") or []
    tools = payload.get("tools") or []
    text = _all_text(payload)
    lowered = text.lower()

    if not tools:
        if "commit-message generator" in lowered:
            if "subtract" in lowered:
                text = ("feat: 新增 subtract 函数与单元测试\n\n"
                        "- calc.py 增加 subtract(a, b) 实现\n"
                        "- test_calc.py 覆盖正数与负数结果\n"
                        "- 保留 divide 除零保护与现有测试")
            elif "division by zero" in lowered or "divide" in lowered:
                text = ("fix: 修复 divide 除零异常并补充测试\n\n"
                        "- calc.py 在除数为 0 时抛出 ValueError\n"
                        "- test_calc.py 新增除零用例")
            else:
                text = "chore: 更新演示项目"
            return _chat_response(model, text=text)
        return _chat_response(model, text="Orcsy demo mock model is ready.")

    # Independent review gate (model id is distinct from the executor model).
    if (model == "orcsy-demo-review"
            or "independent review agent" in lowered):
        if _tool_count(messages) == 0:
            return _chat_response(model, tool_calls=[
                _tool_call("demo-review-read", "read_file", {"path": "calc.py"}),
            ])
        return _chat_response(model, tool_calls=[
            _tool_call("demo-review-finish", "finish", {
                "action": "completed",
                "summary": "Demo review passed: implementation matches the "
                           "acceptance criteria and tests cover edge cases.",
                "issues": [],
            }),
        ])

    task_id = ""
    task_title = ""
    # 用 [ \t]*(\S.*)$ 而非 (.+?)\s*$ / [ \t]*(.+)$：后两者中前段量词与 .+/.+?
    # 都能匹配空格/制表符，长空白串下回溯为 O(n²)（ReDoS）。(\S.*)$ 让值必须以
    # 非空白开头，与 [ \t]* 无字符类重叠，锚定行尾线性匹配；尾部空白交给 .strip()。
    id_match = re.search(r"(?m)^- Task ID:[ \t]*(\S.*)$", text)
    if id_match:
        task_id = id_match.group(1).strip()
    title_match = re.search(r"(?m)^- Title:[ \t]*(\S.*)$", text)
    if title_match:
        task_title = title_match.group(1).strip()

    if task_id == "P1-fix-divide-by-zero":
        builtin = "divide"
    elif task_id == "P2-add-subtract":
        builtin = "subtract"
    elif task_id:
        builtin = "guest"
    else:
        builtin = "subtract" if "subtract" in lowered else "divide"
    step = _tool_count(messages)

    if builtin == "guest":
        safe_title = (task_title or task_id or "custom task").replace(chr(10), " ")[:200]
        safe_id = (task_id or "custom-task")[:80]
        note = (
            "# Orcsy demo mock task record\n\n"
            f"- Task ID: {safe_id}\n"
            f"- Title: {safe_title}\n\n"
            "This public demo uses a deterministic mock model. It records the\n"
            "visitor-created task and demonstrates the Orcsy workflow without\n"
            "calling a real LLM or implementing arbitrary requirements.\n"
        )
        if step == 0:
            return _chat_response(model, tool_calls=[
                _tool_call("demo-guest-note", "write_file",
                           {"path": "DEMO_NOTE.md", "content": note}),
            ])
        if step == 1:
            return _chat_response(model, tool_calls=[
                _tool_call("demo-guest-tests", "run_command",
                           {"command": ["python", "-m", "unittest", "-q"]}),
            ])
        return _chat_response(model, tool_calls=[
            _tool_call("demo-guest-finish", "finish", {
                "action": "completed",
                "summary": f"演示模式（Mock LLM）：已为任务「{safe_title}」生成 DEMO_NOTE.md 记录；"
                           "不会执行真实开发需求。",
                "files_changed": ["DEMO_NOTE.md"],
                "commit_message": "docs: record demo task request",
                "notes": "Created by the public Orcsy demo mock model.",
            }),
        ])

    subtract_task = builtin == "subtract"
    if subtract_task:
        writes = [
            ("demo-write-calc", "calc.py", CALC_WITH_SUBTRACT),
            ("demo-write-test", "test_calc.py", TEST_WITH_SUBTRACT),
        ]
        finish_args = {
            "action": "completed",
            "summary": "新增 subtract 函数，并补充正数/负数结果的单元测试。",
            "files_changed": ["calc.py", "test_calc.py"],
            "commit_message": "feat: add subtract helper with tests",
            "notes": "",
        }
    else:
        writes = [
            ("demo-write-calc", "calc.py", CALC_DIVIDE_FIXED),
            ("demo-write-test", "test_calc.py", TEST_DIVIDE_FIXED),
        ]
        finish_args = {
            "action": "completed",
            "summary": "修复 divide(1, 0) 直接抛 ZeroDivisionError 的问题，并补充单元测试。",
            "files_changed": ["calc.py", "test_calc.py"],
            "commit_message": "fix: raise ValueError on division by zero",
            "notes": "",
        }

    if step < len(writes):
        call_id, path, content = writes[step]
        return _chat_response(model, tool_calls=[
            _tool_call(call_id, "write_file", {"path": path, "content": content}),
        ])
    if step == len(writes):
        return _chat_response(model, tool_calls=[
            _tool_call("demo-run-tests", "run_command",
                       {"command": ["python", "-m", "unittest", "-q"]}),
        ])
    return _chat_response(model, tool_calls=[
        _tool_call("demo-finish", "finish", finish_args),
    ])


class Handler(BaseHTTPRequestHandler):
    server_version = "OrcsyDemoMock/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0].rstrip("/")
        if path.endswith("/models"):
            now = int(time.time())
            data = [
                {
                    "id": model,
                    "object": "model",
                    "created": now,
                    "owned_by": "orcsy-demo",
                    "context_window": 131072,
                    "max_output_tokens": 8192,
                }
                for model in MODELS
            ]
            return self._send(200, {"object": "list", "data": data})
        if path == "/health":
            return self._send(200, {"ok": True})
        return self._send(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if not self.path.split("?", 1)[0].endswith("/chat/completions"):
            return self._send(404, {"error": "not found"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            if len(raw) > 4 * 1024 * 1024:
                return self._send(413, {"error": "payload too large"})
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._send(400, {"error": "bad json"})
        if not isinstance(payload, dict):
            return self._send(400, {"error": "bad payload"})
        if DELAY > 0:
            time.sleep(DELAY)
        return self._send(200, _next_reply(payload))


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    server.daemon_threads = True
    print(f"Orcsy demo mock LLM listening on {HOST}:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
