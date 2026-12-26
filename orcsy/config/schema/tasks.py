"""任务审批与任务评论配置。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from orcsy.config.schema.common import _cfg_bool, _cfg_int

# 任务审批到期动作（docs/design-task-comments-approval.md §2）
TASK_APPROVAL_TIMEOUT_ACTIONS = ("block", "reject", "remind")


@dataclass
class TaskApprovalConfig:
    """任务级人类审批门（roadmap #12）：任务在执行前挂起等人同意。

    enabled 是「未标注任务」的全局默认——任务 frontmatter 的
    requires_human_approval 显式 true/false 始终优先（任务标注 > 全局开关）。
    timeout_minutes=0 表示不超时，一直等到人工处理。
    """

    enabled: bool = False
    timeout_minutes: int = 0        # 0 = 不超时；1~10080
    timeout_action: str = "block"   # block / reject / remind


@dataclass
class TaskCommentsConfig:
    """任务评论区 @Agent 只读意见（roadmap #11）的并发与预算上限。"""

    enabled: bool = True
    max_concurrent: int = 2         # 全局在途 @Agent 运行数
    max_per_task: int = 1           # 单任务并发
    max_per_task_daily: int = 20    # 单任务每日 @Agent 运行上限
    max_turns: int = 8              # 单次只读探索轮数上限


def parse_task_approval_config(raw: Any) -> TaskApprovalConfig:
    """解析/校验 task_approval 配置（load_config 与看板保存共用）。"""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("task_approval 配置必须是字典（键值对）。")
    action = str(raw.get("timeout_action") or "block").strip().lower()
    if action not in TASK_APPROVAL_TIMEOUT_ACTIONS:
        raise ValueError(
            "task_approval.timeout_action 只能是 "
            + " / ".join(TASK_APPROVAL_TIMEOUT_ACTIONS))
    return TaskApprovalConfig(
        enabled=_cfg_bool(raw, "enabled", False, "task_approval"),
        timeout_minutes=_cfg_int(raw, "timeout_minutes", 0, 0, 10080,
                                 "task_approval"),
        timeout_action=action,
    )


def parse_task_comments_config(raw: Any) -> TaskCommentsConfig:
    """解析/校验 task_comments 配置（load_config 与看板保存共用）。"""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("task_comments 配置必须是字典（键值对）。")
    return TaskCommentsConfig(
        enabled=_cfg_bool(raw, "enabled", True, "task_comments"),
        max_concurrent=_cfg_int(raw, "max_concurrent", 2, 1, 8, "task_comments"),
        max_per_task=_cfg_int(raw, "max_per_task", 1, 1, 4, "task_comments"),
        max_per_task_daily=_cfg_int(raw, "max_per_task_daily", 20, 1, 500,
                                    "task_comments"),
        max_turns=_cfg_int(raw, "max_turns", 8, 1, 20, "task_comments"),
    )
