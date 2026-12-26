"""TaskExecutor 公共类型与小型纯函数（从 orcsy/executor.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

from dataclasses import (
    dataclass,
    field,
)

from orcsy.config import TaskStatus

# 报 completed 属正常验收而非空转（与 QA 同语义）。Phase 2 新增 ui_critic / security。
READONLY_VERIFY_ROLES = ("qa", "ui_critic", "security")
# 会阻断本轮验收、必须等修复后回归的 Bug 级别；minor 只登记不阻塞。
BLOCKING_BUG_SEVERITIES = ("blocker", "major")


class _RouteRejected(Exception):
    """OBS-02：路由前能力检查拒绝执行（不进入 Agent 循环）。"""


def _bug_gate(role: str, action: str, bug_count: int,
              blocking: bool) -> str:
    """只读验证角色的收尾策略：返回 wait / done / ""（走常规分支）。

    - 有 Bug 但全部是 minor：登记后直接完成，不进入无限回归循环；
    - 有 blocker/major（或模型显式 wait_retest）：等待修复后回归；
    - 无 Bug 的 wait_retest 仍走 wait（由后续写回逻辑提示「未创建 Bug」）。
    """
    verify = role in READONLY_VERIFY_ROLES
    if bug_count and verify and not blocking and action in ("completed", "wait_retest"):
        return "done"
    if action == "wait_retest" or (verify and bug_count and action == "completed"):
        return "wait"
    return ""


@dataclass
class TaskResult:
    task_id: str
    outcome: TaskStatus            # done / blocked / cancelled
    summary: str = ""
    notes: str = ""
    commit: str = ""               # 生成的 commit 短哈希
    pushed: bool = False
    duration_seconds: float = 0.0
    llm_error: str = ""            # LLM/网络层面的错误（区别于业务 blocked）
    # 受阻原因：budget_exceeded / stale_lease；空 = 普通业务受阻
    block_reason: str = ""
    files_changed: list[str] = field(default_factory=list)
    turns: int = 0                 # Agent 工具循环轮数
    prompt_tokens: int = 0         # 输入 token 累计（各轮之和，含历史重发）
    completion_tokens: int = 0     # 输出 token 累计
    cached_tokens: int = 0         # 输入中命中 Provider 前缀缓存的 token
    cache_write_tokens: int = 0    # 写入 Provider 缓存的 token（Anthropic 等）
    # 审查门结论（合并前审查开启时非 None）；skipped = 未启用审查
    review: object | None = None
    # 合入前 CI 门禁 / 确定性质量门 / 独立安全审查结论（未配置/未执行为 None）
    ci: object | None = None
    quality: object | None = None
    security: object | None = None
    # 合入前风险评估（risk_approval 开启时非 None）与人工审批决定
    risk: object | None = None
    merge_approval: dict | None = None
    # 事务沙盒收口结果（SEC-01；未启用/无 worktree 时为空）
    transaction: dict = field(default_factory=dict)
    # 完成证据（P1）：变更文件、验证命令结果、截图、CI/质量门/审查结论汇总
    evidence: dict = field(default_factory=dict)
    # 审查阶段落下的 WIP 提交短哈希（审计可溯；未审查/无提交时为空）
    wip_commit: str = ""
    # 本次运行台账 run_id（允许 agent 在 run 结束后补写 replan_trigger 等事件）
    run_id: str = ""
    # 项目小组扩展结果字段
    role: str = ""
    agent_name: str = ""
    created_bugs: list[str] = field(default_factory=list)
    # 本轮是否登记了 blocker/major Bug（决定只读验证角色是否继续等待回归）
    blocking_bugs: bool = False
    wait_retest: bool = False
    reassigned_to: str = ""
    # 执行 Agent 对上一轮审查意见的申诉（finish.review_disputes；返工轮）
    review_disputes: list[dict] = field(default_factory=list)


__all__ = [
    "READONLY_VERIFY_ROLES",
    "BLOCKING_BUG_SEVERITIES",
    "_RouteRejected",
    "_bug_gate",
    "TaskResult",
]
