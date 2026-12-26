"""任务文件模型与解析（兼容门面）。

实现按职责拆入 core / mutate / deps / original 子模块；
对外继续通过 `orcsy.tasks.model` 使用原有 API。
"""

from __future__ import annotations

from orcsy.tasks.model.core import _FRONTMATTER_SPLIT_RE as _FRONTMATTER_SPLIT_RE
from orcsy.tasks.model.core import _PRIORITY_RE as _PRIORITY_RE
from orcsy.tasks.model.core import ADOPT_HEADING as ADOPT_HEADING
from orcsy.tasks.model.core import PROGRESS_HEADING as PROGRESS_HEADING
from orcsy.tasks.model.core import STATUS_AWAITING_APPROVAL as STATUS_AWAITING_APPROVAL
from orcsy.tasks.model.core import TASK_ID_RE as TASK_ID_RE
from orcsy.tasks.model.core import VALID_STATUSES as VALID_STATUSES
from orcsy.tasks.model.core import Task as Task
from orcsy.tasks.model.core import _parse_frontmatter as _parse_frontmatter
from orcsy.tasks.model.core import find_task_by_id as find_task_by_id
from orcsy.tasks.model.core import parse_task_file as parse_task_file
from orcsy.tasks.model.core import priority_rank as priority_rank
from orcsy.tasks.model.core import scan_tasks as scan_tasks
from orcsy.tasks.model.deps import _agent_result_summary as _agent_result_summary
from orcsy.tasks.model.deps import collect_task_statuses as collect_task_statuses
from orcsy.tasks.model.deps import detect_dependency_cycle as detect_dependency_cycle
from orcsy.tasks.model.deps import evaluate_task_dependencies as evaluate_task_dependencies
from orcsy.tasks.model.deps import read_dependency_overview as read_dependency_overview
from orcsy.tasks.model.deps import read_done_summaries as read_done_summaries
from orcsy.tasks.model.mutate import _YAML_PLAIN_RE as _YAML_PLAIN_RE
from orcsy.tasks.model.mutate import _insert_frontmatter_field as _insert_frontmatter_field
from orcsy.tasks.model.mutate import _next_requeue_seq as _next_requeue_seq
from orcsy.tasks.model.mutate import _progress_now as _progress_now
from orcsy.tasks.model.mutate import _section_marker as _section_marker
from orcsy.tasks.model.mutate import _set_frontmatter_field as _set_frontmatter_field
from orcsy.tasks.model.mutate import _yaml_scalar as _yaml_scalar
from orcsy.tasks.model.mutate import append_body_section as append_body_section
from orcsy.tasks.model.mutate import append_progress as append_progress
from orcsy.tasks.model.mutate import append_task_dependencies as append_task_dependencies
from orcsy.tasks.model.mutate import archive_task_file as archive_task_file
from orcsy.tasks.model.mutate import increment_task_file_qa_round as increment_task_file_qa_round
from orcsy.tasks.model.mutate import increment_task_file_review_round as increment_task_file_review_round
from orcsy.tasks.model.mutate import remove_task_section as remove_task_section
from orcsy.tasks.model.mutate import set_task_file_approval_granted as set_task_file_approval_granted
from orcsy.tasks.model.mutate import set_task_file_assignee as set_task_file_assignee
from orcsy.tasks.model.mutate import set_task_file_block_notes as set_task_file_block_notes
from orcsy.tasks.model.mutate import set_task_file_block_reason as set_task_file_block_reason
from orcsy.tasks.model.mutate import set_task_file_dependencies as set_task_file_dependencies
from orcsy.tasks.model.mutate import set_task_file_order as set_task_file_order
from orcsy.tasks.model.mutate import set_task_file_resume as set_task_file_resume
from orcsy.tasks.model.mutate import set_task_file_review_pending as set_task_file_review_pending
from orcsy.tasks.model.mutate import set_task_file_status as set_task_file_status
from orcsy.tasks.model.mutate import upsert_task_section as upsert_task_section
from orcsy.tasks.model.original import _ORIGINAL_REQUIREMENT_STOP_MARKERS as _ORIGINAL_REQUIREMENT_STOP_MARKERS
from orcsy.tasks.model.original import MAX_ORIGINAL_REQUIREMENT_CHARS as MAX_ORIGINAL_REQUIREMENT_CHARS
from orcsy.tasks.model.original import extract_original_requirement as extract_original_requirement
from orcsy.tasks.model.original import task_original_requirement as task_original_requirement

__all__ = [
    "Task",
    "MAX_ORIGINAL_REQUIREMENT_CHARS",
    "append_progress",
    "append_task_dependencies",
    "collect_task_statuses",
    "detect_dependency_cycle",
    "evaluate_task_dependencies",
    "extract_original_requirement",
    "find_task_by_id",
    "increment_task_file_qa_round",
    "increment_task_file_review_round",
    "parse_task_file",
    "priority_rank",
    "read_dependency_overview",
    "read_done_summaries",
    "remove_task_section",
    "scan_tasks",
    "set_task_file_assignee",
    "set_task_file_block_reason",
    "set_task_file_block_notes",
    "set_task_file_dependencies",
    "set_task_file_order",
    "set_task_file_resume",
    "set_task_file_review_pending",
    "set_task_file_status",
    "task_original_requirement",
    "upsert_task_section",
]
