"""Agent 行动轨迹格式化与指标：模型吞吐/缓存命中、工具动作语义化、目标清理（从 orcsy/activity.py 拆出）。"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from typing import Any

MAX_STEPS = 20
MAX_AGENTS = 200
MAX_TARGET_CHARS = 120
MAX_SUMMARY_CHARS = 120
MAX_RECENT = 20
RECENT_TTL_SECONDS = 5.0
_AGENT_KINDS = ("task", "review", "subagent")
_STATUSES = ("running", "waiting_approval", "done", "blocked", "stopped", "error")
_TEST_CMD_RE = re.compile(
    r"(?:^|[\s;&|])(?:pytest|py\.test|python\d*(?:\.\d+)?\s+-m\s+(?:pytest|unittest)|"
    r"npm\s+(?:run\s+)?test|yarn\s+test|pnpm\s+(?:run\s+)?test|"
    r"go\s+test|cargo\s+test|dotnet\s+test|mvn\s+(?:-\S+\s+)*test|"
    r"gradle\w*\s+test|vitest|jest|playwright\s+test|ctest)",
    re.IGNORECASE)
_BUILD_CMD_RE = re.compile(
    r"(?:^|[\s;&|])(?:npm\s+run\s+build|npm\s+build|yarn\s+(?:run\s+)?build|"
    r"pnpm\s+(?:run\s+)?build|vite\s+build|tsc\b|cargo\s+build|go\s+build|"
    r"dotnet\s+build|mvn\s+(?:-\S+\s+)*(?:package|install|compile)|"
    r"gradle\w*\s+build|make\b|cmake\s+--build)",
    re.IGNORECASE)
_LINT_CMD_RE = re.compile(
    r"(?:^|[\s;&|])(?:ruff|mypy|eslint|prettier|flake8|black|pyright|"
    r"golangci-lint|tsc\s+--noEmit)",
    re.IGNORECASE)
_TOOL_ACTIONS: dict[str, tuple[str, str]] = {
    "read_file": ("read_file", "exploring"),
    "write_file": ("write_file", "editing"),
    "edit_file": ("edit_file", "editing"),
    "multi_edit": ("edit_file", "editing"),
    "delete_file": ("delete_file", "editing"),
    "move_file": ("move_file", "editing"),
    "list_dir": ("browse_dir", "exploring"),
    "find_files": ("find_files", "exploring"),
    "grep": ("search_code", "exploring"),
    "code_map": ("code_map", "exploring"),
    "read_skill": ("read_skill", "exploring"),
    "read_knowledge": ("read_knowledge", "exploring"),
    "run_command": ("run_command", "testing"),
    "create_tasks": ("plan_tasks", "planning"),
    "reassign_task": ("reassign_task", "planning"),
    "report_bug": ("report_bug", "planning"),
    "post_task_comment": ("post_task_comment", "planning"),
    "read_task_state": ("read_task_state", "exploring"),
    "finish": ("finish", "finishing"),
    "delegate_explore": ("delegate_explore", "exploring"),
    "session_share": ("session_bus", "planning"),
    "session_read": ("session_bus", "exploring"),
    "update_architecture": ("project_memory", "editing"),
    "update_project_notes": ("project_memory", "editing"),
    "speedtest_mirrors": ("speedtest_mirrors", "debugging"),
    "web_fetch": ("web_fetch", "exploring"),
    "http_request": ("http_request", "debugging"),
    "dev_server_start": ("dev_server", "debugging"),
    "dev_server_logs": ("dev_server", "debugging"),
    "dev_server_stop": ("dev_server", "debugging"),
}
for _name in (
    "browser_navigate", "browser_snapshot", "browser_click", "browser_type",
    "browser_wait", "browser_screenshot", "browser_console", "browser_network",
    "browser_eval", "browser_close",
):
    _TOOL_ACTIONS[_name] = ("browser_action", "debugging")
def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
def _mono() -> float:
    return time.monotonic()
def _safe_text(value: Any, limit: int = MAX_TARGET_CHARS) -> str:
    """Redact + truncate free text for live snapshots (best effort)."""
    raw = str(value or "").replace("\r", " ").replace("\n", " ").strip()
    if not raw:
        return ""
    try:
        from orcsy.runlog import redact_text
        out = redact_text(raw, limit)
    except Exception:  # noqa: BLE001 — redaction helper unavailable
        out = raw[:limit] + ("…" if len(raw) > limit else "")
    out = str(out or "").replace("\r", " ").replace("\n", " ").strip()
    return out[:limit] + ("…" if len(out) > limit else "")
def build_model_metrics(*, duration_ms: int, prompt_tokens: int,
                        completion_tokens: int, cached_tokens: int = 0,
                        cache_write_tokens: int = 0) -> dict[str, Any]:
    """Per-turn model throughput / cache metrics for the live activity view.

    tokens/s are average throughput over the whole model request (non-streaming
    client): ``tokens / elapsed_seconds``. Cache hit rate follows the existing
    usage/metrics convention: ``cached_tokens / prompt_tokens``.
    """
    def _int(v: Any) -> int:
        try:
            return max(0, int(v or 0))
        except (TypeError, ValueError):
            return 0

    dur = _int(duration_ms)
    pt = _int(prompt_tokens)
    ct = _int(completion_tokens)
    cached = _int(cached_tokens)
    cw = _int(cache_write_tokens)
    secs = dur / 1000.0
    return {
        "prompt_tokens": pt,
        "completion_tokens": ct,
        "cached_tokens": cached,
        "cache_write_tokens": cw,
        "duration_ms": dur,
        "input_tps": round(pt / secs, 2) if secs > 0 else 0.0,
        "output_tps": round(ct / secs, 2) if secs > 0 else 0.0,
        "cache_hit_rate": round(cached / pt, 4) if pt > 0 else 0.0,
    }
def _normalize_metrics(metrics: Any) -> dict[str, Any] | None:
    if not isinstance(metrics, dict):
        return None
    try:
        return build_model_metrics(
            duration_ms=metrics.get("duration_ms", 0),
            prompt_tokens=metrics.get("prompt_tokens", 0),
            completion_tokens=metrics.get("completion_tokens", 0),
            cached_tokens=metrics.get("cached_tokens", 0),
            cache_write_tokens=metrics.get("cache_write_tokens", 0),
        )
    except Exception:  # noqa: BLE001 — metrics are best-effort
        return None
def _load_args(args: Any) -> dict[str, Any]:
    if isinstance(args, dict):
        return args
    if isinstance(args, str):
        try:
            parsed = json.loads(args)
        except (ValueError, TypeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}
def _clean_path(value: Any) -> str:
    p = str(value or "").strip().replace("\\", "/")
    if not p:
        return ""
    for marker in ("/.worktree-arranger/", "/worktrees/", "/.worktrees/"):
        idx = p.find(marker)
        if idx >= 0:
            p = p[idx + len(marker):]
            break
    if p.startswith("./"):
        p = p[2:]
    return p
def _command_text(args: dict[str, Any]) -> str:
    cmd = args.get("command", args.get("cmd", ""))
    if isinstance(cmd, (list, tuple)):
        cmd = " ".join(str(x) for x in cmd)
    return str(cmd or "").strip().replace("\n", " ")
def classify_command(command: str) -> str:
    """Classify a run_command invocation into a semantic action key."""
    cmd = str(command or "")
    if _TEST_CMD_RE.search(cmd):
        return "run_test"
    if _BUILD_CMD_RE.search(cmd):
        return "run_build"
    if _LINT_CMD_RE.search(cmd):
        return "run_lint"
    return "run_command"
def describe_activity(tool_name: str, args: Any) -> tuple[str, str, str, str]:
    """Return ``(action_key, tool, target, phase)`` for live display.

    The dashboard maps ``action_key`` to localized labels; raw tool names are
    kept as fallback and for expanded technical detail.
    """
    tool = str(tool_name or "").strip()
    data = _load_args(args)
    action, phase = _TOOL_ACTIONS.get(tool, ("call_tool", "working"))
    target = ""

    if tool == "run_command":
        cmd = _command_text(data)
        action = classify_command(cmd)
        target = _safe_text(cmd, MAX_TARGET_CHARS)
    elif tool in ("read_file", "write_file", "edit_file", "multi_edit",
                  "delete_file"):
        target = _safe_text(_clean_path(data.get("path")), MAX_TARGET_CHARS)
        if tool == "multi_edit":
            edits = data.get("edits")
            if isinstance(edits, list) and edits and not target:
                target = _safe_text(_clean_path(edits[0].get("path")
                                                if isinstance(edits[0], dict) else ""))
        if tool == "edit_file" and data.get("path"):
            action = "edit_file"
    elif tool == "move_file":
        src = _clean_path(data.get("from", data.get("src", data.get("path"))))
        dst = _clean_path(data.get("to", data.get("dst")))
        target = _safe_text(f"{src} → {dst}" if src or dst else "", MAX_TARGET_CHARS)
    elif tool == "list_dir":
        target = _safe_text(_clean_path(data.get("path", ".")), MAX_TARGET_CHARS)
    elif tool == "find_files":
        pattern = data.get("pattern", "")
        base = _clean_path(data.get("path", ""))
        target = _safe_text(f"{pattern}（{base}）" if base else str(pattern))
    elif tool == "grep":
        pattern = data.get("pattern", "")
        base = _clean_path(data.get("path", ""))
        target = _safe_text(f"\"{pattern}\"（{base}）" if base else f"\"{pattern}\"")
    elif tool == "read_skill":
        target = _safe_text(data.get("name", ""), MAX_TARGET_CHARS)
    elif tool == "read_knowledge":
        target = _safe_text(data.get("id", ""), MAX_TARGET_CHARS)
    elif tool == "create_tasks":
        tasks = data.get("tasks")
        count = len(tasks) if isinstance(tasks, list) else 0
        target = _safe_text(f"{count} 个子任务" if count else "", MAX_TARGET_CHARS)
    elif tool == "reassign_task":
        target = _safe_text(data.get("assignee", ""), MAX_TARGET_CHARS)
    elif tool == "report_bug":
        target = _safe_text(str(data.get("severity") or "") + " " +
                            str(data.get("title") or ""), MAX_TARGET_CHARS)
    elif tool == "post_task_comment":
        target = _safe_text(str(data.get("body") or ""), MAX_TARGET_CHARS)
    elif tool == "finish":
        act = str(data.get("action") or "").strip()
        target = _safe_text(act, MAX_TARGET_CHARS)
    elif tool == "delegate_explore":
        subs = data.get("subagents")
        if isinstance(subs, list):
            names = [str(x.get("name") or "").strip() for x in subs
                     if isinstance(x, dict) and str(x.get("name") or "").strip()]
            target = _safe_text(
                f"{len(subs)} 个" + (f"（{' / '.join(names[:4])}）" if names else ""),
                MAX_TARGET_CHARS)
    elif tool.startswith("browser_"):
        target = _safe_text(
            data.get("url") or data.get("selector") or data.get("ref") or
            data.get("text") or "", MAX_TARGET_CHARS)
    elif tool == "http_request":
        method = str(data.get("method") or "GET").upper()
        url = str(data.get("url") or data.get("path") or "")
        target = _safe_text(f"{method} {url}".strip(), MAX_TARGET_CHARS)
    elif tool == "web_fetch":
        target = _safe_text(data.get("url", ""), MAX_TARGET_CHARS)
    elif tool in ("dev_server_start", "dev_server_logs", "dev_server_stop"):
        target = _safe_text(_command_text(data) or data.get("name", ""), MAX_TARGET_CHARS)
    elif tool in ("update_architecture", "update_project_notes"):
        target = _safe_text(data.get("section", "") or _clean_path(data.get("path", "")),
                            MAX_TARGET_CHARS)
    elif tool == "read_task_state":
        target = _safe_text(data.get("task_id", ""), MAX_TARGET_CHARS)
    elif tool == "speedtest_mirrors":
        target = _safe_text(data.get("category", "") or "镜像测速", MAX_TARGET_CHARS)
    if not target and action == "call_tool":
        raw = json.dumps(data, ensure_ascii=False) if data else str(args or "")
        target = _safe_text(raw, MAX_TARGET_CHARS)
    return action, tool, target, phase
def describe_tool_activity(tool_name: str, args: Any) -> tuple[str, str, str, str]:
    """Public alias kept explicit for callers/tests."""
    return describe_activity(tool_name, args)


__all__ = [
    "MAX_STEPS",
    "MAX_AGENTS",
    "MAX_TARGET_CHARS",
    "MAX_SUMMARY_CHARS",
    "MAX_RECENT",
    "RECENT_TTL_SECONDS",
    "_AGENT_KINDS",
    "_STATUSES",
    "_TEST_CMD_RE",
    "_BUILD_CMD_RE",
    "_LINT_CMD_RE",
    "_TOOL_ACTIONS",
    "_now_iso",
    "_mono",
    "_safe_text",
    "build_model_metrics",
    "_normalize_metrics",
    "_load_args",
    "_clean_path",
    "_command_text",
    "classify_command",
    "describe_activity",
    "describe_tool_activity",
]
