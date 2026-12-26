"""顶层 AppConfig 聚合。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from orcsy.config.schema.alerts import AlertConfig
from orcsy.config.schema.approvals import ApprovalProviderConfig, RiskApprovalConfig
from orcsy.config.schema.controls import (
    CodeGraphConfig,
    CommandsConfig,
    EnvConfig,
    ExecSandboxConfig,
    LspConfig,
    MaskingConfig,
    OperationPolicyConfig,
    PermissionsConfig,
    ReplanConfig,
    ToolsConfig,
    TransactionalSandboxConfig,
)
from orcsy.config.schema.core import (
    AgentProfileConfig,
    ArchiveConfig,
    BackupConfig,
    BudgetConfig,
    EgressConfig,
    GitConfig,
    LLMConfig,
    LocalDebugConfig,
    LoggingConfig,
    MirrorsConfig,
    NotifyConfig,
    ResilienceConfig,
    ReviewConfig,
    RunLogConfig,
    SchedulerConfig,
    StorageTargetConfig,
    SubagentConfig,
    UpdateConfig,
    WebConfig,
)
from orcsy.config.schema.projects import ProjectConfig
from orcsy.config.schema.tasks import TaskApprovalConfig, TaskCommentsConfig
from orcsy.integrations.harness import HarnessSpec


@dataclass
class AppConfig:
    llm: LLMConfig = field(default_factory=LLMConfig)
    scheduler: SchedulerConfig = field(default_factory=SchedulerConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    runlog: RunLogConfig = field(default_factory=RunLogConfig)
    budget: BudgetConfig = field(default_factory=BudgetConfig)
    resilience: ResilienceConfig = field(default_factory=ResilienceConfig)
    egress: EgressConfig = field(default_factory=EgressConfig)
    web: WebConfig = field(default_factory=WebConfig)
    update: UpdateConfig = field(default_factory=UpdateConfig)
    tools: ToolsConfig = field(default_factory=ToolsConfig)
    commands: CommandsConfig = field(default_factory=CommandsConfig)
    env: EnvConfig = field(default_factory=EnvConfig)
    permissions: PermissionsConfig = field(default_factory=PermissionsConfig)
    operation_policy: OperationPolicyConfig = field(default_factory=OperationPolicyConfig)
    exec_sandbox: ExecSandboxConfig = field(default_factory=ExecSandboxConfig)
    transactional_sandbox: TransactionalSandboxConfig = field(
        default_factory=TransactionalSandboxConfig)
    code_graph: CodeGraphConfig = field(default_factory=CodeGraphConfig)
    lsp: LspConfig = field(default_factory=LspConfig)
    replan: ReplanConfig = field(default_factory=ReplanConfig)
    notify: NotifyConfig = field(default_factory=NotifyConfig)
    alerts: AlertConfig = field(default_factory=AlertConfig)
    masking: MaskingConfig = field(default_factory=MaskingConfig)
    mirrors: MirrorsConfig = field(default_factory=MirrorsConfig)
    review: ReviewConfig = field(default_factory=ReviewConfig)
    subagent: SubagentConfig = field(default_factory=SubagentConfig)
    local_debug: LocalDebugConfig = field(default_factory=LocalDebugConfig)
    git: GitConfig = field(default_factory=GitConfig)
    backup: BackupConfig = field(default_factory=BackupConfig)
    archive: ArchiveConfig = field(default_factory=ArchiveConfig)
    approval_providers: dict[str, ApprovalProviderConfig] = field(default_factory=dict)
    approvers: dict[str, dict[str, str]] = field(default_factory=dict)
    risk_approval: RiskApprovalConfig = field(default_factory=RiskApprovalConfig)
    task_approval: TaskApprovalConfig = field(default_factory=TaskApprovalConfig)
    task_comments: TaskCommentsConfig = field(default_factory=TaskCommentsConfig)
    storage_targets: dict[str, StorageTargetConfig] = field(default_factory=dict)
    agent_profiles: dict[str, AgentProfileConfig] = field(default_factory=dict)
    # 通用 Harness 注册表（M1）：名字 → 启动契约；默认空 = 全部 builtin
    harnesses: dict[str, HarnessSpec] = field(default_factory=dict)
    projects: list[ProjectConfig] = field(default_factory=list)
    source_path: Path | None = None   # 配置文件来源（web 界面提示用户编辑位置）
