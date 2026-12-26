"""项目 Agent：负责一个项目的完整任务循环。

每轮 scan()：
1. 读取项目的 AGENT.md 指引（缺失时使用默认指引并告警）；
2. 扫描 tasks/ 目录，解析所有任务，按优先级排序；
3. 依次领取前 N 个 open 任务（尊重 assignee），交给 TaskExecutor 执行；
4. 依据执行结果回写任务文件状态（status / result 节）；审查门开启时任务
   完成先经独立审查 agent 合并前审查，通过才归档到 done/。
"""

from __future__ import annotations

from orcsy.agent.common import _CI_HEADING as _CI_HEADING
from orcsy.agent.common import _FRONTMATTER_RE as _FRONTMATTER_RE
from orcsy.agent.common import _PERMANENT_REVIEW_ERROR_RE as _PERMANENT_REVIEW_ERROR_RE
from orcsy.agent.common import _QUALITY_HEADING as _QUALITY_HEADING
from orcsy.agent.common import _RESULT_END as _RESULT_END
from orcsy.agent.common import _RESULT_HEADING as _RESULT_HEADING
from orcsy.agent.common import _RESULT_START as _RESULT_START
from orcsy.agent.common import _REVIEW_HEADING as _REVIEW_HEADING
from orcsy.agent.common import _RISK_HEADING as _RISK_HEADING
from orcsy.agent.common import _SECURITY_HEADING as _SECURITY_HEADING
from orcsy.agent.common import _now_str as _now_str
from orcsy.agent.common import _result_block as _result_block
from orcsy.agent.common import _strip_result_section as _strip_result_section
from orcsy.agent.common import parse_task_fresh as parse_task_fresh
from orcsy.agent.common import recover_interrupted_tasks as recover_interrupted_tasks
from orcsy.agent.core import AgentCoreMixin
from orcsy.agent.review import AgentReviewMixin
from orcsy.agent.writeback import AgentWritebackMixin


class ProjectAgent(AgentCoreMixin, AgentReviewMixin, AgentWritebackMixin):
    """一个项目一个实例；scan() 由调度器周期性调用。"""


__all__ = [
    "_RESULT_HEADING",
    "_RESULT_START",
    "_RESULT_END",
    "_strip_result_section",
    "_result_block",
    "_REVIEW_HEADING",
    "_CI_HEADING",
    "_QUALITY_HEADING",
    "_SECURITY_HEADING",
    "_RISK_HEADING",
    "_PERMANENT_REVIEW_ERROR_RE",
    "_FRONTMATTER_RE",
    "_now_str",
    "parse_task_fresh",
    "recover_interrupted_tasks",
    "ProjectAgent",
]
