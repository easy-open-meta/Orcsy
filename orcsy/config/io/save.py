"""配置保存（字段顺序固定、注释头一致）。"""

from __future__ import annotations

import yaml

from orcsy.config.io.migrate import CONFIG_VERSION
from orcsy.config.io.yaml_format import _llm_to_yaml, alert_to_yaml, profile_to_yaml, team_to_yaml
from orcsy.config.schema import (
    AppConfig,
    ci_to_yaml,
    provider_to_yaml,
    quality_to_yaml,
    storage_target_to_yaml,
)


def save_config(cfg: AppConfig) -> None:
    """把配置对象写回 config.yaml（保留注释做不到，字段顺序固定）。"""
    src = cfg.source_path
    if src is None:
        raise ValueError("配置文件来源未知，无法保存")
    doc = {
        "config_version": CONFIG_VERSION,
        # LLM 配置；存在 api_key_ref 时不写明文 api_key
        "llm": _llm_to_yaml(cfg.llm),
        "scheduler": {
            "interval_seconds": cfg.scheduler.interval_seconds,
            "max_parallel_agents": cfg.scheduler.max_parallel_agents,
            "run_once": cfg.scheduler.run_once,
        },
        "logging": {"level": cfg.logging.level, "file": cfg.logging.file,
                    "retention_days": cfg.logging.retention_days,
                    "max_total_mb": cfg.logging.max_total_mb},
        # 运行台账（V1-R1）：整体写回，漏写会在看板任意保存时静默重置回默认
        "runlog": {"enabled": cfg.runlog.enabled,
                   **({"dir": cfg.runlog.dir} if cfg.runlog.dir else {}),
                   "retention_days": cfg.runlog.retention_days,
                   "max_total_mb": cfg.runlog.max_total_mb},
        # 预算硬闸：整体写回，漏写会在看板任意保存时静默重置
        "budget": {
            "enabled": cfg.budget.enabled,
            "max_tokens_per_task": cfg.budget.max_tokens_per_task,
            "max_tokens_per_project_per_day": cfg.budget.max_tokens_per_project_per_day,
            "max_cost_per_task_cny": cfg.budget.max_cost_per_task_cny,
            "usd_to_cny": cfg.budget.usd_to_cny,
            "usd_to_cny_source": cfg.budget.usd_to_cny_source,
            "prices": {k: dict(v) for k, v in cfg.budget.prices.items()},
        },
        # 熔断停机（V1-R4）：整体写回
        "resilience": {
            "enabled": cfg.resilience.enabled,
            "max_consecutive_failures": cfg.resilience.max_consecutive_failures,
            "window_minutes": cfg.resilience.window_minutes,
            "max_failure_rate": cfg.resilience.max_failure_rate,
            "min_samples": cfg.resilience.min_samples,
            "auto_resume": cfg.resilience.auto_resume,
        },
        # 统一出口白名单：整体写回，漏写会被看板任意保存静默重置
        "egress": {
            "mode": cfg.egress.mode,
            "extra_hosts": list(cfg.egress.extra_hosts),
            "audit": cfg.egress.audit,
        },
        "web": {
            "host": cfg.web.host, "port": cfg.web.port,
            "open_browser": cfg.web.open_browser,
            "auth_password": cfg.web.auth_password,
            **({"api_keys": list(cfg.web.api_keys)} if cfg.web.api_keys else {}),
            **({"cors_origins": list(cfg.web.cors_origins)} if cfg.web.cors_origins != ["*"] else {}),
            # 移动端远程访问：受信任代理与公网地址必须一起写回，否则看板
            # 任意保存会把用户配置静默重置回默认（同 update/notify 教训）
            **({"trusted_proxies": list(cfg.web.trusted_proxies)}
               if cfg.web.trusted_proxies != ["127.0.0.1", "::1"] else {}),
            **({"public_url": cfg.web.public_url} if cfg.web.public_url else {}),
        },
        # 全局工具开关：只落盘显式关闭/开启的项（空 dict = 全默认启用）
        "tools": dict(cfg.tools.enabled),
        # 命令白名单开关：只落盘显式禁用/启用的项（空 dict = 默认全放行）
        "commands": dict(cfg.commands.enabled),
        # Agent 子进程环境变量（代理/镜像）：整体落盘（空 dict = 不注入）；
        # path_autofix 必须一起写回——漏写会在看板任意保存时静默重置为关
        #（同 update 节漏写的教训）
        "env": {"vars": dict(cfg.env.vars),
                "path_autofix": cfg.env.path_autofix},
        # 镜像源管理：用户添加源 + 禁用清单（测速结果在边车 JSON，不落这里）
        "mirrors": {"custom": {k: list(v) for k, v in cfg.mirrors.custom.items()},
                    "disabled": list(cfg.mirrors.disabled)},
        "permissions": {"mode": cfg.permissions.mode,
                        "timeout_minutes": cfg.permissions.timeout_minutes},
        # 操作级风险策略（SEC-02）：整体写回，漏写会在看板保存时重置为默认
        "operation_policy": {
            "enabled": cfg.operation_policy.enabled,
            "rules": dict(cfg.operation_policy.rules),
            "deny_patterns": list(cfg.operation_policy.deny_patterns),
        },
        # 最小权限执行层（SEC-03）：环境净化 + 可选沙箱前缀
        "exec_sandbox": {
            "enabled": cfg.exec_sandbox.enabled,
            "scrub_env": cfg.exec_sandbox.scrub_env,
            "env_deny_patterns": list(cfg.exec_sandbox.env_deny_patterns),
            "env_allow": list(cfg.exec_sandbox.env_allow),
            "command_prefix": list(cfg.exec_sandbox.command_prefix),
            "windows": {
                "enabled": cfg.exec_sandbox.windows.enabled,
                "profile": cfg.exec_sandbox.windows.profile,
                "grant_project_acl": cfg.exec_sandbox.windows.grant_project_acl,
                "grant_paths": list(cfg.exec_sandbox.windows.grant_paths),
                "job_memory_mb": cfg.exec_sandbox.windows.job_memory_mb,
                "job_process_limit": cfg.exec_sandbox.windows.job_process_limit,
                "mode": cfg.exec_sandbox.windows.mode,
                "localuser_name": cfg.exec_sandbox.windows.localuser_name,
                "network_mode": cfg.exec_sandbox.windows.network_mode,
                "network_allow": list(cfg.exec_sandbox.windows.network_allow),
            },
        },
        "transactional_sandbox": {
            "enabled": cfg.transactional_sandbox.enabled,
            "mode": cfg.transactional_sandbox.mode,
            "rollback_on": list(cfg.transactional_sandbox.rollback_on),
        },
        "code_graph": {
            "enabled": cfg.code_graph.enabled,
            "max_files": cfg.code_graph.max_files,
            "max_file_kb": cfg.code_graph.max_file_kb,
        },
        "lsp": {
            "enabled": cfg.lsp.enabled,
            "timeout_seconds": cfg.lsp.timeout_seconds,
            "max_results": cfg.lsp.max_results,
            "languages": list(cfg.lsp.languages),
        },
        "replan": {
            "enabled": cfg.replan.enabled,
            "max_replans": cfg.replan.max_replans,
            "time_multiplier": cfg.replan.time_multiplier,
        },
        # 自更新源必须一起写回：此前漏写，看板任意一次保存都会把
        # 用户填的 update.repo/token 从 config.yaml 里静默抹掉
        "update": {"repo": cfg.update.repo, "token": cfg.update.token,
                   "auto_check": cfg.update.auto_check,
                   "channel": cfg.update.channel},
        # 任务结束提醒开关必须一起写回：漏写会在看板任意保存时静默
        # 重置为默认全开（同 update 节漏写的教训）
        "notify": {"sound": cfg.notify.sound, "system": cfg.notify.system},
        # 外部告警（邮件 / Webhook）整体写回：漏写会在看板任意保存时静默
        # 重置为默认关闭（同 update/notify 教训）
        "alerts": alert_to_yaml(cfg.alerts),
        # 数据脱敏配置整体写回（同 update/notify 教训：漏写会被看板任意
        # 保存静默重置回默认）
        "masking": {
            "enabled": cfg.masking.enabled,
            "enhanced_rules": cfg.masking.enhanced_rules,
            "custom_patterns": list(cfg.masking.custom_patterns),
        },
        # 任务审查（Review Agent）配置整体写回：漏写会在看板任意保存时
        # 静默重置（llm=None = 审查未启用默认态；同 update/notify 教训）
        "review": {
            "enabled": cfg.review.enabled,
            "llm": _llm_to_yaml(cfg.review.llm),
            "max_turns": cfg.review.max_turns,
            "max_review_rounds": cfg.review.max_review_rounds,
            "allow_test_commands": cfg.review.allow_test_commands,
            "squash_merge": cfg.review.squash_merge,
            "security_enabled": cfg.review.security_enabled,
            "security_fail_on": cfg.review.security_fail_on,
            "max_issues": cfg.review.max_issues,
            "require_evidence": cfg.review.require_evidence,
            "require_rework_verification": cfg.review.require_rework_verification,
            "verify_repro": cfg.review.verify_repro,
        },
        # 子代理并发预算（漏写会被看板任意保存静默重置回默认 4/自适应开）
        "subagent": {
            "max_parallel": cfg.subagent.max_parallel,
            "adaptive": cfg.subagent.adaptive,
        },
        # 本地调试配置整体写回
        "local_debug": {
            "browser": cfg.local_debug.browser,
            "browser_executable": cfg.local_debug.browser_executable,
            "headless": cfg.local_debug.headless,
            "allowed_hosts": list(cfg.local_debug.allowed_hosts),
            "navigation_timeout_seconds": cfg.local_debug.navigation_timeout_seconds,
            "service_ready_timeout_seconds": cfg.local_debug.service_ready_timeout_seconds,
            "max_services": cfg.local_debug.max_services,
            "artifacts_retention_days": cfg.local_debug.artifacts_retention_days,
        },
        # Git 自动化工作流配置
        "git": {
            "commit_and_merge": cfg.git.commit_and_merge,
            "author_name": cfg.git.author_name,
            "author_email": cfg.git.author_email,
        },
        # 存储目标注册表 + 配置备份 + 项目归档：整体写回（漏写会被看板任意
        # 保存静默重置，同 update/notify 教训）
        "storage_targets": {
            name: storage_target_to_yaml(t)
            for name, t in cfg.storage_targets.items()
        },
        "backup": {
            "enabled": cfg.backup.enabled,
            "target": cfg.backup.target,
            "keep_last": cfg.backup.keep_last,
            "schedule_enabled": cfg.backup.schedule_enabled,
            "schedule_interval": cfg.backup.schedule_interval,
            "schedule_unit": cfg.backup.schedule_unit,
        },
        "archive": {
            "enabled": cfg.archive.enabled,
            "target": cfg.archive.target,
            "include_runs": cfg.archive.include_runs,
            "keep_last": cfg.archive.keep_last,
        },
        # 外部审批 Provider 与 email↔Provider 身份映射（Phase 2）
        "approval_providers": {
            name: provider_to_yaml(p) for name, p in cfg.approval_providers.items()
        },
        "approvers": {
            email: dict(ids) for email, ids in cfg.approvers.items()
        },
        # 风险审批：整体写回（漏写会在看板任意保存时静默重置为默认关闭）
        "risk_approval": {
            "enabled": cfg.risk_approval.enabled,
            "policy": dict(cfg.risk_approval.policy),
            "timeout_minutes": cfg.risk_approval.timeout_minutes,
            "extra_high_risk_paths": list(cfg.risk_approval.extra_high_risk_paths),
            "provider": cfg.risk_approval.provider,
            "quorum": dict(cfg.risk_approval.quorum),
            "allowed_approvers": {
                level: list(emails)
                for level, emails in cfg.risk_approval.allowed_approvers.items()
            },
            "callback_url": cfg.risk_approval.callback_url,
            "poll_interval_seconds": cfg.risk_approval.poll_interval_seconds,
        },
        # 任务审批门 / 评论区 @Agent：整体写回（漏写会在看板任意保存时静默重置）
        "task_approval": {
            "enabled": cfg.task_approval.enabled,
            "timeout_minutes": cfg.task_approval.timeout_minutes,
            "timeout_action": cfg.task_approval.timeout_action,
        },
        "task_comments": {
            "enabled": cfg.task_comments.enabled,
            "max_concurrent": cfg.task_comments.max_concurrent,
            "max_per_task": cfg.task_comments.max_per_task,
            "max_per_task_daily": cfg.task_comments.max_per_task_daily,
            "max_turns": cfg.task_comments.max_turns,
        },
        "agent_profiles": {
            pid: profile_to_yaml(prof) for pid, prof in cfg.agent_profiles.items()
        },
        # 通用 Harness 注册表：整体写回（漏写会在看板保存时静默清空）
        "harnesses": {
            name: spec.to_dict() for name, spec in cfg.harnesses.items()
        },
        "projects": [
            {
                "name": p.name, "path": str(p.path), "enabled": p.enabled,
                "tasks_dir": p.tasks_dir, "guide_file": p.guide_file,
                "max_tasks_per_cycle": p.max_tasks_per_cycle,
                "max_agent_turns": p.max_agent_turns,
                **({"allowed_branch": p.allowed_branch} if p.allowed_branch else {}),
                **({"allowed_commands": p.allowed_commands} if p.allowed_commands else {}),
                **({"premerge_test_enabled": True} if p.premerge_test_enabled else {}),
                **({"premerge_test_command": p.premerge_test_command}
                   if p.premerge_test_command else {}),
                **({"ci": ci_to_yaml(p.ci)} if p.ci and (p.ci.enabled or p.ci.steps) else {}),
                **({"quality_gate": quality_to_yaml(p.quality_gate)}
                   if p.quality_gate and (p.quality_gate.enabled or p.quality_gate.exclude) else {}),
                **({"code_graph": p.code_graph} if p.code_graph else {}),
                **({"replan": p.replan} if p.replan else {}),
                **({"knowledge_refs": p.knowledge_refs}
                   if p.knowledge_refs is not None else {}),
                **({"llm": p.llm} if p.llm else {}),
                **({"review_enabled": p.review_enabled}
                   if p.review_enabled is not None else {}),
                **({"review_llm": p.review_llm} if p.review_llm else {}),
                **({"review_max_rounds": p.review_max_rounds}
                   if p.review_max_rounds is not None else {}),
                **({"debug_allowed_hosts": p.debug_allowed_hosts}
                   if p.debug_allowed_hosts is not None else {}),
                **({"commit_and_merge": p.commit_and_merge}
                   if p.commit_and_merge is not None else {}),
                **({"git_author_name": p.git_author_name}
                   if p.git_author_name is not None else {}),
                **({"git_author_email": p.git_author_email}
                   if p.git_author_email is not None else {}),
                **({"repo": p.repo} if p.repo else {}),
                **({"task_sources": p.task_sources} if p.task_sources is not None else {}),
                **({"tools": p.tools} if p.tools else {}),
                **({"permission_mode": p.permission_mode} if p.permission_mode else {}),
                **({"runner": p.runner} if p.runner != "builtin" else {}),
                **({"harness": p.harness} if p.harness else {}),
                **({"team": team_to_yaml(p.team)} if p.team else {}),
            }
            for p in cfg.projects
        ],
    }
    src.write_text(
        "# orcsy 配置（由看板自动保存）\n"
        + yaml.safe_dump(doc, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
