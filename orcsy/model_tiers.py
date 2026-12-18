"""Model reasoning tiers (reasoning_effort) and vendor payload mappings.

Only vendors/models that actually expose a tier control get a non-empty
``reasoning_effort`` in the config:

- OpenAI-compatible reasoning models (gpt-5 / o1 / o3 / o4 families): mapped to
  the standard ``reasoning_effort`` request field (low / medium / high).
- Anthropic (Claude family): mapped to the extended-thinking budget fraction
  (low=25%, medium=50%, high=75% of max_tokens) when ``enable_thinking`` is on.

Other models keep the field empty and can still use ``extra_body`` to pass any
vendor-specific parameter explicitly.
"""

from __future__ import annotations

import re

REASONING_EFFORT_VALUES = ("low", "medium", "high")
ANTHROPIC_BUDGET_FRACTIONS = {
    "low": 0.25,
    "medium": 0.5,
    "high": 0.75,
}
_OPENAI_REASONING_RE = re.compile(
    r"(?:^|[/:_-])(?:gpt-5|o[134])(?:$|[-_.:])", re.I)


def normalize_reasoning_effort(value: object,
                               *, context: str = "llm") -> str:
    """Normalize/validate a reasoning_effort value; empty string = not set."""
    text = str(value or "").strip().lower()
    if text and text not in REASONING_EFFORT_VALUES:
        raise ValueError(
            f"{context}.reasoning_effort 只能是 low / medium / high 或留空"
            f"（当前：{value}）")
    return text


def is_openai_reasoning_model(model: str) -> bool:
    """Whether the model id belongs to an OpenAI reasoning model family."""
    return bool(_OPENAI_REASONING_RE.search(str(model or "").strip()))


def reasoning_tier_capability(provider: str, model: str) -> dict:
    """Describe whether the provider/model supports a tier selector."""
    prov = str(provider or "").strip().lower()
    mid = str(model or "").strip()
    values = list(REASONING_EFFORT_VALUES)
    if prov == "openai" and is_openai_reasoning_model(mid):
        return {
            "supported": True,
            "param": "reasoning_effort",
            "values": values,
            "needs_thinking": False,
        }
    # Anthropic protocol exposes extended thinking; the tier is applied as a
    # thinking budget fraction (no unknown request fields are introduced).
    if prov == "anthropic" and mid:
        return {
            "supported": True,
            "param": "thinking.budget_tokens",
            "values": values,
            "needs_thinking": True,
        }
    return {
        "supported": False,
        "param": "",
        "values": [],
        "needs_thinking": False,
    }


def anthropic_thinking_budget(max_tokens: int,
                              reasoning_effort: str = "") -> int:
    """Compute an Anthropic thinking budget: 25/50/75% of max_tokens (min 1024)."""
    tier = str(reasoning_effort or "").strip().lower()
    fraction = ANTHROPIC_BUDGET_FRACTIONS.get(tier, 0.5)
    budget = max(1024, int(int(max_tokens) * fraction))
    return min(budget, max(1024, int(max_tokens) - 1))


__all__ = [
    "ANTHROPIC_BUDGET_FRACTIONS",
    "REASONING_EFFORT_VALUES",
    "anthropic_thinking_budget",
    "is_openai_reasoning_model",
    "normalize_reasoning_effort",
    "reasoning_tier_capability",
]
