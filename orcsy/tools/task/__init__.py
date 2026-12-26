"""任务生命周期与拆单编排工具包（兼容门面）。

实现拆入 finish / create / bugs / delegation / definitions 子模块；
对外继续通过 `orcsy.tools.task` 使用原有 API。
"""

from __future__ import annotations

from orcsy.tools.task.bugs import tool_reassign_task as tool_reassign_task
from orcsy.tools.task.bugs import tool_report_bug as tool_report_bug
from orcsy.tools.task.create import tool_create_tasks as tool_create_tasks
from orcsy.tools.task.definitions import TASK_TOOLS as TASK_TOOLS
from orcsy.tools.task.delegation import tool_delegate_explore as tool_delegate_explore
from orcsy.tools.task.delegation import tool_post_task_comment as tool_post_task_comment
from orcsy.tools.task.delegation import tool_read_task_state as tool_read_task_state
from orcsy.tools.task.finish import _QA_REQUIREMENT_RE as _QA_REQUIREMENT_RE
from orcsy.tools.task.finish import FinishSignal as FinishSignal
from orcsy.tools.task.finish import _chat_author as _chat_author
from orcsy.tools.task.finish import _has_existing_enabled_qa_task as _has_existing_enabled_qa_task
from orcsy.tools.task.finish import _notify_reassign_to_chat as _notify_reassign_to_chat
from orcsy.tools.task.finish import _notify_split_to_chat as _notify_split_to_chat
from orcsy.tools.task.finish import _requirement_asks_qa as _requirement_asks_qa
from orcsy.tools.task.finish import log as log
from orcsy.tools.task.finish import tool_finish as tool_finish

__all__ = [
    "FinishSignal",
    "TASK_TOOLS",
    "tool_create_tasks",
    "tool_delegate_explore",
    "tool_finish",
    "tool_post_task_comment",
    "tool_read_task_state",
    "tool_reassign_task",
    "tool_report_bug",
]
