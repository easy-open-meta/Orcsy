"""单任务执行器：准备环境 → Agent 工具循环改代码 → 依据结论提交/回写状态。

git 项目的执行流程：
1. 在 <项目根>/.worktree-arranger 创建/复用独立 worktree（隔离 Agent 的改动）；
2. Agent 通过工具（list_dir/read_file/write_file/edit_file/grep/run_command）
   在 worktree 里探索与修改代码，最后调用 finish 给出结论；
3. action=completed 时：worktree 先 commit 到 arranger/<name> 工作分支 →
   （审查门开启时）独立审查 agent 合并前审查，通过才 merge → push（如有远端）；
   审查不通过不合并且不清 worktree（返工从分支尖续作）；
   blocked/cannot_do 时：丢弃 worktree 变更，主仓库任务状态置为 blocked。
非 git 项目：Agent 直接在项目目录工作，只回写任务状态，不提交。

实现按职责拆分为 setup / lifecycle / loop 三个 mixin，外加 gates / review /
risk / records 领域 mixin；本模块只保留组合类与对外导出。
"""

from __future__ import annotations

from orcsy.executor.gates import ExecutorGatesMixin
from orcsy.executor.lifecycle import ExecutorLifecycleMixin
from orcsy.executor.loop import ExecutorLoopMixin
from orcsy.executor.records import ExecutorRecordsMixin
from orcsy.executor.review import ExecutorReviewMixin
from orcsy.executor.risk import ExecutorRiskMixin
from orcsy.executor.setup import ExecutorSetupMixin
from orcsy.executor.types import BLOCKING_BUG_SEVERITIES as BLOCKING_BUG_SEVERITIES
from orcsy.executor.types import READONLY_VERIFY_ROLES as READONLY_VERIFY_ROLES
from orcsy.executor.types import TaskResult as TaskResult
from orcsy.executor.types import _bug_gate as _bug_gate
from orcsy.executor.types import _RouteRejected as _RouteRejected
from orcsy.llm import LLMClient as LLMClient
from orcsy.security.approvals import get_manager as get_manager


class TaskExecutor(
    ExecutorSetupMixin,
    ExecutorLifecycleMixin,
    ExecutorLoopMixin,
    ExecutorGatesMixin,
    ExecutorReviewMixin,
    ExecutorRiskMixin,
    ExecutorRecordsMixin,
):
    """组合各领域 mixin 的单任务执行器。"""


__all__ = [
    "TaskExecutor",
    "READONLY_VERIFY_ROLES",
    "BLOCKING_BUG_SEVERITIES",
    "_RouteRejected",
    "_bug_gate",
    "TaskResult",
]
