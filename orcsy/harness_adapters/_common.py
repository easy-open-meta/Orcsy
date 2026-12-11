"""外部 CLI adapter 的共用文本工具。"""

from __future__ import annotations

import json


def clean_agent_text(text: str) -> str:
    """提取人类可读摘要。

    通用 Harness 提示词会要求 CLI 输出 Orcsy 的 JSON 终结事件；被 adapter 包装的
    CLI 可能照抄这一行并作为最终消息。这里识别并以其中的 summary 字段代替原样文本。
    """
    stripped = str(text or "").strip()
    if not stripped:
        return ""
    candidates = [stripped]
    for line in reversed(stripped.splitlines()):
        line = line.strip().strip("`").strip()
        if line.startswith("{") and line.endswith("}"):
            candidates.append(line)
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("type") == "result":
            summary = data.get("summary")
            if isinstance(summary, str) and summary.strip():
                return summary.strip()
    return stripped


__all__ = ["clean_agent_text"]
