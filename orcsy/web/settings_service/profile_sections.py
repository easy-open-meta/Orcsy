"""Agent 预设、存储目标、备份/归档与外部审批/风险审批分块保存。（从 settings_service.save_settings 拆出）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from orcsy.config import (
    ArchiveConfig,
    BackupConfig,
    _parse_storage_target,
    iter_project_review_conflicts,
    parse_approval_providers,
    parse_approvers,
    parse_risk_approval_config,
    resolve_storage_target,
    validate_agent_profiles,
)
from orcsy.runtime.logging_setup import get_logger
from orcsy.security.secret_store import (
    get_secret_store,
    make_ref,
    prepare_llm_mapping,
)

if TYPE_CHECKING:
    from orcsy.web import AppState

log = get_logger("web")


def apply_profile_sections(state: AppState, data: dict) -> None:
    """Agent 预设、存储目标、备份/归档与外部审批/风险审批分块保存。"""
    # 全局 Agent 角色预设池（分块保存；llm.api_key 三态脱敏保护）
    if "agent_profiles" in data:
        profs_in = data.get("agent_profiles") or {}
        if not isinstance(profs_in, dict):
            raise ValueError("agent_profiles 必须是字典")
        cleaned_profs: dict = {}
        for pid, item in profs_in.items():
            if not isinstance(item, dict):
                raise ValueError(f"agent_profiles.{pid} 必须是字典")
            p_item = dict(item)
            old_prof = state.config.agent_profiles.get(pid)
            m_llm = p_item.get("llm")
            if isinstance(m_llm, dict):
                p_item["llm"] = prepare_llm_mapping(
                    dict(m_llm), make_ref("profile", pid, "llm"),
                    fallback=old_prof.llm if old_prof is not None else None,
                    store=get_secret_store())
            cleaned_profs[pid] = p_item
        new_profs = validate_agent_profiles(cleaned_profs, state.config.llm, context="agent_profiles")
        # 校验删除安全性：若已有启用的小组成员引用该预设，拒绝删除以防配置悬空
        for p in state.config.projects:
            if p.team:
                for m in p.team.members:
                    if m.profile and m.profile not in new_profs:
                        raise ValueError(
                            f"预设 '{m.profile}' 正被项目 '{p.name}' 的小组成员 '{m.id}' 引用，"
                            f"请先在项目设置中解绑该预设后再删除。"
                        )
        # 预设模型变更经成员继承链可能撞名审查模型：与 review 节同口径全项目复检
        for p in state.config.projects:
            conflicts = iter_project_review_conflicts(
                state.config.llm, state.config.review, new_profs,
                state.config.tools, p)
            if conflicts:
                raise ValueError("\n".join(conflicts))
        state.config.agent_profiles = new_profs

    # 存储目标注册表（分块保存；敏感字段三态：缺失保持/空清除/非空换新）
    if "storage_targets" in data:
        t_in = data.get("storage_targets") or {}
        if not isinstance(t_in, dict):
            raise ValueError("storage_targets 必须是字典")
        old_targets = state.config.storage_targets
        merged_targets: dict = {}
        for name, item in t_in.items():
            if not isinstance(item, dict):
                raise ValueError(f"storage_targets.{name} 必须是字典")
            merged = dict(item)
            old = old_targets.get(str(name))
            for secret in ("password", "access_key", "secret_key", "session_token"):
                if old is not None and secret not in merged:
                    merged[secret] = getattr(old, secret, "")
            merged_targets[str(name)] = merged
        state.config.storage_targets = {
            str(name): _parse_storage_target(str(name), raw)
            for name, raw in merged_targets.items()
        }

    # 配置备份目标：整体写回（漏写会被看板任意保存静默重置）
    if "backup" in data:
        b_raw = data.get("backup") or {}
        target = str(b_raw.get("target") or state.config.backup.target or "local")
        resolve_storage_target(state.config.storage_targets, target)
        state.config.backup = BackupConfig(
            enabled=bool(b_raw.get("enabled", state.config.backup.enabled)),
            target=target,
            keep_last=max(1, min(int(b_raw.get("keep_last", state.config.backup.keep_last)), 100)),
            schedule_enabled=bool(b_raw.get("schedule_enabled", state.config.backup.schedule_enabled)),
            schedule_interval=max(1, min(int(b_raw.get("schedule_interval", state.config.backup.schedule_interval)), 1000)),
            schedule_unit=str(b_raw.get("schedule_unit") or state.config.backup.schedule_unit or "days").lower(),
        )
        if state.config.backup.schedule_unit not in ("hours", "days", "weeks", "months"):
            raise ValueError("backup.schedule_unit 只能是 hours / days / weeks / months")

    # 项目归档目标：整体写回
    if "archive" in data:
        a_raw = data.get("archive") or {}
        target = str(a_raw.get("target") or state.config.archive.target or "local")
        resolve_storage_target(state.config.storage_targets, target)
        state.config.archive = ArchiveConfig(
            enabled=bool(a_raw.get("enabled", state.config.archive.enabled)),
            target=target,
            include_runs=bool(a_raw.get("include_runs", state.config.archive.include_runs)),
            keep_last=max(1, min(int(a_raw.get("keep_last", state.config.archive.keep_last)), 100)),
        )

    # 外部审批 Provider / approvers / quorum 三项一起校验，全部成功才写回，
    # 避免「Provider 已删、quorum 复检失败」把配置留在半更新状态。
    new_providers = state.config.approval_providers
    new_approvers = state.config.approvers
    providers_changed = False
    if "approval_providers" in data:
        raw_providers = data.get("approval_providers") or {}
        if not isinstance(raw_providers, dict):
            raise ValueError("approval_providers 配置必须是字典（名称: 配置）。")
        merged: dict[str, dict] = {}
        for pname, item in raw_providers.items():
            if not isinstance(item, dict):
                raise ValueError(f"approval_providers.{pname} 必须是字典。")
            payload = dict(item)
            existing = state.config.approval_providers.get(str(pname))
            if existing is not None:
                for field in ("token", "callback_secret", "app_secret"):
                    if field not in payload:
                        payload[field] = getattr(existing, field)
            merged[str(pname)] = payload
        new_providers = parse_approval_providers(merged)
        providers_changed = True

    # approvers：email → Provider 身份；无密钥，整体替换
    if "approvers" in data:
        new_approvers = parse_approvers(data.get("approvers"))
        providers_changed = True

    # 风险审批：分块更新，缺省字段保持现值（策略/人数/白名单按等级合并）
    new_risk = state.config.risk_approval
    if "risk_approval" in data:
        r_raw = data.get("risk_approval") or {}
        if not isinstance(r_raw, dict):
            raise ValueError("risk_approval 配置必须是字典（键值对）。")
        current = state.config.risk_approval
        policy = dict(current.policy)
        if "policy" in r_raw:
            if not isinstance(r_raw["policy"], dict):
                raise ValueError("risk_approval.policy 必须是字典（low/medium/high）。")
            policy.update(r_raw["policy"])
        quorum = dict(current.quorum)
        if "quorum" in r_raw:
            if not isinstance(r_raw["quorum"], dict):
                raise ValueError("risk_approval.quorum 必须是字典（等级: 人数）。")
            quorum.update(r_raw["quorum"])
        allowed = {
            level: list(emails)
            for level, emails in current.allowed_approvers.items()
        }
        if "allowed_approvers" in r_raw:
            if not isinstance(r_raw["allowed_approvers"], dict):
                raise ValueError(
                    "risk_approval.allowed_approvers 必须是字典（等级: email 列表）。")
            allowed.update(r_raw["allowed_approvers"])
        new_risk = parse_risk_approval_config({
            "enabled": r_raw.get("enabled", current.enabled),
            "policy": policy,
            "timeout_minutes": r_raw.get("timeout_minutes", current.timeout_minutes),
            "extra_high_risk_paths": r_raw.get(
                "extra_high_risk_paths", current.extra_high_risk_paths),
            "provider": r_raw.get("provider", current.provider),
            "quorum": quorum,
            "allowed_approvers": allowed,
            "callback_url": r_raw.get("callback_url", current.callback_url),
            "poll_interval_seconds": r_raw.get(
                "poll_interval_seconds", current.poll_interval_seconds),
        }, providers=new_providers, approvers=new_approvers)
    elif providers_changed:
        # 只改 Provider/approvers 时也要复检现有 quorum 配置，避免删掉被引用的
        # Provider 或 email 后留下悬空配置。
        current = state.config.risk_approval
        new_risk = parse_risk_approval_config({
            "enabled": current.enabled,
            "policy": current.policy,
            "timeout_minutes": current.timeout_minutes,
            "extra_high_risk_paths": current.extra_high_risk_paths,
            "provider": current.provider,
            "quorum": current.quorum,
            "allowed_approvers": current.allowed_approvers,
            "callback_url": current.callback_url,
            "poll_interval_seconds": current.poll_interval_seconds,
        }, providers=new_providers, approvers=new_approvers)

    state.config.approval_providers = new_providers
    state.config.approvers = new_approvers
    state.config.risk_approval = new_risk
