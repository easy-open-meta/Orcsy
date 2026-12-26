#!/usr/bin/env python3
"""Codex CLI ↔ Orcsy Harness 协议桥（M3 第二个具名 adapter）。

Codex `exec --json` 输出 v2 事件流（thread/turn/item），与 Orcsy 通用 Harness 的
单条终结事件协议不同。本模块读取 stdin 的 Orcsy 提示词，非交互执行 Codex，
把结果映射为：
    {"type":"result","status":"completed|blocked|error|cancelled","summary":"...","usage":{...}}

用法（Harness spec 的 args）：
    --codex <codex.exe 绝对路径>
    [--mode approve-for-me|workspace-write|danger-full-access|bypass]
    [--model <model-id>] [--profile <name>] [--codex-home <dir>]
    [--codex-arg <额外参数>]...

安全边界：外部 CLI 不在 Orcsy 的 OS 沙箱内。默认 `--approve-for-me`（workspace-write
+ 自动审批）；需要完全自主时才显式使用 danger-full-access/bypass（仅限可信本机 CLI）。
Orcsy 仍会重算 diff、安全扫描并决定能否合入。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from ._common import clean_agent_text
from ._common import stderr_tail as _stderr_tail

_MODE_FLAGS = {
    "approve-for-me": ["--approve-for-me"],
    "workspace-write": ["--sandbox", "workspace-write"],
    "danger-full-access": ["--sandbox", "danger-full-access"],
    "bypass": ["--dangerously-bypass-approvals-and-sandbox"],
}


def _emit(payload: dict) -> None:
    # frozen 下 stdout 可能是控制台代码页；显式 UTF-8 字节输出
    data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is not None:
        buffer.write(data)
        buffer.flush()
    else:  # pragma: no cover
        sys.stdout.write(data.decode("utf-8"))
        sys.stdout.flush()


def _read_prompt() -> str:
    buffer = getattr(sys.stdin, "buffer", None)
    if buffer is not None:
        return buffer.read().decode("utf-8", errors="replace")
    return sys.stdin.read()


def _fail(summary: str) -> int:
    _emit({"type": "result", "status": "error", "summary": summary})
    return 0


def _error_text(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("message", "error", "detail"):
            text = value.get(key)
            if isinstance(text, str) and text.strip():
                return text
    return ""


def interpret_events(events: list[dict], exit_code: int | None,
                     stderr_tail: str = "") -> tuple[str, str, dict, list[str]]:
    """把 Codex v2 事件流收敛为 (status, summary, usage, diagnostics)。

    `stderr_tail` 用于 CLI 只往 stderr 报错、没有结构化事件时回填可读原因
    （例如登录过期、网络不可达），避免摘要只剩一个退出码。
    """
    agent_messages: list[str] = []
    diagnostics: list[str] = []
    turn_completed = False
    turn_failed = False
    failure = ""
    usage: dict = {}
    for event in events:
        if not isinstance(event, dict):
            continue
        kind = str(event.get("type") or "")
        if kind == "item.completed":
            item = event.get("item") if isinstance(event.get("item"), dict) else {}
            item_type = str(item.get("type") or "")
            if item_type == "agent_message":
                text = clean_agent_text(str(item.get("text") or ""))
                if text:
                    agent_messages.append(text)
            elif item_type == "error":
                msg = _error_text(item)
                if msg:
                    diagnostics.append(msg)
        elif kind == "turn.completed":
            turn_completed = True
            raw = event.get("usage") if isinstance(event.get("usage"), dict) else {}
            for src, dst in (("input_tokens", "prompt_tokens"),
                             ("output_tokens", "completion_tokens")):
                value = raw.get(src)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    usage[dst] = value
        elif kind == "turn.failed":
            turn_failed = True
            failure = _error_text(event.get("error")) or _error_text(event) or "Codex turn failed"
        elif kind == "error":
            msg = _error_text(event)
            if msg:
                diagnostics.append(msg)

    tail = clean_agent_text(_stderr_tail(stderr_tail))
    summary = agent_messages[-1] if agent_messages else ""
    if turn_failed:
        return "error", (failure or summary or tail or "Codex 执行失败")[:4000], usage, diagnostics
    if turn_completed and exit_code in (0, None):
        return "completed", (summary or "Codex 已完成（无最终消息）")[:4000], usage, diagnostics
    if exit_code not in (0, None):
        reason = summary or (diagnostics[-1] if diagnostics else "") or tail
        return "error", (f"Codex 退出码 {exit_code}" + (f"：{reason}" if reason else ""))[:4000], usage, diagnostics
    reason = summary or (diagnostics[-1] if diagnostics else "") or tail
    return "error", (reason or "Codex 未返回 turn.completed")[:4000], usage, diagnostics


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Codex CLI → Orcsy harness adapter")
    parser.add_argument("--codex", required=True,
                        help="codex 可执行文件绝对路径（原生 exe）")
    parser.add_argument("--mode", default="approve-for-me", choices=sorted(_MODE_FLAGS),
                        help="执行模式（默认 approve-for-me = workspace-write + 自动审批）")
    parser.add_argument("--model", default="", help="可选：显式模型 id")
    parser.add_argument("--profile", default="", help="可选：Codex config profile")
    parser.add_argument("--codex-home", default="",
                        help="可选：覆盖子进程 CODEX_HOME")
    parser.add_argument("--codex-arg", action="append", default=[],
                        help="可选：追加给 codex exec 的参数（可重复；值以 -- 开头时用 --codex-arg=值）")
    args = parser.parse_args(argv)

    codex = Path(args.codex)
    if not codex.is_file():
        return _fail(f"codex 可执行文件不存在：{codex}")
    prompt = _read_prompt()
    if not prompt.strip():
        return _fail("提示词为空，未启动 Codex")

    cmd = [str(codex), "exec", "--json"]
    if args.model:
        cmd += ["--model", args.model]
    if args.profile:
        cmd += ["--profile", args.profile]
    cmd += _MODE_FLAGS[args.mode]
    cmd += args.codex_arg
    cmd.append("-")
    env = dict(os.environ)
    if args.codex_home:
        env["CODEX_HOME"] = args.codex_home
    try:
        proc = subprocess.run(
            cmd, input=prompt, text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=os.getcwd(), env=env, check=False,
        )
    except OSError as e:
        return _fail(f"启动 Codex 失败：{e}")
    if proc.stderr:
        err = proc.stderr.encode("utf-8", errors="replace")
        err_buffer = getattr(sys.stderr, "buffer", None)
        if err_buffer is not None:
            err_buffer.write(err)
            err_buffer.flush()
        else:  # pragma: no cover
            sys.stderr.write(proc.stderr)
            sys.stderr.flush()

    events: list[dict] = []
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict):
            events.append(data)
    status, summary, usage, diagnostics = interpret_events(
        events, proc.returncode, stderr_tail=(proc.stderr or ""))
    _emit({"type": "result", "status": status, "summary": summary, "usage": usage})
    return 0


if __name__ == "__main__":
    sys.exit(main())
