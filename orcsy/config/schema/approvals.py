"""审批 Provider、风险审批与存储/Git/调试解析。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from orcsy.config.schema.common import _EMAIL_RE
from orcsy.config.schema.core import GitConfig, LocalDebugConfig, StorageTargetConfig
from orcsy.config.schema.projects import ProjectConfig

APPROVAL_PROVIDER_TYPES = ("gitlab", "github", "feishu", "dingtalk", "fake")


_PROVIDER_SECRET_FIELDS = ("token", "callback_secret", "app_secret")


@dataclass
class ApprovalProviderConfig:
    """外部审批 Provider 的配置（一个具名实例对应一个审批系统）。"""

    type: str = "gitlab"
    base_url: str = ""
    project_id: str = ""          # GitLab
    repo: str = ""                # GitHub: owner/name
    token: str = ""               # GitLab/GitHub 访问令牌
    callback_secret: str = ""     # 回调 HMAC 共享密钥
    app_id: str = ""              # 飞书
    app_secret: str = ""          # 飞书 / 钉钉应用密钥
    approval_code: str = ""       # 飞书审批定义码
    app_key: str = ""             # 钉钉应用 key
    process_code: str = ""        # 钉钉审批模板码
    originator_user_id: str = ""  # 飞书 user_id / 钉钉发起人 userid
    dept_id: int = -1             # 钉钉发起部门（-1 = 根部门）
    form_widget_id: str = ""      # 飞书审批表单文本控件 ID（可选）
    # 钉钉审批表单值：[{"name": "单行输入框", "value": "..."}]
    # 真实模板通常至少有一个控件，表单为空会被钉钉以 820001 拒绝
    form_component_values: list[dict[str, str]] = field(default_factory=list)
    verify_tls: bool = True
    timeout_seconds: int = 10


def _provider_text(raw: dict, key: str, limit: int = 500) -> str:
    value = raw.get(key, "")
    if value is None:
        return ""
    text = str(value).strip()
    if len(text) > limit or "\x00" in text:
        raise ValueError(f"approval_providers.{key} 必须是 {limit} 字符以内的字符串")
    return text


def parse_approval_providers(raw: Any) -> dict[str, ApprovalProviderConfig]:
    """解析 approval_providers 注册表；敏感值只做类型/长度校验。"""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("approval_providers 配置必须是字典（名称: 配置）。")
    if len(raw) > 20:
        raise ValueError("approval_providers 最多 20 个 Provider")
    out: dict[str, ApprovalProviderConfig] = {}
    for name, item in raw.items():
        key = str(name or "").strip()
        if not key or len(key) > 64:
            raise ValueError("approval_providers 的 Provider 名称必须是 1~64 字符")
        if not isinstance(item, dict):
            raise ValueError(f"approval_providers.{key} 必须是字典（键值对）。")
        ptype = str(item.get("type") or "").strip().lower()
        if ptype not in APPROVAL_PROVIDER_TYPES:
            raise ValueError(
                f"approval_providers.{key}.type 只能是 "
                + " / ".join(APPROVAL_PROVIDER_TYPES))
        timeout_raw = item.get("timeout_seconds", 10)
        if isinstance(timeout_raw, bool) or not isinstance(timeout_raw, int):
            raise ValueError(f"approval_providers.{key}.timeout_seconds 必须是整数")
        if not 1 <= timeout_raw <= 60:
            raise ValueError(
                f"approval_providers.{key}.timeout_seconds 必须在 1~60 秒之间")
        verify_tls = item.get("verify_tls", True)
        if not isinstance(verify_tls, bool):
            raise ValueError(f"approval_providers.{key}.verify_tls 必须是布尔值")
        dept_raw = item.get("dept_id", -1)
        if isinstance(dept_raw, bool) or not isinstance(dept_raw, int):
            raise ValueError(f"approval_providers.{key}.dept_id 必须是整数")
        form_values_raw = item.get("form_component_values") or []
        if not isinstance(form_values_raw, list):
            raise ValueError(
                f"approval_providers.{key}.form_component_values 必须是数组")
        if len(form_values_raw) > 50:
            raise ValueError(
                f"approval_providers.{key}.form_component_values 最多 50 项")
        form_values: list[dict[str, str]] = []
        for idx, entry in enumerate(form_values_raw):
            if not isinstance(entry, dict):
                raise ValueError(
                    f"approval_providers.{key}.form_component_values "
                    f"第 {idx + 1} 项必须是对象")
            cname = str(entry.get("name") or "").strip()
            cvalue = str(entry.get("value") or "")
            if not cname or len(cname) > 200 or "\x00" in cname:
                raise ValueError(
                    f"approval_providers.{key}.form_component_values "
                    f"第 {idx + 1} 项 name 必须是 1~200 字符")
            if len(cvalue) > 2000 or "\x00" in cvalue:
                raise ValueError(
                    f"approval_providers.{key}.form_component_values "
                    f"第 {idx + 1} 项 value 最多 2000 字符")
            form_values.append({"name": cname, "value": cvalue})
        cfg = ApprovalProviderConfig(
            type=ptype,
            base_url=_provider_text(item, "base_url"),
            project_id=_provider_text(item, "project_id"),
            repo=_provider_text(item, "repo"),
            token=_provider_text(item, "token"),
            callback_secret=_provider_text(item, "callback_secret"),
            app_id=_provider_text(item, "app_id"),
            app_secret=_provider_text(item, "app_secret"),
            approval_code=_provider_text(item, "approval_code"),
            app_key=_provider_text(item, "app_key"),
            process_code=_provider_text(item, "process_code"),
            originator_user_id=_provider_text(item, "originator_user_id"),
            dept_id=int(dept_raw),
            form_widget_id=_provider_text(item, "form_widget_id"),
            form_component_values=form_values,
            verify_tls=verify_tls,
            timeout_seconds=int(timeout_raw),
        )
        missing: list[str] = []
        if ptype == "gitlab":
            missing = [f for f in ("project_id", "token") if not getattr(cfg, f)]
        elif ptype == "github":
            missing = [f for f in ("repo", "token") if not getattr(cfg, f)]
            if cfg.repo and "/" not in cfg.repo:
                raise ValueError(
                    f"approval_providers.{key}.repo 必须是 owner/name 形式")
        elif ptype == "feishu":
            missing = [f for f in ("app_id", "app_secret", "approval_code",
                                   "originator_user_id")
                       if not getattr(cfg, f)]
        elif ptype == "dingtalk":
            missing = [f for f in ("app_key", "app_secret", "process_code",
                                   "originator_user_id")
                       if not getattr(cfg, f)]
        if missing:
            raise ValueError(
                f"approval_providers.{key}（{ptype}）缺少字段："
                + ", ".join(missing))
        out[key] = cfg
    return out


def provider_to_yaml(provider: ApprovalProviderConfig) -> dict:
    return {
        "type": provider.type,
        "base_url": provider.base_url,
        "project_id": provider.project_id,
        "repo": provider.repo,
        "token": provider.token,
        "callback_secret": provider.callback_secret,
        "app_id": provider.app_id,
        "app_secret": provider.app_secret,
        "approval_code": provider.approval_code,
        "app_key": provider.app_key,
        "process_code": provider.process_code,
        "originator_user_id": provider.originator_user_id,
        "dept_id": provider.dept_id,
        "form_widget_id": provider.form_widget_id,
        "form_component_values": [dict(v) for v in provider.form_component_values],
        "verify_tls": provider.verify_tls,
        "timeout_seconds": provider.timeout_seconds,
    }


def parse_approvers(raw: Any) -> dict[str, dict[str, str]]:
    """解析 approvers 注册表：email → {provider: 身份}。

    email 是 quorum 的唯一计数口径；同一 Provider 身份不得映射多个 email。
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("approvers 配置必须是字典（email: Provider 身份）。")
    if len(raw) > 200:
        raise ValueError("approvers 最多 200 个 email")
    out: dict[str, dict[str, str]] = {}
    seen_identity: dict[str, str] = {}
    for raw_email, identities in raw.items():
        email = str(raw_email or "").strip().lower()
        if not _EMAIL_RE.match(email) or len(email) > 254:
            raise ValueError(f"approvers 的 email 不合法：{raw_email!r}")
        if email in out:
            raise ValueError(f"approvers 存在重复 email：{email}")
        if not isinstance(identities, dict):
            raise ValueError(f"approvers.{email} 必须是 Provider 身份字典")
        ids: dict[str, str] = {}
        for provider, identity in identities.items():
            pname = str(provider or "").strip().lower()
            if pname not in APPROVAL_PROVIDER_TYPES:
                raise ValueError(
                    f"approvers.{email} 存在未知 Provider：{provider}")
            value = str(identity or "").strip()
            if not value or len(value) > 200 or "\x00" in value:
                raise ValueError(
                    f"approvers.{email}.{pname} 必须是 1~200 字符的非空身份")
            map_key = f"{pname}:{value.casefold()}"
            if map_key in seen_identity and seen_identity[map_key] != email:
                raise ValueError(
                    f"Provider 身份 {pname}:{value} 同时映射到 "
                    f"{seen_identity[map_key]} 与 {email}")
            seen_identity[map_key] = email
            ids[pname] = value
        if not ids:
            raise ValueError(f"approvers.{email} 至少配置一个 Provider 身份")
        out[email] = ids
    return out


@dataclass
class RiskApprovalConfig:
    """合入前风险审批：Phase 1 单人 + Phase 2 外部 Provider 会签。"""

    enabled: bool = False
    # low / medium / high → off | single | quorum
    policy: dict[str, str] = field(default_factory=lambda: {
        "low": "off", "medium": "off", "high": "single"})
    timeout_minutes: int = 60
    extra_high_risk_paths: list[str] = field(default_factory=list)
    # Phase 2：quorum 使用的外部 Provider 与审批人白名单
    provider: str = ""
    quorum: dict[str, int] = field(default_factory=dict)
    allowed_approvers: dict[str, list[str]] = field(default_factory=dict)
    callback_url: str = ""
    poll_interval_seconds: int = 20


_RISK_LEVELS = ("low", "medium", "high")


_RISK_POLICIES = ("off", "single", "quorum")


def parse_risk_approval_config(
        raw: Any, *,
        providers: dict[str, ApprovalProviderConfig] | None = None,
        approvers: dict[str, dict[str, str]] | None = None) -> RiskApprovalConfig:
    """解析/校验全局 risk_approval 配置（load_config 与看板保存共用）。"""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("risk_approval 配置必须是字典（键值对）。")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("risk_approval.enabled 必须是布尔值")
    policy_raw = raw.get("policy") or {}
    if not isinstance(policy_raw, dict):
        raise ValueError("risk_approval.policy 必须是字典（low/medium/high）。")
    unknown = sorted(set(policy_raw) - set(_RISK_LEVELS))
    if unknown:
        raise ValueError(
            f"risk_approval.policy 存在未知等级：{', '.join(unknown)}")
    policy = {"low": "off", "medium": "off", "high": "single"}
    for level in _RISK_LEVELS:
        raw_value = policy_raw.get(level, policy[level])
        # YAML 1.1 会把未加引号的 off/on 解析为 bool；兼容为 off/single
        if isinstance(raw_value, bool):
            value = "single" if raw_value else "off"
        else:
            value = str(raw_value or "").strip().lower()
        if value in _RISK_POLICIES:
            policy[level] = value
        elif value in ("two", "2"):
            # 兼容旧文档的写法：2 人 → quorum（具体人数仍由 quorum 配置决定）
            policy[level] = "quorum"
        else:
            raise ValueError(
                f"risk_approval.policy.{level} 只能是 off / single / quorum")
    timeout_raw = raw.get("timeout_minutes", 60)
    if isinstance(timeout_raw, bool) or not isinstance(timeout_raw, int):
        raise ValueError("risk_approval.timeout_minutes 必须是整数")
    if not 1 <= timeout_raw <= 1440:
        raise ValueError("risk_approval.timeout_minutes 必须在 1~1440 分钟之间")
    extra_raw = raw.get("extra_high_risk_paths") or []
    if not isinstance(extra_raw, list):
        raise ValueError("risk_approval.extra_high_risk_paths 必须是字符串列表")
    if len(extra_raw) > 50:
        raise ValueError("risk_approval.extra_high_risk_paths 最多 50 条")
    extra: list[str] = []
    for idx, item in enumerate(extra_raw):
        pattern = str(item or "").strip()
        if not pattern or len(pattern) > 200 or "\x00" in pattern:
            raise ValueError(
                f"risk_approval.extra_high_risk_paths 第 {idx + 1} 条必须是 "
                "1~200 字符的非空路径 glob")
        if pattern not in extra:
            extra.append(pattern)

    provider_name = str(raw.get("provider") or "").strip()
    if provider_name and providers is not None and provider_name not in providers:
        raise ValueError(f"risk_approval.provider 不存在：{provider_name}")
    if provider_name and providers is None:
        raise ValueError("risk_approval.provider 需要同时配置 approval_providers")

    quorum_raw = raw.get("quorum") or {}
    if not isinstance(quorum_raw, dict):
        raise ValueError("risk_approval.quorum 必须是字典（等级: 人数）。")
    unknown = sorted(set(quorum_raw) - set(_RISK_LEVELS))
    if unknown:
        raise ValueError(
            f"risk_approval.quorum 存在未知等级：{', '.join(unknown)}")
    quorum: dict[str, int] = {}
    for level, value in quorum_raw.items():
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"risk_approval.quorum.{level} 必须是整数")
        if not 2 <= value <= 20:
            raise ValueError(f"risk_approval.quorum.{level} 必须在 2~20 之间")
        quorum[level] = value

    allow_raw = raw.get("allowed_approvers") or {}
    if not isinstance(allow_raw, dict):
        raise ValueError(
            "risk_approval.allowed_approvers 必须是字典（等级: email 列表）。")
    unknown = sorted(set(allow_raw) - set(_RISK_LEVELS))
    if unknown:
        raise ValueError(
            "risk_approval.allowed_approvers 存在未知等级："
            + ", ".join(unknown))
    allowed: dict[str, list[str]] = {}
    for level, values in allow_raw.items():
        if not isinstance(values, list):
            raise ValueError(
                f"risk_approval.allowed_approvers.{level} 必须是 email 列表")
        if len(values) > 100:
            raise ValueError(
                f"risk_approval.allowed_approvers.{level} 最多 100 个 email")
        emails: list[str] = []
        for item in values:
            email = str(item or "").strip().lower()
            if not _EMAIL_RE.match(email) or len(email) > 254:
                raise ValueError(
                    f"risk_approval.allowed_approvers.{level} 存在非法 email："
                    f"{item!r}")
            if email not in emails:
                emails.append(email)
        allowed[level] = emails

    callback_url = str(raw.get("callback_url") or "").strip()
    if len(callback_url) > 500:
        raise ValueError("risk_approval.callback_url 最多 500 字符")
    if callback_url:
        if "{provider}" not in callback_url:
            raise ValueError(
                "risk_approval.callback_url 必须包含 {provider} 占位符")
        lower = callback_url.lower()
        if not (lower.startswith("https://")
                or lower.startswith("http://127.0.0.1")
                or lower.startswith("http://localhost")):
            raise ValueError(
                "risk_approval.callback_url 必须是 https；"
                "仅本地开发允许 http://127.0.0.1 或 http://localhost")

    poll_raw = raw.get("poll_interval_seconds", 20)
    if isinstance(poll_raw, bool) or not isinstance(poll_raw, int):
        raise ValueError("risk_approval.poll_interval_seconds 必须是整数")
    if not 5 <= poll_raw <= 300:
        raise ValueError(
            "risk_approval.poll_interval_seconds 必须在 5~300 秒之间")

    selected = providers.get(provider_name) if providers else None
    for level in _RISK_LEVELS:
        if policy[level] != "quorum":
            continue
        if not provider_name:
            raise ValueError(
                f"risk_approval.policy.{level}=quorum 时必须配置 provider")
        if providers is not None and provider_name not in providers:
            raise ValueError(
                f"risk_approval.provider 不存在：{provider_name}")
        need = quorum.get(level)
        if not need:
            raise ValueError(
                f"risk_approval.policy.{level}=quorum 时必须配置 "
                f"quorum.{level}（>=2）")
        emails = allowed.get(level) or []
        if len(emails) < need:
            raise ValueError(
                f"risk_approval.allowed_approvers.{level} 至少需要 "
                f"{need} 个不同 email")
        if approvers is not None:
            missing = [e for e in emails if e not in approvers]
            if missing:
                raise ValueError(
                    f"risk_approval.allowed_approvers.{level} 中的 email "
                    f"未在 approvers 注册：{', '.join(missing)}")
            if selected is not None:
                missing_ids = [
                    e for e in emails
                    if selected.type not in approvers.get(e, {})
                ]
                if missing_ids:
                    raise ValueError(
                        f"approvers 缺少 {selected.type} 身份："
                        + ", ".join(missing_ids))
        if callback_url and selected is not None and not selected.callback_secret:
            raise ValueError(
                f"配置了 callback_url 时 Provider {provider_name} 必须设置 "
                "callback_secret")

    return RiskApprovalConfig(
        enabled=enabled, policy=policy,
        timeout_minutes=int(timeout_raw), extra_high_risk_paths=extra,
        provider=provider_name, quorum=quorum, allowed_approvers=allowed,
        callback_url=callback_url,
        poll_interval_seconds=int(poll_raw))


def _parse_storage_target(name: str, raw: object) -> StorageTargetConfig:
    """解析 storage_targets 单个条目并做基本字段校验。"""
    if not isinstance(raw, dict):
        raise ValueError(f"storage_targets.{name} 必须是字典（键值对）。")
    t = str(raw.get("type") or "local").strip().lower()
    if t not in ("local", "webdav", "s3"):
        raise ValueError(f"storage_targets.{name}.type 只能是 local / webdav / s3（当前：{t or '空'}）")
    cfg = StorageTargetConfig(
        type=t,
        dir=str(raw.get("dir") or "").strip(),
        url=str(raw.get("url") or "").strip(),
        username=str(raw.get("username") or ""),
        password=str(raw.get("password") or ""),
        endpoint=str(raw.get("endpoint") or "").strip(),
        bucket=str(raw.get("bucket") or "").strip(),
        region=str(raw.get("region") or "").strip(),
        access_key=str(raw.get("access_key") or ""),
        secret_key=str(raw.get("secret_key") or ""),
        session_token=str(raw.get("session_token") or ""),
    )
    if t == "webdav" and not cfg.url.startswith(("http://", "https://")):
        raise ValueError(f"storage_targets.{name}.url 必须以 http(s):// 开头")
    if t == "s3" and not cfg.bucket:
        raise ValueError(f"storage_targets.{name}.bucket 不能为空（s3 目标）")
    return cfg


def resolve_storage_target(targets: dict[str, StorageTargetConfig], name: str) -> StorageTargetConfig:
    """按名取存储目标；local 为内置隐含目标（未配置也可用）。"""
    name = (name or "").strip()
    if name in targets:
        return targets[name]
    if name in ("", "local"):
        return StorageTargetConfig(type="local")
    raise ValueError(f"存储目标 {name!r} 不在 storage_targets 中")


def storage_target_to_yaml(t: StorageTargetConfig) -> dict:
    """存储目标 → YAML 字典（写盘用，按 type 只落该类型相关字段）。"""
    d: dict = {"type": t.type}
    if t.type == "local":
        if t.dir:
            d["dir"] = t.dir
    elif t.type == "webdav":
        d["url"] = t.url
        if t.username:
            d["username"] = t.username
        if t.password:
            d["password"] = t.password
    elif t.type == "s3":
        d["endpoint"] = t.endpoint
        d["bucket"] = t.bucket
        if t.region:
            d["region"] = t.region
        d["access_key"] = t.access_key
        d["secret_key"] = t.secret_key
        if t.session_token:
            d["session_token"] = t.session_token
    return d


def resolve_git_author(global_git: GitConfig, project: ProjectConfig) -> tuple[str, str] | None:
    """生效提交身份：项目覆盖（非空）优先，其次全局；两者皆空返回 None（跟随环境）。"""
    name = (project.git_author_name if project.git_author_name is not None
            else global_git.author_name) or ""
    email = (project.git_author_email if project.git_author_email is not None
             else global_git.author_email) or ""
    if name.strip() and email.strip():
        return (name.strip(), email.strip())
    return None


def resolve_commit_and_merge(global_git: GitConfig, project: ProjectConfig) -> bool:
    """项目生效的代码提交与合并开关：项目覆盖优先，None = 跟随全局（全局默认 False 关闭）。"""
    if project.commit_and_merge is not None:
        return bool(project.commit_and_merge)
    return bool(global_git.commit_and_merge)


def resolve_worktree_isolation(global_git: GitConfig, project: ProjectConfig) -> bool:
    """项目生效的 Worktree 沙盒隔离开关：项目小组模式下强制开启（不影响人工把关最终提交）。"""
    if project.team is not None and project.team.enabled:
        return True
    return resolve_commit_and_merge(global_git, project)


def resolve_debug_hosts(global_cfg: LocalDebugConfig, project_hosts: list[str] | None) -> list[str]:
    """解析项目生效的主机白名单（全局 ∪ 项目追加，只增不减）。"""
    base = list(global_cfg.allowed_hosts or ["localhost", "127.0.0.1", "::1"])
    if not project_hosts:
        return base
    combined = list(base)
    seen = {h.lower() for h in base}
    for h in project_hosts:
        clean = h.strip("[]").lower()
        if clean and clean not in seen:
            seen.add(clean)
            combined.append(clean)
    return combined
