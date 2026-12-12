#!/usr/bin/env python3
"""Claude Code ↔ Orcsy Harness 协议桥（M3 真机验证用，非最终产品 adapter）。

Orcsy 通用 Harness 的终结事件协议是：
    {"type":"result","status":"completed|blocked|error|cancelled","summary":"...","usage":{...}}
Claude Code 的 `-p --output-format json` 返回：
    {"type":"result","subtype":"success","is_error":false,"result":"...","usage":{...}}

本脚本读取 stdin 的 Orcsy 提示词，以 `claude -p --output-format json` 非交互执行，
把结果映射成 Orcsy 协议后输出恰好一行 JSON（stdout）。Claude 的 stderr 原样转发到
stderr，供 Orcsy 写入 diagnostics。

用法（Harness spec 的 args）：
    --claude <claude.exe 绝对路径>
    [--model <model-id>] [--permission-mode acceptEdits|default|plan|bypassPermissions]
    [--allowed-tools <规则>]... [--claude-arg <额外参数>]..

`--allowed-tools` 会原样传给 Claude Code 的 `--allowedTools`，用于在 acceptEdits 之外
放行命令执行（可重复），例如：
    --allowed-tools "Bash(python:*)" --allowed-tools "Bash(npm:*)"
需要完全自主时可显式使用 --permission-mode bypassPermissions（高风险，仅限可信本机 CLI）。

安全边界：本脚本只负责协议转换；外部 CLI 不在 Orcsy 的 OS 沙箱内，仅用于本机可信
CLI。文件改动的真值仍由 Orcsy 在任务 worktree 内重新计算。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from ._common import clean_agent_text, stderr_tail


def _emit(payload: dict) -> None:
    # 显式 UTF-8 字节输出：frozen（orcsy-web.exe）子进程的 stdout 可能是控制台
    # 代码页（cp936），Orcsy 父进程按 UTF-8 读取，必须绕开文本层编码。
    data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is not None:
        buffer.write(data)
        buffer.flush()
    else:  # pragma: no cover — 极少见（stdout 被替换成无 buffer 的对象）
        sys.stdout.write(data.decode("utf-8"))
        sys.stdout.flush()


def _fail(summary: str) -> int:
    _emit({"type": "result", "status": "error", "summary": summary})
    return 0


def _read_prompt() -> str:
    # 与 _emit 对称：frozen 下 stdin 的文本层可能是控制台代码页，直接按 UTF-8
    # 读原始字节，保证中文任务正文不被错误解码。
    buffer = getattr(sys.stdin, "buffer", None)
    if buffer is not None:
        return buffer.read().decode("utf-8", errors="replace")
    return sys.stdin.read()


def interpret_result(result: dict, exit_code: int | None) -> tuple[str, str, dict]:
    """把 Claude Code 的 result 事件映射为 (status, summary, usage)。"""
    usage_raw = result.get("usage") if isinstance(result.get("usage"), dict) else {}
    prompt_tokens = (int(usage_raw.get("input_tokens") or 0)
                     + int(usage_raw.get("cache_read_input_tokens") or 0)
                     + int(usage_raw.get("cache_creation_input_tokens") or 0))
    completion_tokens = int(usage_raw.get("output_tokens") or 0)

    subtype = str(result.get("subtype") or "")
    is_error = bool(result.get("is_error"))
    if exit_code not in (0, None):
        status = "error"
    elif is_error:
        status = "error"
    elif subtype == "success":
        status = "completed"
    elif subtype == "error_max_turns":
        status = "blocked"
    else:
        status = "error"
    summary = clean_agent_text(str(result.get("result") or subtype or "Claude Code 无结果摘要"))
    if status != "completed" and subtype:
        summary = f"{summary}（subtype={subtype}）"
    return status, summary[:4000], {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Claude Code → Orcsy harness adapter")
    parser.add_argument("--claude", required=True,
                        help="claude 可执行文件绝对路径（bin/claude.exe）")
    parser.add_argument("--model", default="", help="可选：显式模型 id")
    parser.add_argument("--permission-mode", default="acceptEdits",
                        help="Claude Code 权限模式（默认 acceptEdits）")
    parser.add_argument("--allowed-tools", action="append", default=[],
                        help="可选：放行的工具规则（可重复，如 Bash(python:*)）")
    parser.add_argument("--claude-home", default="",
                        help="可选：覆盖子进程 CLAUDE_CONFIG_DIR（隔离凭据目录）")
    parser.add_argument("--claude-arg", action="append", default=[],
                        help="可选：追加给 claude 的参数（可重复；值以 -- 开头时用 --claude-arg=值）")
    args = parser.parse_args(argv)

    claude = Path(args.claude)
    if not claude.is_file():
        return _fail(f"claude 可执行文件不存在：{claude}")
    prompt = _read_prompt()
    if not prompt.strip():
        return _fail("提示词为空，未启动 Claude Code")

    cmd = [str(claude), "-p", "--output-format", "json",
           "--permission-mode", args.permission_mode]
    if args.model:
        cmd.extend(["--model", args.model])
    for tool in args.allowed_tools:
        cmd.extend(["--allowedTools", tool])
    cmd.extend(args.claude_arg)

    try:
        env = dict(os.environ)
        if args.claude_home:
            env["CLAUDE_CONFIG_DIR"] = args.claude_home
        proc = subprocess.run(
            cmd, input=prompt, text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=os.getcwd(), env=env, check=False,
        )
    except OSError as e:
        return _fail(f"启动 Claude Code 失败：{e}")
    if proc.stderr:
        err = proc.stderr.encode("utf-8", errors="replace")
        err_buffer = getattr(sys.stderr, "buffer", None)
        if err_buffer is not None:
            err_buffer.write(err)
            err_buffer.flush()
        else:  # pragma: no cover
            sys.stderr.write(proc.stderr)
            sys.stderr.flush()

    result: dict | None = None
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except ValueError:
            sys.stderr.write("[adapter] 忽略非 JSON 输出行\n")
            continue
        if isinstance(data, dict) and data.get("type") == "result":
            result = data
    if result is None:
        tail = stderr_tail(proc.stderr or "")
        return _fail("Claude Code 未返回 result 事件"
                     + (f"（退出码 {proc.returncode}）" if proc.returncode else "")
                     + (f"：{tail}" if tail else ""))

    status, summary, usage = interpret_result(result, proc.returncode)
    _emit({
        "type": "result",
        "status": status,
        "summary": summary,
        "usage": usage,
    })
    return 0


if __name__ == "__main__":
    sys.exit(main())
