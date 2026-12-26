"""LLM 上下文裁剪与文本工具协议辅助（从 orcsy/llm.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

import json
import re

# 早期工具结果被裁剪后的占位文本
_TRIM_PLACEHOLDER = "(earlier tool result omitted)"
# 滚动压缩参数：最近 N 条消息保持原文；其前的长工具结果占位化
_KEEP_RECENT_MSGS = 30
_TOOL_KEEP_CHARS = 2500
# 历史估算 token 软预算：超过即压缩旧工具结果（与模型窗口无关的常驻成本控制）
_SOFT_BUDGET_TOKENS = 64000
# 摘要式压缩（Phase 2）：裁剪前先把待裁结果浓缩成要点，避免硬丢弃导致失忆
_SUMMARY_ITEM_CHARS = 4000
_SUMMARY_INPUT_CHARS = 24000
_SUMMARY_MAX_TOKENS = 500
_SUMMARY_MARK = "[Context compaction summary]"
# Deterministic fallback parameters when summarization fails
_FALLBACK_ITEMS = 12
_FALLBACK_ITEM_CHARS = 120
_TEXT_TOOL_RESULT_PREFIX = "[Tool result "
def _est_tokens(text: str) -> int:
    """粗估 token 数：ASCII ≈ 4 字符/token，非 ASCII ≈ 0.7 token/字符（旧 len//2 对中文低估一倍）。"""
    if not text:
        return 0
    non_ascii = 0
    for ch in text:
        if ord(ch) >= 128:
            non_ascii += 1
    ascii_n = len(text) - non_ascii
    return max(1, ascii_n // 4 + int(non_ascii * 0.7))
def _est_tokens_msg(m: dict) -> int:
    """粗估一条消息的 token 数（含 JSON 结构与字段名开销）。"""
    try:
        return _est_tokens(json.dumps(m, ensure_ascii=False))
    except (TypeError, ValueError):
        return 1
def _is_tool_result_msg(m: dict) -> bool:
    """判断消息是否为可裁剪的工具结果（含文本协议下以 user 承载的形态）。"""
    role = m.get("role")
    if role == "tool":
        return True
    if role == "user":
        return str(m.get("content") or "").startswith(_TEXT_TOOL_RESULT_PREFIX)
    return False
def _is_placeholder(content: str) -> bool:
    return content == _TRIM_PLACEHOLDER or content.endswith("omitted)")
# 思考内容写入运行日志的单轮上限：思考动辄数千字，不截断会把日志尾
# （看板只读文件尾部）刷满，反而看不见执行主线
_THINKING_LOG_CHARS = 6000
def _clip_thinking(text: str) -> str:
    if len(text) <= _THINKING_LOG_CHARS:
        return text
    return text[:_THINKING_LOG_CHARS] + f"\n…（思考内容超过 {_THINKING_LOG_CHARS} 字，已截断）"
# ---- 文本工具协议（tool_protocol="text"）----
# 服务端不支持原生 function calling 时的兜底：请求不带 tools，工具清单写进
# system 指令，模型在正文用标记块输出 JSON 调用，客户端解析后走与原生完全
# 相同的分发/护栏/finish 路径。标记用 <<TOOL_CALLS>>/<<END>> 而非 ``` 围栏：
# write_file 参数常携带 markdown 代码，围栏会提前闭合截断 JSON。
_TEXT_PROTO_MARKER = "Tool Calling Protocol (text mode)"
_TEXT_OPEN, _TEXT_CLOSE = "<<TOOL_CALLS>>", "<<END>>"
_TEXT_THINK_RE = re.compile(r"<think>[\s\S]*?</think>")
def _text_protocol_block(tools_json: str) -> str:
    return (
        f"## {_TEXT_PROTO_MARKER}\n"
        "This model service does not support native function calling; use the text tool protocol instead:\n"
        "1. Available tool definitions (JSON Schema):\n" + tools_json + "\n"
        "2. To call tools, output at the end of your reply:\n"
        f"{_TEXT_OPEN}\n"
        '[{"tool": "tool_name", "args": {argument_object}}]\n'
        f"{_TEXT_CLOSE}\n"
        "- Multiple calls in the array execute in order; a single call may also be an object {\"tool\": ..., \"args\": ...}\n"
        "- Do not output any other JSON outside the marker block; brief prose before the block is allowed\n"
        "- The marker block MUST be in the reply body -- never inside thinking/reasoning (it will be stripped)\n"
        "- Tool results are returned as user messages starting with \"[Tool result call_N]\"\n"
        "- You MUST call finish when done or blocked (action=completed/blocked, summary, files_changed);"
        " never replace finish with plain text\n"
        "- JSON inside the block is standard JSON: newlines in strings are \\n (single backslash),"
        " not \\\\n double-escaped\n"
    )
def _repair_double_escaped(args: dict) -> dict:
    """修复弱模型在文本协议 JSON 里的双重转义（\\n 写成字面反斜杠 n）。

    启发式（保守）：字符串值完全不含真实换行、且字面 \\n 出现 ≥2 次
    才整体还原 \\n/\\t——真实换行与字面序列并存的输出不动（无法可靠
    区分作者意图），native 协议不受影响。
    """
    for key, value in args.items():
        if not isinstance(value, str):
            continue
        if "\n" in value or value.count("\\n") < 2:
            continue
        args[key] = (value.replace("\\n", "\n")
                          .replace("\\t", "\t"))
    return args


__all__ = [
    "_TRIM_PLACEHOLDER",
    "_KEEP_RECENT_MSGS",
    "_TOOL_KEEP_CHARS",
    "_SOFT_BUDGET_TOKENS",
    "_SUMMARY_ITEM_CHARS",
    "_SUMMARY_INPUT_CHARS",
    "_SUMMARY_MAX_TOKENS",
    "_SUMMARY_MARK",
    "_FALLBACK_ITEMS",
    "_FALLBACK_ITEM_CHARS",
    "_TEXT_TOOL_RESULT_PREFIX",
    "_est_tokens",
    "_est_tokens_msg",
    "_is_tool_result_msg",
    "_is_placeholder",
    "_THINKING_LOG_CHARS",
    "_clip_thinking",
    "_TEXT_PROTO_MARKER",
    "_TEXT_OPEN",
    "_TEXT_CLOSE",
    "_TEXT_THINK_RE",
    "_text_protocol_block",
    "_repair_double_escaped",
]
