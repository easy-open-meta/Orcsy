"""序列化辅助 AppState mixin（状态聚合与公开字段脱敏，从 state_core 拆出）。"""



from orcsy.config import (
    AgentProfileConfig,
    ProjectConfig,
    ProjectTeamConfig,
    iter_project_review_conflicts,
    resolve_project_team_members,
    resolve_review_llm,
    resolve_review_rounds,
    review_enabled_for,
)
from orcsy.tasks.model import Task
from orcsy.web.common import _mask_alert_url, mask_secret


class WebStateSerializersMixin:
    """AppState 的外发形态序列化与掩码辅助方法集。"""

    def _alerts_cfg_public(self) -> dict:
        """告警配置回显：密码/签名密钥/URL 只给掩码与 configured，供设置页三态保存。"""
        cfg = self.config.alerts
        email = cfg.email
        webhook = cfg.webhook
        password_masked = mask_secret(email.password)
        if not password_masked and email.password_ref:
            password_masked = "••••••••"
        secret_masked = mask_secret(webhook.secret)
        if not secret_masked and webhook.secret_ref:
            secret_masked = "••••••••"
        return {
            "enabled": cfg.enabled,
            "scan_seconds": cfg.scan_seconds,
            "max_per_minute": cfg.max_per_minute,
            "language": cfg.language,
            "email": {
                "enabled": email.enabled,
                "smtp_host": email.smtp_host,
                "smtp_port": email.smtp_port,
                "security": email.security,
                "username": email.username,
                "from": email.from_addr,
                "to": list(email.to),
                "subject_prefix": email.subject_prefix,
                "verify_tls": email.verify_tls,
                "timeout_seconds": email.timeout_seconds,
                "password_masked": password_masked,
                "password_configured": bool(email.password or email.password_ref),
            },
            "webhook": {
                "enabled": webhook.enabled,
                "verify_tls": webhook.verify_tls,
                "timeout_seconds": webhook.timeout_seconds,
                # 自定义头可能带 Authorization：只回键名 + 掩码值
                "headers": {str(k): mask_secret(str(v)) for k, v in webhook.headers.items()},
                "url_configured": bool(webhook.url),
                "url_masked": _mask_alert_url(webhook.url),
                "secret_masked": secret_masked,
                "secret_configured": bool(webhook.secret or webhook.secret_ref),
            },
            "rules": {
                kind: {
                    "enabled": rule.enabled,
                    "channels": list(rule.channels),
                    "cooldown_seconds": rule.cooldown_seconds,
                    "repeat_interval_seconds": rule.repeat_interval_seconds,
                    "max_repeats": rule.max_repeats,
                    "projects": list(rule.projects),
                    "priorities": list(rule.priorities),
                }
                for kind, rule in cfg.rules.items()
            },
        }

    @staticmethod
    def _provider_public(p) -> dict:
        """审批 Provider 的可外发形态：token/app_secret/callback_secret 只出掩码。"""
        out = {
            "type": p.type,
            "base_url": p.base_url,
            "project_id": p.project_id,
            "repo": p.repo,
            "app_id": p.app_id,
            "approval_code": p.approval_code,
            "app_key": p.app_key,
            "process_code": p.process_code,
            "originator_user_id": p.originator_user_id,
            "dept_id": p.dept_id,
            "form_widget_id": p.form_widget_id,
            "form_component_values": [dict(v) for v in p.form_component_values],
            "verify_tls": p.verify_tls,
            "timeout_seconds": p.timeout_seconds,
        }
        for field in ("token", "callback_secret", "app_secret"):
            value = str(getattr(p, field) or "")
            out[f"{field}_masked"] = mask_secret(value)
            out[f"{field}_configured"] = bool(value)
        return out

    @staticmethod
    def _project_llm_public(llm: dict | None) -> dict | None:
        """项目专属模型绑定的可外发形态：api_key 只出掩码与「已配置」标记（H2 同规则）。"""
        if not llm:
            return None
        out = {k: v for k, v in llm.items() if k != "api_key"}
        key = str(llm.get("api_key") or "")
        ref = str(llm.get("api_key_ref") or "")
        out["api_key_masked"] = mask_secret(key) if key else ("••••••••" if ref else "")
        out["api_key_configured"] = bool(key or ref)
        return out

    def _project_review_public(self, p: ProjectConfig) -> dict:
        """项目审查门的生效状态块（看板项目卡片/设置页展示用）。

        enabled_effective：项目覆盖后的开关；model_configured/effective_model：
        两级解析后的审查模型（api_key 只出掩码）；effective_max_rounds：两级
        解析后的返工上限；warning：互斥冲突提示（运行时守卫同源判定）。
        """
        cfg = self.config.review
        eff_llm = resolve_review_llm(cfg, p.review_llm,
                                     context=f"项目 {p.name} 的 review_llm")
        # 互斥冲突提示（与保存/加载校验同源判定）：项目级之外还含小组各启用
        # 成员的生效模型——成员撞名时该成员审查被运行期守卫跳过，这里须亮出来
        warning = "\n".join(iter_project_review_conflicts(
            self.config.llm, cfg, self.config.agent_profiles, self.config.tools, p))
        return {
            "enabled_effective": review_enabled_for(cfg, p),
            "model_configured": eff_llm is not None,
            "effective_model": eff_llm.model if eff_llm else "",
            "api_key_masked": mask_secret(str(eff_llm.api_key)) if eff_llm else "",
            "effective_max_rounds": resolve_review_rounds(cfg, p),
            "warning": warning,
        }

    @staticmethod
    def _repo_public(repo: dict | None) -> dict | None:
        """项目仓库绑定的可外发形态：token/密码只出掩码与「已配置」标记（H2 同规则）。"""
        if not repo:
            return None
        out = {k: v for k, v in repo.items() if k not in ("token", "password")}
        out["token_masked"] = mask_secret(str(repo.get("token") or ""))
        # token_ref 是 SecretStore 引用（非密钥），可外发供前端回传；已迁移时也视为已配置
        out["token_configured"] = bool(repo.get("token") or repo.get("token_ref"))
        out["password_masked"] = mask_secret(str(repo.get("password") or ""))
        out["password_configured"] = bool(repo.get("password"))
        return out

    def _task_sources_public(self, project: ProjectConfig, name: str) -> list[dict]:
        """项目任务源的可外发形态：剥离 credential_ref，只出「已配置凭据」标记与同步状态。"""
        out: list[dict] = []
        for src in (getattr(project, "task_sources", None) or []):
            item = {k: v for k, v in src.items() if k != "credential_ref"}
            item["credential_configured"] = bool(src.get("credential_ref"))
            item["sync"] = dict(self.scheduler.task_source_status.get(
                (name, str(src.get("id") or ""))) or {})
            out.append(item)
        return out

    @classmethod
    def _profile_public(cls, prof: AgentProfileConfig) -> dict:
        """全局 Agent 角色预设的可外发形态（api_key 脱敏）。"""
        return {
            "id": prof.id,
            "name": prof.name,
            "role": prof.role,
            "description": prof.description,
            "llm": cls._project_llm_public(prof.llm),
            "tools": prof.tools or None,
            "max_turns": prof.max_turns,
            "produces_code": prof.produces_code,
            "allow_test_scripts": prof.allow_test_scripts,
            "extra_prompt": prof.extra_prompt,
        }

    @classmethod
    def _team_public(cls, team: ProjectTeamConfig | None) -> dict | None:
        """项目小组编排的可外发形态（成员 api_key 脱敏）。"""
        if team is None:
            return None
        return {
            "enabled": team.enabled,
            "execution_mode": team.execution_mode,
            "max_qa_rounds": team.max_qa_rounds,
            "max_split_depth": team.max_split_depth,
            "chain_within_cycle": team.chain_within_cycle,
            "max_chain_steps_per_cycle": team.max_chain_steps_per_cycle,
            "fallback_role": team.fallback_role,
            "members": [
                {
                    "id": m.id,
                    "profile": m.profile,
                    "enabled": m.enabled,
                    "name": m.name,
                    "role": m.role,
                    "description": m.description,
                    "llm": cls._project_llm_public(m.llm),
                    "tools": m.tools or None,
                    "max_turns": m.max_turns,
                    "produces_code": m.produces_code,
                    "allow_test_scripts": m.allow_test_scripts,
                    "extra_prompt": m.extra_prompt,
                    # 成员级执行器覆盖：空串=继承项目；external 需引用顶层 harnesses
                    "runner": m.runner,
                    "harness": m.harness,
                }
                for m in team.members
            ],
        }

    def _team_members_effective(self, p: ProjectConfig) -> list[dict]:
        """项目小组已启用成员的生效摘要列表（供看板展示角色徽标与实际模型）。"""
        if not p.team or not p.team.enabled:
            return []
        resolved = resolve_project_team_members(
            p, self.config.agent_profiles, self.config.llm, self.config.tools
        )
        return [
            {
                "id": m["id"],
                "role": m["role"],
                "name": m["name"],
                "icon": m["icon"],
                "description": m["description"],
                "model": m["llm"].model,
                "provider": m["llm"].provider,
                "produces_code": m["produces_code"],
                "allow_test_scripts": m["allow_test_scripts"],
                "max_turns": m["max_turns"],
                # 生效执行器（成员覆盖 → 项目 → 只读角色强制 builtin 的最终结果）
                "runner": m.get("runner", ""),
                "harness": m.get("harness", ""),
            }
            for m in resolved.values()
        ]

    @staticmethod
    def _task_dict(t: Task, dep_info: dict | None = None) -> dict:
        out = {
            "id": t.id, "title": t.title, "priority": t.priority,
            "rank": t.rank, "status": t.status, "labels": t.labels,
            "assignee": t.assignee, "error": t.error,
            "file": str(t.path),
            "description": t.description[:2000],
            # 看板拖拽排序的手动序号；null = 未手动排过（显示回退状态→优先级）
            "order": t.order,
            # 审查门状态：任务卡片「待审查」徽标 + 审查轮数
            "review_pending": t.review_pending,
            "review_round": t.review_round,
            # 受阻原因：budget_exceeded / stale_lease
            "block_reason": t.block_reason,
            # 受阻原因全文：Agent 给出的完整说明，看板卡片直接展示
            "block_notes": t.block_notes,
            # 项目小组协同与 DAG 依赖字段
            "depends_on": list(t.depends_on),
            "parent_id": t.parent_id,
            "split_depth": t.split_depth,
            "qa_round": t.qa_round,
            "created_by": t.created_by,
            "created_at": t.created_at,
            "finished_at": t.finished_at,
            "manual_revision_minutes": t.manual_revision_minutes,
            # 执行前人工审批标注：true 必等 / false 必不等 / null 跟随全局开关
            "requires_human_approval": t.requires_human_approval,
        }
        if dep_info is not None:
            out["dep_state"] = dep_info["dep_state"]
            out["blocking_deps"] = dep_info["blocking_deps"]
            out["dep_done_count"] = dep_info["done_count"]
            out["dep_total_count"] = dep_info["total_deps"]
        else:
            out["dep_state"] = "ready"
            out["blocking_deps"] = []
            out["dep_done_count"] = len(t.depends_on)
            out["dep_total_count"] = len(t.depends_on)
        return out
