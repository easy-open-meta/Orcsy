"""批次共享剪贴板工具（Phase 1）：session_share / session_read。

只暴露轻量键值，不含批次生命周期逻辑（见 `orcsy/session_bus.py`）。
工具上下文未注入 `session_bus`（单元测试直构/无批次）时返回明确错误，
不抛异常打断 Agent 循环。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from orcsy.runtime.logging_setup import get_logger

if TYPE_CHECKING:
    from orcsy.tools import ToolContext

log = get_logger("tools.session")


def _bus(ctx: object):
    bus = getattr(ctx, "session_bus", None)
    if bus is None:
        return None
    return bus


def tool_session_share(ctx: ToolContext, args: dict) -> str:
    """把一个非代码运行态值写入当前需求批次的临时共享剪贴板。"""
    bus = _bus(ctx)
    if bus is None:
        return ("错误：当前任务没有批次共享上下文（未注入 session_bus），"
                "无法共享；请直接用任务描述或上游交付摘要传递信息")
    key = str(args.get("key") or "")
    value = args.get("value")
    try:
        r = bus.share(key, value)
    except ValueError as e:
        return f"错误：{e}"
    except Exception as e:  # noqa: BLE001 — 状态盘异常不拖垮任务
        log.warning("写入批次共享剪贴板失败：%s", e, exc_info=True)
        return f"错误：写入批次共享失败：{e}"
    return (
        f"已共享 {r['key']}（批次 {bus.batch_id}，当前 {r['count']} 项）。"
        "同批次的下游任务（如 QA 联调）可用 session_read 直接读取；"
        "需求验收归档或终止后会自动清除。"
    )


def tool_session_read(ctx: ToolContext, args: dict) -> str:
    """读取当前需求批次共享剪贴板中的一个键；key 留空时列出可用键。"""
    bus = _bus(ctx)
    if bus is None:
        return "错误：当前任务没有批次共享上下文（未注入 session_bus），无法读取"
    key = str(args.get("key") or "").strip()
    try:
        if not key:
            keys = bus.keys()
            if not keys:
                return f"批次 {bus.batch_id} 的共享剪贴板为空（尚无 session_share 记录）"
            lines = [
                f"- {k['key']}（{k['chars']} 字符，{k['updated_by'] or 'agent'} 于 "
                f"{k['updated_at'] or '?'} 写入）"
                for k in keys
            ]
            return (f"批次 {bus.batch_id} 当前有 {len(keys)} 个共享键：\n"
                    + "\n".join(lines)
                    + "\n\n用 session_read(key=...) 读取具体值。")
        value = bus.read(key)
        if value is None:
            keys = bus.keys()
            avail = "、".join(k["key"] for k in keys) or "（无）"
            return f"错误：批次 {bus.batch_id} 中没有键 {key!r}。当前可用键：{avail}"
        return value
    except ValueError as e:
        return f"错误：{e}"
    except Exception as e:  # noqa: BLE001
        log.warning("读取批次共享剪贴板失败：%s", e, exc_info=True)
        return f"错误：读取批次共享失败：{e}"


SESSION_TOOLS: dict[str, tuple[str, dict, object]] = {
    "session_share": (
        "Write temporary runtime state (local service ports, test accounts, dynamic JWTs, temporary DSNs, etc.)"
        " into this requirement batch's shared clipboard for downstream roles (e.g. QA integration)."
        " Store only non-code temporary state; do not store long-lived secrets or large text. Cleared automatically after acceptance/termination.",
        {
            "type": "object",
            "properties": {
                "key": {
                    "type": "string",
                    "description": "Key (1-64 letters/digits/underscore/dot/hyphen), e.g. backend_port, qa_token",
                },
                "value": {
                    "type": "string",
                    "description": "Value to share (<=8000 chars), e.g. http://127.0.0.1:5173, login test account",
                },
            },
            "required": ["key", "value"],
        },
        tool_session_share,
    ),
    "session_read": (
        "Read this requirement batch's shared clipboard: with key returns the value; empty key lists"
        " shared keys in this batch (without sensitive values). Used by QA to get ports/test credentials from upstream.",
        {
            "type": "object",
            "properties": {
                "key": {
                    "type": "string",
                    "description": "Key to read; empty lists all available keys",
                },
            },
        },
        tool_session_read,
    ),
}

__all__ = ["SESSION_TOOLS", "tool_session_read", "tool_session_share"]
