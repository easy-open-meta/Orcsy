"""配置保存时的 YAML 结构序列化辅助。"""

from __future__ import annotations

from typing import Any

from orcsy.config.schema import (
    AgentProfileConfig,
    AlertConfig,
    LLMConfig,
    ProjectTeamConfig,
)


def profile_to_yaml(prof: AgentProfileConfig) -> dict:
    d: dict = {"name": prof.name, "role": prof.role}
    if prof.description:
        d["description"] = prof.description
    if prof.llm:
        d["llm"] = dict(prof.llm)
    if prof.tools:
        d["tools"] = dict(prof.tools)
    if prof.max_turns is not None:
        d["max_turns"] = prof.max_turns
    if prof.produces_code is not None:
        d["produces_code"] = prof.produces_code
    if prof.allow_test_scripts:
        d["allow_test_scripts"] = True
    if prof.extra_prompt:
        d["extra_prompt"] = prof.extra_prompt
    return d


def team_to_yaml(team: ProjectTeamConfig) -> dict:
    members = []
    for m in team.members:
        md: dict = {"id": m.id, "enabled": m.enabled}
        if m.profile:
            md["profile"] = m.profile
        if m.name:
            md["name"] = m.name
        if m.role:
            md["role"] = m.role
        if m.description:
            md["description"] = m.description
        if m.llm:
            md["llm"] = dict(m.llm)
        if m.tools:
            md["tools"] = dict(m.tools)
        if m.max_turns is not None:
            md["max_turns"] = m.max_turns
        if m.produces_code is not None:
            md["produces_code"] = m.produces_code
        if m.allow_test_scripts is not None:
            md["allow_test_scripts"] = m.allow_test_scripts
        if m.extra_prompt:
            md["extra_prompt"] = m.extra_prompt
        if m.runner:
            md["runner"] = m.runner
        if m.harness:
            md["harness"] = m.harness
        members.append(md)
    out: dict = {
        "enabled": team.enabled,
        "execution_mode": team.execution_mode,
        "max_qa_rounds": team.max_qa_rounds,
        "max_split_depth": team.max_split_depth,
        "chain_within_cycle": team.chain_within_cycle,
        "max_chain_steps_per_cycle": team.max_chain_steps_per_cycle,
    }
    if team.fallback_role:
        out["fallback_role"] = team.fallback_role
    out["members"] = members
    return out


def _llm_to_yaml(llm: LLMConfig | None) -> dict[str, Any] | None:
    """Serialize LLM config; never write api_key when an OS secret ref exists."""
    if llm is None:
        return None
    out = {
        "provider": llm.provider,
        "base_url": llm.base_url, "model": llm.model,
        "temperature": llm.temperature, "max_tokens": llm.max_tokens,
        "max_context_tokens": llm.max_context_tokens,
        "enable_thinking": llm.enable_thinking,
        "timeout_seconds": llm.timeout_seconds,
        "retry_count": llm.retry_count,
        "retry_cooldown_seconds": llm.retry_cooldown_seconds,
        "extra_body": dict(llm.extra_body),
        "tool_protocol": llm.tool_protocol,
    }
    if llm.reasoning_effort:
        out["reasoning_effort"] = llm.reasoning_effort
    if llm.api_key_ref:
        out["api_key_ref"] = llm.api_key_ref
    else:
        out["api_key"] = llm.api_key
    return out


def alert_to_yaml(a: AlertConfig) -> dict[str, Any]:
    """外部告警 → YAML 字典（写盘用；有 secret ref 时不写明文密码）。"""
    email: dict[str, Any] = {
        "enabled": a.email.enabled,
        "smtp_host": a.email.smtp_host,
        "smtp_port": a.email.smtp_port,
        "security": a.email.security,
        "username": a.email.username,
        "from": a.email.from_addr,
        "to": list(a.email.to),
        "subject_prefix": a.email.subject_prefix,
        "verify_tls": a.email.verify_tls,
        "timeout_seconds": a.email.timeout_seconds,
    }
    if a.email.password_ref:
        email["password_ref"] = a.email.password_ref
    elif a.email.password:
        email["password"] = a.email.password
    webhook: dict[str, Any] = {
        "enabled": a.webhook.enabled,
        "url": a.webhook.url,
        "verify_tls": a.webhook.verify_tls,
        "timeout_seconds": a.webhook.timeout_seconds,
        "headers": dict(a.webhook.headers),
    }
    if a.webhook.secret_ref:
        webhook["secret_ref"] = a.webhook.secret_ref
    elif a.webhook.secret:
        webhook["secret"] = a.webhook.secret
    rules = {
        kind: {
            "enabled": r.enabled,
            "channels": list(r.channels),
            "cooldown_seconds": r.cooldown_seconds,
            "repeat_interval_seconds": r.repeat_interval_seconds,
            "max_repeats": r.max_repeats,
            "projects": list(r.projects),
            "priorities": list(r.priorities),
        }
        for kind, r in a.rules.items()
    }
    return {
        "enabled": a.enabled,
        "scan_seconds": a.scan_seconds,
        "max_per_minute": a.max_per_minute,
        "language": a.language,
        "email": email,
        "webhook": webhook,
        "rules": rules,
    }
