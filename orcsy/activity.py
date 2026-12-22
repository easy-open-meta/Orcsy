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

import json
import re
import threading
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
        from .runlog import redact_text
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


class ActivityRegistry:
    """In-memory live activity projection (thread safe, bounded)."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._agents: dict[str, dict[str, Any]] = {}
        self._recent: list[dict[str, Any]] = []
        self._revision = 0
        self._id_seq = 0
        self._act_seq = 0

    # ---- internal helpers (caller may not hold lock) ----

    def _next_rev(self) -> int:
        with self._lock:
            self._revision += 1
            return self._revision

    def _finish_current_locked(self, agent: dict[str, Any], *,
                               ok: bool = True, status: str = "",
                               summary: str = "",
                               metrics: dict[str, Any] | None = None) -> None:
        cur = agent.get("current")
        if not isinstance(cur, dict):
            return
        now = _now_iso()
        mono = _mono()
        started = float(cur.pop("_started_mono", mono) or mono)
        cur["finished_at"] = now
        cur["duration_ms"] = max(0, int((mono - started) * 1000))
        cur["status"] = status or ("ok" if ok else "fail")
        if summary:
            cur["summary"] = _safe_text(summary, MAX_SUMMARY_CHARS)
        norm_metrics = _normalize_metrics(metrics)
        if norm_metrics is not None:
            cur["metrics"] = norm_metrics
            agent["last_model_metrics"] = dict(norm_metrics)
        agent["last_result"] = {
            "ok": bool(ok),
            "summary": _safe_text(summary, MAX_SUMMARY_CHARS),
            "duration_ms": cur["duration_ms"],
            "status": cur["status"],
        }
        if norm_metrics is not None:
            agent["last_result"]["metrics"] = dict(norm_metrics)
        agent["steps"].append(cur)
        if len(agent["steps"]) > MAX_STEPS:
            del agent["steps"][:-MAX_STEPS]
        agent["current"] = None
        agent["updated_at"] = now

    def _copy_step(self, step: dict[str, Any] | None,
                   *, current: bool = False) -> dict[str, Any] | None:
        if not isinstance(step, dict):
            return None
        out = {
            "seq": int(step.get("seq") or 0),
            "action": str(step.get("action") or ""),
            "tool": str(step.get("tool") or ""),
            "target": str(step.get("target") or ""),
            "status": str(step.get("status") or "running"),
            "at": str(step.get("at") or ""),
            "started_at": str(step.get("started_at") or ""),
            "finished_at": str(step.get("finished_at") or ""),
            "duration_ms": step.get("duration_ms"),
            "summary": str(step.get("summary") or ""),
            "id": str(step.get("id") or ""),
        }
        if isinstance(step.get("metrics"), dict):
            out["metrics"] = dict(step["metrics"])
        if step.get("turn") is not None:
            out["turn"] = step.get("turn")
        if current and out["status"] == "running":
            started = float(step.get("_started_mono", _mono()) or _mono())
            out["elapsed_ms"] = max(0, int((_mono() - started) * 1000))
        return out

    # ---- lifecycle ----

    def begin_agent(self, *, project: str, task_id: str, task_title: str = "",
                    run_id: str = "", agent_kind: str = "task",
                    role: str = "", agent_name: str = "", model: str = "",
                    parent_agent_id: str | None = None,
                    display_name: str = "", focus: str = "") -> "ActivityHandle":
        try:
            with self._lock:
                self._id_seq += 1
                kind = agent_kind if agent_kind in _AGENT_KINDS else "task"
                role = str(role or "")
                agent_name = str(agent_name or "")
                base = (display_name or agent_name or role
                        or ("审查 Agent" if kind == "review" else
                            "探索子代理" if kind == "subagent" else "Agent"))
                agent_id = ":".join([
                    str(project or ""), str(task_id or ""), str(run_id or ""),
                    kind, role or "agent", base[:32], str(self._id_seq),
                ])
                now = _now_iso()
                agent: dict[str, Any] = {
                    "agent_id": agent_id,
                    "project": str(project or ""),
                    "task_id": str(task_id or ""),
                    "task_title": _safe_text(task_title or task_id or "", 160),
                    "run_id": str(run_id or ""),
                    "agent_kind": kind,
                    "role": role,
                    "agent_name": agent_name,
                    "model": str(model or ""),
                    "parent_agent_id": str(parent_agent_id or "") or None,
                    "display_name": _safe_text(base, 80),
                    "focus": _safe_text(focus, MAX_SUMMARY_CHARS),
                    "status": "running",
                    "phase": "starting",
                    "turn": 0,
                    "started_at": now,
                    "updated_at": now,
                    "current": None,
                    "last_result": None,
                    "last_model_metrics": None,
                    "steps": [],
                    "_started_mono": _mono(),
                    "_ended": False,
                    "_seq": 0,
                }
                self._agents[agent_id] = agent
                self._next_rev()
                return ActivityHandle(self, agent_id)
        except Exception:  # noqa: BLE001 — instrumentation must never throw
            return ActivityHandle(self, "")

    def _spawn_child(self, parent_agent_id: str, *, display_name: str = "",
                     focus: str = "", role: str = "subagent",
                     model: str = "") -> "ActivityHandle":
        try:
            with self._lock:
                parent = self._agents.get(parent_agent_id)
                if parent is None:
                    return ActivityHandle(self, "")
                return self.begin_agent(
                    project=parent["project"], task_id=parent["task_id"],
                    task_title=parent["task_title"], run_id=parent["run_id"],
                    agent_kind="subagent", role=role or "subagent",
                    agent_name=display_name, model=model or parent["model"],
                    parent_agent_id=parent_agent_id,
                    display_name=display_name, focus=focus)
        except Exception:  # noqa: BLE001
            return ActivityHandle(self, "")

    def _start(self, agent_id: str, *, action: str, tool: str = "",
               target: str = "", phase: str = "", turn: int | None = None,
               agent_status: str = "running") -> str:
        try:
            with self._lock:
                agent = self._agents.get(agent_id)
                if agent is None or agent.get("_ended"):
                    return ""
                if isinstance(agent.get("current"), dict):
                    self._finish_current_locked(agent, ok=True, status="ok")
                agent["_seq"] += 1
                self._act_seq += 1
                mono = _mono()
                now = _now_iso()
                step: dict[str, Any] = {
                    "id": f"a{self._act_seq}",
                    "seq": agent["_seq"],
                    "action": str(action or "call_tool"),
                    "tool": str(tool or ""),
                    "target": _safe_text(target, MAX_TARGET_CHARS),
                    "status": "running",
                    "at": now,
                    "started_at": now,
                    "finished_at": "",
                    "duration_ms": None,
                    "summary": "",
                    "_started_mono": mono,
                }
                if turn is not None:
                    step["turn"] = int(turn)
                    agent["turn"] = int(turn)
                agent["current"] = step
                agent["phase"] = str(phase or agent.get("phase") or "working")
                agent["status"] = (agent_status if agent_status in _STATUSES
                                   else "running")
                agent["updated_at"] = now
                self._next_rev()
                return step["id"]
        except Exception:  # noqa: BLE001
            return ""

    def _finish(self, agent_id: str, activity_id: str | None, *,
                ok: bool = True, summary: str = "", duration_ms: int | None = None,
                status: str = "", turn: int | None = None,
                metrics: dict[str, Any] | None = None) -> None:
        try:
            with self._lock:
                agent = self._agents.get(agent_id)
                if agent is None or agent.get("_ended"):
                    return
                cur = agent.get("current")
                if not isinstance(cur, dict):
                    return
                if activity_id and cur.get("id") != activity_id:
                    return
                if turn is not None:
                    agent["turn"] = int(turn)
                    cur["turn"] = int(turn)
                self._finish_current_locked(
                    agent, ok=ok, status=status,
                    summary=summary or "", metrics=metrics)
                if duration_ms is not None:
                    cur_finished = agent["steps"][-1] if agent["steps"] else None
                    if isinstance(cur_finished, dict):
                        cur_finished["duration_ms"] = max(0, int(duration_ms))
                        if isinstance(agent.get("last_result"), dict):
                            agent["last_result"]["duration_ms"] = max(0, int(duration_ms))
                agent["status"] = "waiting_approval" if agent.get("status") == "waiting_approval" else "running"
                self._next_rev()
        except Exception:  # noqa: BLE001
            pass

    def _stage(self, agent_id: str, *, phase: str, action: str,
               target: str = "", status: str = "running") -> str:
        return self._start(agent_id, action=action, tool="", target=target,
                           phase=phase, agent_status=status)

    def _set_run_id(self, agent_id: str, run_id: str) -> None:
        try:
            with self._lock:
                agent = self._agents.get(agent_id)
                if agent is not None and run_id and not agent.get("run_id"):
                    agent["run_id"] = str(run_id)
                    self._next_rev()
        except Exception:  # noqa: BLE001
            pass

    def _set_status(self, agent_id: str, status: str) -> None:
        try:
            if status not in _STATUSES:
                return
            with self._lock:
                agent = self._agents.get(agent_id)
                if agent is None or agent.get("_ended"):
                    return
                if agent.get("status") != status:
                    agent["status"] = status
                    agent["updated_at"] = _now_iso()
                    self._next_rev()
        except Exception:  # noqa: BLE001
            pass

    def _end_agent(self, agent_id: str, *, status: str = "done",
                   summary: str = "") -> None:
        try:
            with self._lock:
                agent = self._agents.get(agent_id)
                if agent is None or agent.get("_ended"):
                    return
                end_status = status if status in _STATUSES else "done"
                if isinstance(agent.get("current"), dict):
                    ok = end_status == "done"
                    cur_status = ("stopped" if end_status == "stopped"
                                  else "ok" if ok else "fail")
                    self._finish_current_locked(agent, ok=ok, status=cur_status,
                                                summary=summary or "")
                agent["status"] = end_status
                agent["updated_at"] = _now_iso()
                agent["_ended"] = True
                agent["_ended_mono"] = _mono()
                if summary:
                    if agent.get("last_result") is None:
                        agent["last_result"] = {
                            "ok": end_status == "done",
                            "summary": _safe_text(summary, MAX_SUMMARY_CHARS),
                            "duration_ms": None,
                            "status": "ok" if end_status == "done" else end_status,
                        }
                    else:
                        agent["last_result"]["summary"] = _safe_text(
                            summary, MAX_SUMMARY_CHARS)
                self._agents.pop(agent_id, None)
                self._recent.append(agent)
                if len(self._recent) > MAX_RECENT:
                    del self._recent[:-MAX_RECENT]
                self._next_rev()
        except Exception:  # noqa: BLE001
            pass

    def _prune_recent_locked(self) -> None:
        now = _mono()
        self._recent = [
            a for a in self._recent
            if now - float(a.get("_ended_mono") or 0) <= RECENT_TTL_SECONDS
        ]

    # ---- snapshot ----

    def snapshot(self, *, project: str = "", include_recent: bool = False,
                 max_steps: int = MAX_STEPS) -> dict[str, Any]:
        try:
            steps_limit = max(1, min(MAX_STEPS, int(max_steps or MAX_STEPS)))
        except (TypeError, ValueError):
            steps_limit = MAX_STEPS
        with self._lock:
            self._prune_recent_locked()
            active = list(self._agents.values())
            recent = list(self._recent) if include_recent else []
            want_project = str(project or "").strip()
            def _matches(a: dict[str, Any]) -> bool:
                return not want_project or str(a.get("project") or "") == want_project
            active = [a for a in active if _matches(a)]
            if include_recent:
                recent = [a for a in recent if _matches(a)]
            truncated = len(active) > MAX_AGENTS
            active = active[:MAX_AGENTS]
            agents_out: list[dict[str, Any]] = []
            for a in active:
                agents_out.append(self._snapshot_agent_locked(a, steps_limit,
                                                              ended=False))
            for a in recent:
                agents_out.append(self._snapshot_agent_locked(a, steps_limit,
                                                              ended=True))
            summary = {
                "active_agents": sum(
                    1 for a in active
                    if a.get("status") in ("running", "waiting_approval")),
                "active_tasks": len({
                    (a.get("project"), a.get("task_id"))
                    for a in active if a.get("task_id")
                }),
                "active_projects": len({
                    a.get("project") for a in active if a.get("project")
                }),
                "waiting_approval": sum(
                    1 for a in active if a.get("status") == "waiting_approval"),
                "recent_agents": len(recent),
                "truncated": truncated,
            }
            return {
                "ok": True,
                "revision": self._revision,
                "server_time": _now_iso(),
                "summary": summary,
                "agents": agents_out,
            }

    def _snapshot_agent_locked(self, a: dict[str, Any], steps_limit: int,
                               *, ended: bool) -> dict[str, Any]:
        current = self._copy_step(a.get("current"), current=not ended)
        steps = [self._copy_step(s) for s in list(a.get("steps") or [])[-steps_limit:]]
        entry = {
            "agent_id": a.get("agent_id") or "",
            "project": a.get("project") or "",
            "task_id": a.get("task_id") or "",
            "task_title": a.get("task_title") or "",
            "run_id": a.get("run_id") or "",
            "agent_kind": a.get("agent_kind") or "task",
            "role": a.get("role") or "",
            "agent_name": a.get("agent_name") or "",
            "model": a.get("model") or "",
            "parent_agent_id": a.get("parent_agent_id") or None,
            "display_name": a.get("display_name") or "",
            "focus": a.get("focus") or "",
            "status": a.get("status") or ("done" if ended else "running"),
            "phase": a.get("phase") or "",
            "turn": int(a.get("turn") or 0),
            "started_at": a.get("started_at") or "",
            "updated_at": a.get("updated_at") or "",
            "current": current,
            "last_result": (dict(a["last_result"])
                            if isinstance(a.get("last_result"), dict) else None),
            "last_model_metrics": (dict(a["last_model_metrics"])
                                   if isinstance(a.get("last_model_metrics"), dict)
                                   else None),
            "steps": [s for s in steps if s is not None],
            "is_recent": bool(ended),
        }
        if ended and a.get("_ended_mono"):
            entry["ended_ago_ms"] = max(0, int((_mono() - float(a["_ended_mono"])) * 1000))
        return entry

    def clear(self) -> None:
        with self._lock:
            self._agents.clear()
            self._recent.clear()
            self._revision = 0


class ActivityHandle:
    """Lightweight handle for one live agent record (all methods best-effort)."""

    def __init__(self, registry: ActivityRegistry, agent_id: str) -> None:
        self._registry = registry
        self.agent_id = str(agent_id or "")

    @property
    def active(self) -> bool:
        if not self.agent_id:
            return False
        try:
            with self._registry._lock:
                return self.agent_id in self._registry._agents
        except Exception:  # noqa: BLE001
            return False

    def set_run_id(self, run_id: str) -> None:
        if self.agent_id:
            self._registry._set_run_id(self.agent_id, run_id)

    def start(self, *, action: str, tool: str = "", target: str = "",
              phase: str = "", turn: int | None = None) -> str:
        if not self.agent_id:
            return ""
        return self._registry._start(self.agent_id, action=action, tool=tool,
                                     target=target, phase=phase, turn=turn)

    def finish(self, activity_id: str | None = None, *, ok: bool = True,
               summary: str = "", duration_ms: int | None = None,
               status: str = "", turn: int | None = None,
               metrics: dict[str, Any] | None = None) -> None:
        if not self.agent_id:
            return
        self._registry._finish(self.agent_id, activity_id, ok=ok,
                               summary=summary, duration_ms=duration_ms,
                               status=status, turn=turn, metrics=metrics)

    def stage(self, *, phase: str, action: str, target: str = "",
              status: str = "running") -> str:
        if not self.agent_id:
            return ""
        return self._registry._stage(self.agent_id, phase=phase, action=action,
                                     target=target, status=status)

    def set_status(self, status: str) -> None:
        if self.agent_id:
            self._registry._set_status(self.agent_id, status)

    def end(self, *, status: str = "done", summary: str = "") -> None:
        if not self.agent_id:
            return
        self._registry._end_agent(self.agent_id, status=status, summary=summary)

    def spawn_child(self, *, display_name: str = "", focus: str = "",
                    role: str = "subagent", model: str = "") -> "ActivityHandle":
        if not self.agent_id:
            return ActivityHandle(self._registry, "")
        return self._registry._spawn_child(self.agent_id,
                                           display_name=display_name,
                                           focus=focus, role=role, model=model)


_REGISTRY = ActivityRegistry()


def get_activity_registry() -> ActivityRegistry:
    return _REGISTRY


def reset_activity_registry() -> ActivityRegistry:
    """Replace the global registry (tests / isolated callers)."""
    global _REGISTRY
    _REGISTRY = ActivityRegistry()
    return _REGISTRY


def describe_tool_activity(tool_name: str, args: Any) -> tuple[str, str, str, str]:
    """Public alias kept explicit for callers/tests."""
    return describe_activity(tool_name, args)


__all__ = [
    "ActivityHandle", "ActivityRegistry", "MAX_AGENTS", "MAX_STEPS",
    "build_model_metrics", "classify_command", "describe_activity",
    "describe_tool_activity",
    "get_activity_registry", "reset_activity_registry",
]
