"""Live agent activity registry (OBS-04).

Process-local projection of what agents are doing right now. It is deliberately
independent of RunLog / task files: RunLog stays the historical evidence chain,
while this registry is a bounded, in-memory live view for the dashboard.

Design rules:
- best effort: every public method swallows internal errors so instrumentation
  can never break task execution;
- thread safe: parallel projects, team waves and subagent threads update the
  same registry concurrently;
- bounded: per-agent recent steps are a ring (default 20), targets/summaries are
  redacted and truncated, snapshots cap agent count;
- privacy: never store full tool output or model reasoning; free text passes
  through RunLog's masking helper before entering the live snapshot.
"""

from __future__ import annotations

from orcsy.activity.format import _AGENT_KINDS as _AGENT_KINDS
from orcsy.activity.format import _BUILD_CMD_RE as _BUILD_CMD_RE
from orcsy.activity.format import _LINT_CMD_RE as _LINT_CMD_RE
from orcsy.activity.format import _STATUSES as _STATUSES
from orcsy.activity.format import _TEST_CMD_RE as _TEST_CMD_RE
from orcsy.activity.format import _TOOL_ACTIONS as _TOOL_ACTIONS
from orcsy.activity.format import MAX_AGENTS as MAX_AGENTS
from orcsy.activity.format import MAX_RECENT as MAX_RECENT
from orcsy.activity.format import MAX_STEPS as MAX_STEPS
from orcsy.activity.format import MAX_SUMMARY_CHARS as MAX_SUMMARY_CHARS
from orcsy.activity.format import MAX_TARGET_CHARS as MAX_TARGET_CHARS
from orcsy.activity.format import RECENT_TTL_SECONDS as RECENT_TTL_SECONDS
from orcsy.activity.format import _clean_path as _clean_path
from orcsy.activity.format import _command_text as _command_text
from orcsy.activity.format import _load_args as _load_args
from orcsy.activity.format import _mono as _mono
from orcsy.activity.format import _normalize_metrics as _normalize_metrics
from orcsy.activity.format import _now_iso as _now_iso
from orcsy.activity.format import _safe_text as _safe_text
from orcsy.activity.format import build_model_metrics as build_model_metrics
from orcsy.activity.format import classify_command as classify_command
from orcsy.activity.format import describe_activity as describe_activity
from orcsy.activity.format import describe_tool_activity as describe_tool_activity
from orcsy.activity.registry import _REGISTRY as _REGISTRY
from orcsy.activity.registry import ActivityHandle as ActivityHandle
from orcsy.activity.registry import ActivityRegistry as ActivityRegistry
from orcsy.activity.registry import get_activity_registry as get_activity_registry
from orcsy.activity.registry import reset_activity_registry as reset_activity_registry

__all__ = [
    "MAX_STEPS",
    "MAX_AGENTS",
    "MAX_TARGET_CHARS",
    "MAX_SUMMARY_CHARS",
    "MAX_RECENT",
    "RECENT_TTL_SECONDS",
    "build_model_metrics",
    "classify_command",
    "describe_activity",
    "describe_tool_activity",
    "ActivityRegistry",
    "ActivityHandle",
    "get_activity_registry",
    "reset_activity_registry",
]
