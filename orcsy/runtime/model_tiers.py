"""Model reasoning tier capability discovery from vendor-reported metadata.

Only models whose ``/models`` metadata explicitly reports reasoning levels get
a tier selector (and a non-empty ``reasoning_effort`` in config).  We do not
guess capability from model-name families: OpenAI-compatible gateways differ
widely, and sending an unknown field to a strict vendor can break requests.

Supported metadata shapes (normalized to the same capability descriptor):
- Magpie / OpenRouter-like: ``reasoning_levels`` and/or
  ``supported_reasoning_levels`` (``[{"effort": "high"}, ...]``), optionally
  nested under ``capabilities`` / ``features`` / ``model_capabilities``.
- Other providers that report ``reasoning_efforts``.

The request side maps a configured level to the provider's own wire field:
- OpenAI-compatible: ``reasoning_effort`` (string level)
- Anthropic: extended-thinking budget fraction (requires thinking enabled)
"""

from __future__ import annotations

import re
from collections.abc import Sequence

# Known vendor level names in rough display order.  Validation is a safe-token
# check (not a fixed allow-list) so newly reported vendor levels still save.
REASONING_EFFORT_VALUES = (
    "none", "off", "disabled", "auto", "minimal",
    "low", "medium", "high", "xhigh", "max", "ultra", "persistent",
)
_LEVEL_TOKEN_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,31}$")
ANTHROPIC_BUDGET_FRACTIONS = {
    "minimal": 0.1,
    "low": 0.25,
    "medium": 0.5,
    "high": 0.75,
    "xhigh": 0.85,
    "max": 0.9,
    "ultra": 0.95,
    "persistent": 0.95,
}
_UNSUPPORTED = {
    "supported": False,
    "param": "",
    "values": [],
    "needs_thinking": False,
    "source": "",
}


def normalize_reasoning_effort(value: object,
                               *, context: str = "llm") -> str:
    """Normalize/validate a reasoning_effort value; empty string = not set."""
    text = str(value or "").strip().lower()
    if not text:
        return ""
    if not _LEVEL_TOKEN_RE.fullmatch(text):
        raise ValueError(
            f"{context}.reasoning_effort 只能是厂商回报的档位名称"
            f"（小写字母开头，最多 32 字符的字母/数字/._-）或留空"
            f"（当前：{value}）")
    return text


def capability_key(provider: str, base_url: str, model: str) -> str:
    """Normalize a provider/base_url/model triple into a stable cache key."""
    prov = str(provider or "openai").strip().lower() or "openai"
    base = str(base_url or "").strip().rstrip("/").lower()
    mid = str(model or "").strip().lower()
    return f"{prov}|{base}|{mid}"


def _level_name(item: object) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        for key in ("effort", "value", "name", "id"):
            value = item.get(key)
            if isinstance(value, str):
                return value
    return ""


def _collect_levels(raw: object, out: list[str], seen: set[str]) -> None:
    items: Sequence[object]
    if isinstance(raw, str):
        items = raw.replace(";", ",").split(",")
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        return
    for item in items:
        level = _level_name(item).strip().lower()
        if not level or level in seen or not _LEVEL_TOKEN_RE.fullmatch(level):
            continue
        seen.add(level)
        out.append(level)


def extract_reasoning_levels(metadata: object) -> list[str]:
    """Extract vendor-reported reasoning levels, preserving vendor order."""
    if not isinstance(metadata, dict):
        return []
    out: list[str] = []
    seen: set[str] = set()
    containers: list[dict] = [metadata]
    for key in ("capabilities", "features", "model_capabilities"):
        nested = metadata.get(key)
        if isinstance(nested, dict):
            containers.append(nested)
    for container in containers:
        for key in ("reasoning_levels", "supported_reasoning_levels",
                    "reasoning_efforts"):
            if key in container:
                _collect_levels(container.get(key), out, seen)
    return out


def reasoning_tier_capability(provider: str, model: str,
                              metadata: object = None) -> dict:
    """Describe tier support strictly from vendor-reported metadata.

    No vendor metadata / no explicit levels -> unsupported (selector hidden).
    """
    prov = str(provider or "openai").strip().lower()
    mid = str(model or "").strip()
    if not mid or not isinstance(metadata, dict):
        return dict(_UNSUPPORTED)
    levels = extract_reasoning_levels(metadata)
    if not levels:
        return dict(_UNSUPPORTED)
    if prov == "anthropic":
        param = "thinking.budget_tokens"
        needs_thinking = True
    else:
        param = "reasoning_effort"
        needs_thinking = False
    return {
        "supported": True,
        "param": param,
        "values": levels,
        "needs_thinking": needs_thinking,
        "source": "vendor",
    }


def anthropic_thinking_budget(max_tokens: int,
                              reasoning_effort: str = "") -> int:
    """Compute an Anthropic thinking budget from the tier fraction."""
    tier = str(reasoning_effort or "").strip().lower()
    fraction = ANTHROPIC_BUDGET_FRACTIONS.get(tier, 0.5)
    budget = max(1024, int(int(max_tokens) * fraction))
    return min(budget, max(1024, int(max_tokens) - 1))


__all__ = [
    "ANTHROPIC_BUDGET_FRACTIONS",
    "REASONING_EFFORT_VALUES",
    "anthropic_thinking_budget",
    "capability_key",
    "extract_reasoning_levels",
    "normalize_reasoning_effort",
    "reasoning_tier_capability",
]
