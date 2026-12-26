"""TASK_TOOLS 工具定义表。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    pass

from orcsy.tools.task.bugs import tool_reassign_task, tool_report_bug
from orcsy.tools.task.create import tool_create_tasks
from orcsy.tools.task.delegation import tool_delegate_explore, tool_post_task_comment, tool_read_task_state
from orcsy.tools.task.finish import tool_finish

TASK_TOOLS: dict[str, tuple[str, dict, object]] = {
    "post_task_comment": (
        "Post a comment to the current task's comment thread (visible to the human reviewer and teammates)."
        " Comments are asynchronous discussion only: they do not change task status, code, or files."
        " Use it to ask the human for a decision/approval on conflicting or infeasible fixed requirements,"
        " report a blocker, or record review notes before calling finish(action=\"blocked\", ...)."
        " When requesting approval, include the requirement, conflict/risk, options, and recommended option;"
        " write concise English unless the user/task explicitly requires another language.",
        {
            "type": "object",
            "properties": {
                "body": {
                    "type": "string",
                    "description": "Comment text (non-empty, <=4000 chars), plain text/Markdown with concrete context and requested decision.",
                },
            },
            "required": ["body"],
        },
        tool_post_task_comment,
    ),
    "read_task_state": (
        "Read the compact externalized progress state (revision, phase, summary, checkpoints) of the current task. Use it on resume or after context compaction to reload state without replaying the full conversation history.",
        {
            "type": "object",
            "properties": {},
            "required": [],
        },
        tool_read_task_state,
    ),
    "delegate_explore": (
        "Spawn 2-4 lightweight read-only subagents concurrently to explore different modules or investigate questions. The system aggregates their findings into one report. Best for broad code surveys, cross-stack architecture research, or comparative investigation; cuts serial reading turns and latency.",
        {
            "type": "object",
            "properties": {
                "subagents": {
                    "type": "array",
                    "description": "Subagent task list (2-4 recommended, max 4)",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "Short subtask title (e.g. \"Survey backend user data models\")"},
                            "focus": {"type": "string", "description": "Core focus and questions the subagent must answer"},
                            "paths": {"type": "array", "items": {"type": "string"}, "description": "Suggested relative file or directory paths (optional)"},
                        },
                        "required": ["name", "focus"],
                    },
                },
            },
            "required": ["subagents"],
        },
        tool_delegate_explore,
    ),
    "create_tasks": (
        "Split the current task into subtasks and enqueue them in the project (each becomes a standard task file,"
        " status open, priority inherited by default, appended after existing tasks). Use early (first few turns)"
        " when the task clearly exceeds one round's budget (15+ turns, many new files, or a design doc requiring"
        " 2+ days): split first, then finish(action=split); do not continue implementation after splitting."
        " Subtask titles should include an order prefix (e.g. \"1. Complete model layer\"); descriptions must state"
        " scope, relevant design-doc sections, and runnable acceptance commands (e.g. go build ./internal/model),"
        " and document verified current state (which files are done and usable) to avoid duplicate work or false damage."
        " Preserve explicit user constraints verbatim. If the original requirement asks for QA/testing/verification and"
        " a QA role is available, you MUST include a QA subtask (or pass skip_qa_reason explaining why none is needed).",
        {
            "type": "object",
            "properties": {
                "tasks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string",
                                      "description": "Subtask title (<=80 chars, preferably numbered)"},
                            "description": {"type": "string",
                                            "description": "Task body: scope / API contract / acceptance commands / known state"},
                            "priority": {"type": "string", "enum": ["P0", "P1", "P2", "P3"],
                                         "description": "Defaults to current task priority"},
                            "assignee": {"type": "string",
                                         "description": "Owning role ID (required in project team mode, e.g. backend / frontend / qa)"},
                            "depends_on": {"type": "array", "items": {"type": "string"},
                                           "description": "Existing prerequisite task IDs"},
                            "depends_on_refs": {"type": "array", "items": {"type": "integer"},
                                                "description": "0-based indices of other subtasks in this tasks array (e.g. [0, 1] depends on items 1 and 2)"},
                            "labels": {"type": "array", "items": {"type": "string"},
                                       "description": "Task labels (e.g. [\"backend\", \"api\"])"},
                            "requires_human_approval": {"type": "boolean",
                                                        "description": "Require human approval before execution: true=wait, false=no wait, omit=follow global setting (recommended true for high-risk/irreversible or disputed subtasks)"},
                            "estimate_minutes": {"type": "integer", "minimum": 1, "maximum": 1440,
                                                 "description": "Estimated duration (minutes); triggers dynamic replanning when exceeded by factor (ORC-01, when project enables replan)"},
                        },
                        "required": ["title"],
                    },
                    "description": "1-10 subtasks in suggested execution order",
                },
                "close_current": {"type": "boolean",
                                  "description": "Complete and archive the current task after splitting (default true)"},
                "skip_qa_reason": {"type": "string",
                                   "description": "Only when the original requirement mentions testing/QA/verification and you intentionally add no QA subtask: explain why a dedicated QA subtask is unnecessary."},
            },
            "required": ["tasks"],
        },
        tool_create_tasks,
    ),
    "report_bug": (
        "When QA finds a defect during integration testing, create a bug-fix task in the project queue"
        " and assign it to the owning developer role (backend/frontend etc). Must include reproduction steps, expected vs actual behavior.",
        {
            "type": "object",
            "properties": {
                "bugs": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "Short bug title (<=80 chars)"},
                            "assignee": {"type": "string", "description": "Owning developer role ID (e.g. backend / frontend)"},
                            "priority": {"type": "string", "enum": ["P0", "P1", "P2", "P3"],
                                         "description": "Priority (default P1)"},
                            "severity": {"type": "string", "enum": ["blocker", "major", "minor"],
                                         "description": "Severity (default major)"},
                            "repro_steps": {"type": "string", "description": "Detailed reproduction steps"},
                            "expected": {"type": "string", "description": "Expected behavior"},
                            "actual": {"type": "string", "description": "Actual faulty behavior"},
                            "evidence": {"type": "string", "description": "Evidence such as API status code/console errors/screenshot path"},
                        },
                        "required": ["title", "repro_steps", "expected", "actual"],
                    },
                    "description": "1-10 bugs to fix",
                },
            },
            "required": ["bugs"],
        },
        tool_report_bug,
    ),
    "reassign_task": (
        "When PM determines the requirement is already the right size and needs no subtasks, assign it directly"
        " to a target developer/test role to avoid extra task files.",
        {
            "type": "object",
            "properties": {
                "assignee": {"type": "string", "description": "Target owning role ID (e.g. backend / frontend)"},
                "note": {"type": "string", "description": "Technical assessment and handoff note (written to task progress)"},
                "priority": {"type": "string", "enum": ["P0", "P1", "P2", "P3"],
                             "description": "Optional priority override"},
            },
            "required": ["assignee"],
        },
        tool_reassign_task,
    ),
    "finish": (
        "Call when the task is complete or blocked to give the final conclusion. Must include action/summary etc.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string",
                           "enum": ["completed", "blocked", "cannot_do", "split", "wait_retest"],
                           "description": "completed=done and verified; blocked=blocked;"
                                          "cannot_do=beyond capability or needs human decision;"
                                          "split=task too large, already split via create_tasks;"
                                          "wait_retest=QA found bugs and dispatched fixes, waiting for regression"},
                "summary": {"type": "string"},
                "files_changed": {"type": "array", "items": {"type": "string"}},
                "commit_message": {"type": "string"},
                "notes": {"type": "string"},
                "issues": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "file": {"type": "string",
                                     "description": "File path relative to project root"},
                            "line": {"type": "integer",
                                     "description": "Line number (optional)"},
                            "severity": {"type": "string",
                                         "enum": ["blocker", "major", "minor"],
                                         "description": "blocker=blocks acceptance; major=functional defect; minor=minor issue"},
                            "message": {"type": "string",
                                        "description": "Issue description and suggestion"},
                            "criterion": {"type": "string",
                                          "description": "Violated requirement/acceptance criterion text (required for blocker/major)"},
                            "evidence": {"type": "string",
                                         "description": "Verifiable evidence: code path, repro command output, test failure (required for blocker/major)"},
                            "repro_command": {
                                "type": "array", "items": {"type": "string"},
                                "description": "Optional argv array reproducing the issue (test/build/static checks only; system reruns it)"},
                            "rebuttal": {"type": "string",
                                         "description": "If this issue is a prior-round dispute item: explain why the dispute is invalid"},
                        },
                        "required": ["file", "severity", "message"],
                    },
                    "description": "Structured issue list (review scenario; each has file/severity/message)",
                },
                "review_disputes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "issue_id": {"type": "string",
                                         "description": "[id:xxxxxxxx] after the review issue in the task body"},
                            "reason": {"type": "string",
                                       "description": "Why the review issue is invalid or should not be changed"},
                            "evidence": {"type": "string",
                                         "description": "Counter-evidence: test results, requirement text, call sites, existing behavior"},
                            "test_command": {
                                "type": "array", "items": {"type": "string"},
                                "description": "Optional argv array proving existing behavior is correct"},
                        },
                        "required": ["issue_id", "reason"],
                    },
                    "description": "Executor disputes against prior review issues (rework rounds, max 20)",
                },
            },
            "required": ["action", "summary"],
        },
        tool_finish,
    ),
}
