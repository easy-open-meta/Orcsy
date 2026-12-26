"""配置 schema 包（兼容门面）。

实现按领域拆入 common / projects / core / alerts / controls / approvals / tasks / app；
对外继续通过 `orcsy.config.schema` 使用原有 API。
"""

from __future__ import annotations

from orcsy.config.schema.alerts import ALERT_CHANNELS as ALERT_CHANNELS
from orcsy.config.schema.alerts import ALERT_RULE_DEFAULTS as ALERT_RULE_DEFAULTS
from orcsy.config.schema.alerts import ALERT_RULE_KINDS as ALERT_RULE_KINDS
from orcsy.config.schema.alerts import ALERT_SMTP_SECURITY as ALERT_SMTP_SECURITY
from orcsy.config.schema.alerts import AlertConfig as AlertConfig
from orcsy.config.schema.alerts import AlertEmailConfig as AlertEmailConfig
from orcsy.config.schema.alerts import AlertRuleConfig as AlertRuleConfig
from orcsy.config.schema.alerts import AlertWebhookConfig as AlertWebhookConfig
from orcsy.config.schema.alerts import _alert_list as _alert_list
from orcsy.config.schema.alerts import _alert_text as _alert_text
from orcsy.config.schema.alerts import _default_alert_rules as _default_alert_rules
from orcsy.config.schema.alerts import _parse_alert_email as _parse_alert_email
from orcsy.config.schema.alerts import _parse_alert_rule as _parse_alert_rule
from orcsy.config.schema.alerts import _parse_alert_webhook as _parse_alert_webhook
from orcsy.config.schema.alerts import parse_alerts_config as parse_alerts_config
from orcsy.config.schema.app import AppConfig as AppConfig
from orcsy.config.schema.approvals import _PROVIDER_SECRET_FIELDS as _PROVIDER_SECRET_FIELDS
from orcsy.config.schema.approvals import _RISK_LEVELS as _RISK_LEVELS
from orcsy.config.schema.approvals import _RISK_POLICIES as _RISK_POLICIES
from orcsy.config.schema.approvals import APPROVAL_PROVIDER_TYPES as APPROVAL_PROVIDER_TYPES
from orcsy.config.schema.approvals import ApprovalProviderConfig as ApprovalProviderConfig
from orcsy.config.schema.approvals import RiskApprovalConfig as RiskApprovalConfig
from orcsy.config.schema.approvals import _parse_storage_target as _parse_storage_target
from orcsy.config.schema.approvals import _provider_text as _provider_text
from orcsy.config.schema.approvals import parse_approval_providers as parse_approval_providers
from orcsy.config.schema.approvals import parse_approvers as parse_approvers
from orcsy.config.schema.approvals import parse_risk_approval_config as parse_risk_approval_config
from orcsy.config.schema.approvals import provider_to_yaml as provider_to_yaml
from orcsy.config.schema.approvals import resolve_commit_and_merge as resolve_commit_and_merge
from orcsy.config.schema.approvals import resolve_debug_hosts as resolve_debug_hosts
from orcsy.config.schema.approvals import resolve_git_author as resolve_git_author
from orcsy.config.schema.approvals import resolve_storage_target as resolve_storage_target
from orcsy.config.schema.approvals import resolve_worktree_isolation as resolve_worktree_isolation
from orcsy.config.schema.approvals import storage_target_to_yaml as storage_target_to_yaml
from orcsy.config.schema.common import _EMAIL_RE as _EMAIL_RE
from orcsy.config.schema.common import _LLM_FIELDS as _LLM_FIELDS
from orcsy.config.schema.common import BUILT_IN_ROLES as BUILT_IN_ROLES
from orcsy.config.schema.common import ROLE_PROMPT_TEMPLATES as ROLE_PROMPT_TEMPLATES
from orcsy.config.schema.common import VALID_AGENT_ROLES as VALID_AGENT_ROLES
from orcsy.config.schema.common import VALID_TEAM_EXECUTION_MODES as VALID_TEAM_EXECUTION_MODES
from orcsy.config.schema.common import TaskStatus as TaskStatus
from orcsy.config.schema.common import _cfg_bool as _cfg_bool
from orcsy.config.schema.common import _cfg_int as _cfg_int
from orcsy.config.schema.common import _get_role_templates as _get_role_templates
from orcsy.config.schema.controls import _OPERATION_DEFAULT_RULES as _OPERATION_DEFAULT_RULES
from orcsy.config.schema.controls import LSP_LANGUAGES as LSP_LANGUAGES
from orcsy.config.schema.controls import MAX_MASKING_PATTERN_LEN as MAX_MASKING_PATTERN_LEN
from orcsy.config.schema.controls import MAX_MASKING_PATTERNS as MAX_MASKING_PATTERNS
from orcsy.config.schema.controls import OPERATION_DECISIONS as OPERATION_DECISIONS
from orcsy.config.schema.controls import OPERATION_RISKS as OPERATION_RISKS
from orcsy.config.schema.controls import WINDOWS_SANDBOX_MODES as WINDOWS_SANDBOX_MODES
from orcsy.config.schema.controls import WINDOWS_SANDBOX_NETWORK_MODES as WINDOWS_SANDBOX_NETWORK_MODES
from orcsy.config.schema.controls import CodeGraphConfig as CodeGraphConfig
from orcsy.config.schema.controls import CommandsConfig as CommandsConfig
from orcsy.config.schema.controls import EnvConfig as EnvConfig
from orcsy.config.schema.controls import ExecSandboxConfig as ExecSandboxConfig
from orcsy.config.schema.controls import LspConfig as LspConfig
from orcsy.config.schema.controls import MaskingConfig as MaskingConfig
from orcsy.config.schema.controls import OperationPolicyConfig as OperationPolicyConfig
from orcsy.config.schema.controls import PermissionsConfig as PermissionsConfig
from orcsy.config.schema.controls import ReplanConfig as ReplanConfig
from orcsy.config.schema.controls import ToolsConfig as ToolsConfig
from orcsy.config.schema.controls import TransactionalSandboxConfig as TransactionalSandboxConfig
from orcsy.config.schema.controls import WindowsSandboxConfig as WindowsSandboxConfig
from orcsy.config.schema.controls import resolve_code_graph as resolve_code_graph
from orcsy.config.schema.controls import resolve_replan as resolve_replan
from orcsy.config.schema.controls import validate_allowed_hosts as validate_allowed_hosts
from orcsy.config.schema.controls import validate_code_graph as validate_code_graph
from orcsy.config.schema.controls import validate_code_graph_override as validate_code_graph_override
from orcsy.config.schema.controls import validate_env_vars as validate_env_vars
from orcsy.config.schema.controls import validate_exec_sandbox as validate_exec_sandbox
from orcsy.config.schema.controls import validate_lsp as validate_lsp
from orcsy.config.schema.controls import validate_masking_patterns as validate_masking_patterns
from orcsy.config.schema.controls import validate_operation_policy as validate_operation_policy
from orcsy.config.schema.controls import validate_permission_mode as validate_permission_mode
from orcsy.config.schema.controls import validate_replan as validate_replan
from orcsy.config.schema.controls import validate_replan_override as validate_replan_override
from orcsy.config.schema.controls import validate_transactional_sandbox as validate_transactional_sandbox
from orcsy.config.schema.controls import validate_windows_sandbox as validate_windows_sandbox
from orcsy.config.schema.core import _REVIEW_LLM_FIELDS as _REVIEW_LLM_FIELDS
from orcsy.config.schema.core import DEFAULT_UPDATE_REPO as DEFAULT_UPDATE_REPO
from orcsy.config.schema.core import LOCAL_DEBUG_BROWSERS as LOCAL_DEBUG_BROWSERS
from orcsy.config.schema.core import AgentProfileConfig as AgentProfileConfig
from orcsy.config.schema.core import ArchiveConfig as ArchiveConfig
from orcsy.config.schema.core import BackupConfig as BackupConfig
from orcsy.config.schema.core import BudgetConfig as BudgetConfig
from orcsy.config.schema.core import EgressConfig as EgressConfig
from orcsy.config.schema.core import GitConfig as GitConfig
from orcsy.config.schema.core import LLMConfig as LLMConfig
from orcsy.config.schema.core import LocalDebugConfig as LocalDebugConfig
from orcsy.config.schema.core import LoggingConfig as LoggingConfig
from orcsy.config.schema.core import MirrorsConfig as MirrorsConfig
from orcsy.config.schema.core import NotifyConfig as NotifyConfig
from orcsy.config.schema.core import ProjectTeamConfig as ProjectTeamConfig
from orcsy.config.schema.core import ResilienceConfig as ResilienceConfig
from orcsy.config.schema.core import ReviewConfig as ReviewConfig
from orcsy.config.schema.core import RunLogConfig as RunLogConfig
from orcsy.config.schema.core import SchedulerConfig as SchedulerConfig
from orcsy.config.schema.core import StorageTargetConfig as StorageTargetConfig
from orcsy.config.schema.core import SubagentConfig as SubagentConfig
from orcsy.config.schema.core import TeamMemberConfig as TeamMemberConfig
from orcsy.config.schema.core import UpdateConfig as UpdateConfig
from orcsy.config.schema.core import WebConfig as WebConfig
from orcsy.config.schema.projects import CIStepConfig as CIStepConfig
from orcsy.config.schema.projects import ProjectCIConfig as ProjectCIConfig
from orcsy.config.schema.projects import ProjectConfig as ProjectConfig
from orcsy.config.schema.projects import ProjectQualityConfig as ProjectQualityConfig
from orcsy.config.schema.projects import ci_to_yaml as ci_to_yaml
from orcsy.config.schema.projects import quality_to_yaml as quality_to_yaml
from orcsy.config.schema.projects import validate_harnesses as validate_harnesses
from orcsy.config.schema.projects import validate_project_ci as validate_project_ci
from orcsy.config.schema.projects import validate_project_quality as validate_project_quality
from orcsy.config.schema.tasks import TASK_APPROVAL_TIMEOUT_ACTIONS as TASK_APPROVAL_TIMEOUT_ACTIONS
from orcsy.config.schema.tasks import TaskApprovalConfig as TaskApprovalConfig
from orcsy.config.schema.tasks import TaskCommentsConfig as TaskCommentsConfig
from orcsy.config.schema.tasks import parse_task_approval_config as parse_task_approval_config
from orcsy.config.schema.tasks import parse_task_comments_config as parse_task_comments_config

__all__ = [
    "ALERT_CHANNELS",
    "ALERT_RULE_DEFAULTS",
    "ALERT_RULE_KINDS",
    "ALERT_SMTP_SECURITY",
    "APPROVAL_PROVIDER_TYPES",
    "AgentProfileConfig",
    "AlertConfig",
    "AlertEmailConfig",
    "AlertRuleConfig",
    "AlertWebhookConfig",
    "AppConfig",
    "ApprovalProviderConfig",
    "ArchiveConfig",
    "BUILT_IN_ROLES",
    "BackupConfig",
    "BudgetConfig",
    "CIStepConfig",
    "CodeGraphConfig",
    "CommandsConfig",
    "DEFAULT_UPDATE_REPO",
    "EgressConfig",
    "EnvConfig",
    "ExecSandboxConfig",
    "GitConfig",
    "LLMConfig",
    "LOCAL_DEBUG_BROWSERS",
    "LSP_LANGUAGES",
    "LocalDebugConfig",
    "LoggingConfig",
    "LspConfig",
    "MAX_MASKING_PATTERNS",
    "MAX_MASKING_PATTERN_LEN",
    "MaskingConfig",
    "MirrorsConfig",
    "NotifyConfig",
    "OPERATION_DECISIONS",
    "OPERATION_RISKS",
    "OperationPolicyConfig",
    "PermissionsConfig",
    "ProjectCIConfig",
    "ProjectConfig",
    "ProjectQualityConfig",
    "ProjectTeamConfig",
    "ROLE_PROMPT_TEMPLATES",
    "ReplanConfig",
    "ResilienceConfig",
    "ReviewConfig",
    "RiskApprovalConfig",
    "RunLogConfig",
    "SchedulerConfig",
    "StorageTargetConfig",
    "SubagentConfig",
    "TASK_APPROVAL_TIMEOUT_ACTIONS",
    "TaskApprovalConfig",
    "TaskCommentsConfig",
    "TaskStatus",
    "TeamMemberConfig",
    "ToolsConfig",
    "TransactionalSandboxConfig",
    "UpdateConfig",
    "VALID_AGENT_ROLES",
    "VALID_TEAM_EXECUTION_MODES",
    "WINDOWS_SANDBOX_MODES",
    "WINDOWS_SANDBOX_NETWORK_MODES",
    "WebConfig",
    "WindowsSandboxConfig",
    "_EMAIL_RE",
    "_LLM_FIELDS",
    "_OPERATION_DEFAULT_RULES",
    "_PROVIDER_SECRET_FIELDS",
    "_REVIEW_LLM_FIELDS",
    "_RISK_LEVELS",
    "_RISK_POLICIES",
    "_alert_list",
    "_alert_text",
    "_cfg_bool",
    "_cfg_int",
    "_default_alert_rules",
    "_get_role_templates",
    "_parse_alert_email",
    "_parse_alert_rule",
    "_parse_alert_webhook",
    "_parse_storage_target",
    "_provider_text",
    "ci_to_yaml",
    "parse_alerts_config",
    "parse_approval_providers",
    "parse_approvers",
    "parse_risk_approval_config",
    "parse_task_approval_config",
    "parse_task_comments_config",
    "provider_to_yaml",
    "quality_to_yaml",
    "resolve_code_graph",
    "resolve_commit_and_merge",
    "resolve_debug_hosts",
    "resolve_git_author",
    "resolve_replan",
    "resolve_storage_target",
    "resolve_worktree_isolation",
    "storage_target_to_yaml",
    "validate_allowed_hosts",
    "validate_code_graph",
    "validate_code_graph_override",
    "validate_env_vars",
    "validate_exec_sandbox",
    "validate_harnesses",
    "validate_lsp",
    "validate_masking_patterns",
    "validate_operation_policy",
    "validate_permission_mode",
    "validate_project_ci",
    "validate_project_quality",
    "validate_replan",
    "validate_replan_override",
    "validate_transactional_sandbox",
    "validate_windows_sandbox",
]
