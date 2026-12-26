"""Task-local dynamic read-only subagents (Subagent Fan-Out) for concurrent exploration.

The main Agent (e.g. PM or a complex developer role) can call delegate_explore to dispatch
2-4 lightweight read-only subagents concurrently across modules/directories and receive
one condensed structured Markdown report.

Safety rails:
1. F1 recursion lock: subagents only get read-only exploration tools; delegate_explore and write tools removed;
2. F2 fan-out cap: max 4 subagents per call, 2 delegations per task;
3. F3 turn cap: each subagent is limited to 6 turns;
4. F4 shared stop: follows the parent task stop_event;
5. F5 usage sharing: subagent token usage is merged into the parent task ledger.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any

from orcsy.config import LLMConfig
from orcsy.llm import FinishSignal, LLMClient, TaskStopped, finish_response
from orcsy.runtime.logging_setup import get_logger
from orcsy.tools import ToolContext

# Strict read-only tool set for subagents (no write/command/task-split/recursive delegate).
SUBAGENT_ALLOWED_TOOLS = frozenset({
    "list_dir", "find_files", "read_file", "grep", "read_skill", "finish",
})

DEFAULT_SUBAGENT_MAX_TURNS = 6
MAX_SUBAGENTS_PER_CALL = 4


@dataclass
class SubagentTask:
    name: str
    focus: str
    paths: list[str] = field(default_factory=list)


@dataclass
class SubagentResult:
    name: str
    summary: str
    notes: str
    turns: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    duration_seconds: float = 0.0
    success: bool = True
    error: str = ""


_SUBAGENT_SYSTEM_PROMPT = """\
# Role: Read-Only Code Exploration Subagent

You are a lightweight read-only code investigator delegated by the main Agent to quickly and accurately survey a specific focus area.

## Rules
1. **Read-only and efficient**: your tools are restricted to read-only search tools (`list_dir`, `find_files`, `read_file`, `grep`);
2. **Converge quickly**: understand the target within 2-5 tool-call turns, focusing tightly on the given focus and extracting key models, API routes, key functions, and file locations;
3. **Structured report**: once you have enough information, **immediately call `finish`**:
   - `action`: "completed"
   - `summary`: one-sentence core finding
   - `notes`: bullet points listing key findings, core data structures/API definitions, and file paths (prefer <=300 chars)
4. **Stay focused**: do not explore modules unrelated to the focus and do not modify any file.
"""


def _run_single_subagent(
    parent_ctx: ToolContext,
    task: SubagentTask,
    llm_cfg: LLMConfig,
    max_turns: int = DEFAULT_SUBAGENT_MAX_TURNS,
) -> SubagentResult:
    """Run one read-only subagent conversation loop in an isolated thread."""
    log = get_logger(f"subagent.{task.name}")
    start_time = time.monotonic()
    result = SubagentResult(name=task.name, summary="", notes="")
    stopped = False
    child_activity = None
    try:
        parent_activity = getattr(parent_ctx, "activity", None)
        if parent_activity is not None:
            child_activity = parent_activity.spawn_child(
                display_name=task.name, focus=task.focus,
                model=getattr(llm_cfg, "model", ""))
    except Exception:  # noqa: BLE001 — 实时轨迹旁路
        child_activity = None

    _parent_recorder = getattr(parent_ctx, "run_recorder", None)
    if _parent_recorder is not None:
        try:
            from orcsy.runlog import redact_text
            _parent_recorder.event(
                "subagent_started", name=task.name,
                focus=redact_text(task.focus, 200),
                activity_id=getattr(child_activity, "agent_id", ""),
                max_turns=int(max_turns or DEFAULT_SUBAGENT_MAX_TURNS))
        except Exception:  # noqa: BLE001 — 台账旁路
            pass

    sub_ctx = ToolContext(
        root=parent_ctx.root,
        allowed_commands=[],
        skills=parent_ctx.skills,
        enabled_tools=SUBAGENT_ALLOWED_TOOLS,
        approval_gate=None,
        stop_event=parent_ctx.stop_event,
        extra_env=parent_ctx.extra_env,
        current_task=parent_ctx.current_task,
        mirror_runtime=parent_ctx.mirror_runtime,
        session=parent_ctx.session,
        is_subagent=True,
        produces_code=False,
        budget_tracker=getattr(parent_ctx, "budget_tracker", None),
        activity=child_activity,
    )

    paths_hint = (
        f"Suggested paths to focus on: {', '.join(task.paths)}\n"
        if task.paths else ""
    )
    user_prompt = (
        f"## Investigation Task: {task.name}\n\n"
        f"### Focus and Questions\n{task.focus}\n\n"
        f"{paths_hint}"
        "Start investigating with read-only tools immediately, and call finish within 2-5 turns with a structured conclusion and key code evidence."
    )

    client = LLMClient(llm_cfg)
    client.budget = getattr(parent_ctx, "budget_tracker", None)
    client.activity = child_activity
    client.reset(_SUBAGENT_SYSTEM_PROMPT)

    try:
        try:
            resp = client.run_task_loop(
                user_prompt,
                sub_ctx,
                max_turns=min(max_turns, DEFAULT_SUBAGENT_MAX_TURNS),
            )
        except FinishSignal as sig:
            resp = finish_response(sig.payload)
        result.summary = resp.summary or "Investigation complete"
        result.notes = resp.notes or resp.summary
        result.success = True
    except TaskStopped:
        stopped = True
        result.success = False
        result.error = "Task was force-stopped by the user"
        result.summary = "Interrupted"
        result.notes = "Execution was force-stopped"
    except Exception as e:
        log.warning("Subagent [%s] failed: %s", task.name, e)
        result.success = False
        result.error = str(e)
        result.summary = "Investigation encountered an error"
        result.notes = f"Error: {e}"
    finally:
        result.turns = int(client.usage.get("turns", 0))
        result.prompt_tokens = int(client.usage.get("prompt_tokens", 0))
        result.completion_tokens = int(client.usage.get("completion_tokens", 0))
        result.duration_seconds = time.monotonic() - start_time
        if child_activity is not None:
            try:
                child_status = ("stopped" if stopped
                                else "done" if result.success else "error")
                child_activity.end(
                    status=child_status,
                    summary=result.summary or result.error or "")
            except Exception:  # noqa: BLE001 — 实时轨迹旁路
                pass
        if _parent_recorder is not None:
            try:
                _parent_recorder.event(
                    "subagent_finished", name=task.name,
                    ok=bool(result.success), stopped=bool(stopped),
                    turns=int(result.turns), duration_ms=int(result.duration_seconds * 1000),
                    prompt_tokens=int(result.prompt_tokens),
                    completion_tokens=int(result.completion_tokens),
                    activity_id=getattr(child_activity, "agent_id", ""))
            except Exception:  # noqa: BLE001 — 台账旁路
                pass

    return result


def run_subagents_fan_out(
    parent_ctx: ToolContext,
    subagents_data: list[dict[str, Any]],
    llm_cfg: LLMConfig,
    max_turns: int = DEFAULT_SUBAGENT_MAX_TURNS,
) -> tuple[str, dict[str, int]]:
    """Run subagents concurrently and return a formatted Markdown report plus accumulated usage."""
    tasks: list[SubagentTask] = []
    for item in subagents_data[:MAX_SUBAGENTS_PER_CALL]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        focus = str(item.get("focus") or "").strip()
        if not name or not focus:
            continue
        raw_paths = item.get("paths")
        paths = [str(p).strip() for p in raw_paths if str(p).strip()] if isinstance(raw_paths, list) else []
        tasks.append(SubagentTask(name=name, focus=focus, paths=paths))

    if not tasks:
        return "No valid subagent tasks specified (each item must include name and focus).", {
            "turns": 0, "prompt_tokens": 0, "completion_tokens": 0,
        }

    results: list[SubagentResult] = []
    total_usage = {"turns": 0, "prompt_tokens": 0, "completion_tokens": 0}

    workers = min(len(tasks), MAX_SUBAGENTS_PER_CALL)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(_run_single_subagent, parent_ctx, t, llm_cfg, max_turns): t
            for t in tasks
        }
        for fut in as_completed(futures):
            res = fut.result()
            results.append(res)
            total_usage["turns"] += res.turns
            total_usage["prompt_tokens"] += res.prompt_tokens
            total_usage["completion_tokens"] += res.completion_tokens

    name_order = {t.name: i for i, t in enumerate(tasks)}
    results.sort(key=lambda r: name_order.get(r.name, 99))

    report_lines: list[str] = [
        f"### Dynamic Subagent Exploration Report ({len(results)} subagents completed):\n"
    ]

    for i, res in enumerate(results, 1):
        status_icon = "OK" if res.success else "WARN"
        report_lines.append(
            f"#### {i}. [{status_icon}] {res.name} ({res.duration_seconds:.1f}s, {res.turns} turns)"
        )
        report_lines.append(f"- **Conclusion**: {res.summary}")
        if res.notes and res.notes.strip() != res.summary.strip():
            report_lines.append(f"- **Evidence**:\n{res.notes.strip()}\n")
        else:
            report_lines.append("")

    return "\n".join(report_lines), total_usage
