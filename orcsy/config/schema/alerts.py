"""告警配置数据类与解析（邮件 / Webhook / 规则）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from email.utils import parseaddr
from typing import Any
from urllib.parse import urlparse

from orcsy.config.schema.common import _cfg_bool, _cfg_int

ALERT_CHANNELS = ("email", "webhook")


ALERT_SMTP_SECURITY = ("ssl", "starttls", "none")


# 规则默认值：配置缺省即按此生效；同名键覆盖。任务完成/受阻/审查/待审批
# 默认开；可自动恢复的（补审异常、预算软停）默认关，避免刷屏。
ALERT_RULE_DEFAULTS: dict[str, dict[str, object]] = {
    "task_done": {
        "enabled": True, "channels": ["email", "webhook"], "cooldown_seconds": 0,
    },
    "task_blocked": {
        "enabled": True, "channels": ["email", "webhook"], "cooldown_seconds": 300,
    },
    "review_rejected": {
        "enabled": True, "channels": ["email", "webhook"], "cooldown_seconds": 600,
    },
    "review_pending": {
        "enabled": False, "channels": ["email"], "cooldown_seconds": 3600,
    },
    "approval_pending": {
        "enabled": True, "channels": ["email", "webhook"], "cooldown_seconds": 0,
        "repeat_interval_seconds": 1800, "max_repeats": 6,
    },
    "project_paused": {
        "enabled": True, "channels": ["email", "webhook"], "cooldown_seconds": 0,
        "repeat_interval_seconds": 3600, "max_repeats": 6,
    },
    "budget_paused": {
        "enabled": False, "channels": ["email"], "cooldown_seconds": 0,
    },
}


ALERT_RULE_KINDS = tuple(ALERT_RULE_DEFAULTS)


def _default_alert_rules() -> dict[str, AlertRuleConfig]:
    out: dict[str, AlertRuleConfig] = {}
    for kind, spec in ALERT_RULE_DEFAULTS.items():
        item = dict(spec)
        if "channels" in item:
            item["channels"] = list(item["channels"])  # 防默认列表被多实例共享修改
        out[kind] = AlertRuleConfig(**item)
    return out


@dataclass
class AlertEmailConfig:
    """SMTP 邮件通道（stdlib smtplib；密码优先走 SecretStore ref）。"""

    enabled: bool = False
    smtp_host: str = ""
    smtp_port: int = 465
    security: str = "ssl"          # ssl | starttls | none
    username: str = ""
    password: str = ""             # 明文回退（无 SecretStore 时）
    password_ref: str = ""         # secret://orcsy/alerts/smtp
    from_addr: str = ""
    to: list[str] = field(default_factory=list)
    subject_prefix: str = "[Orcsy]"
    verify_tls: bool = True
    timeout_seconds: int = 15


@dataclass
class AlertWebhookConfig:
    """HTTP Webhook 通道（POST JSON，可选 HMAC 签名）。"""

    enabled: bool = False
    url: str = ""
    secret: str = ""               # 明文回退（无 SecretStore 时）
    secret_ref: str = ""           # secret://orcsy/alerts/webhook
    verify_tls: bool = True
    timeout_seconds: int = 10
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class AlertRuleConfig:
    """单个告警事件的规则：开关/通道/冷却/重复提醒/过滤。"""

    enabled: bool = True
    channels: list[str] = field(default_factory=lambda: list(ALERT_CHANNELS))
    cooldown_seconds: int = 300
    repeat_interval_seconds: int = 0   # >0 = 未处理的状态事件按此间隔重发
    max_repeats: int = 0               # 重复次数上限（不含首次；0 = 不重复）
    projects: list[str] = field(default_factory=list)     # 空 = 全部项目
    priorities: list[str] = field(default_factory=list)   # 空 = 全部优先级


@dataclass
class AlertConfig:
    """外部告警总配置：默认关闭，配置并启用后才出网。"""

    enabled: bool = False
    scan_seconds: int = 30
    max_per_minute: int = 30
    language: str = "zh"           # v1 固定简中；预留 en
    email: AlertEmailConfig = field(default_factory=AlertEmailConfig)
    webhook: AlertWebhookConfig = field(default_factory=AlertWebhookConfig)
    rules: dict[str, AlertRuleConfig] = field(default_factory=_default_alert_rules)


def _alert_text(value: Any, context: str, *, limit: int = 500,
                allow_newlines: bool = False) -> str:
    text = str(value or "").strip()
    if not allow_newlines and any(ch in text for ch in "\r\n"):
        raise ValueError(f"{context} 不能包含换行")
    if len(text) > limit:
        raise ValueError(f"{context} 超过 {limit} 字符")
    return text


def _alert_list(value: Any, context: str, *, limit: int = 50,
                item_limit: int = 200) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        items = [x.strip() for x in value.split(",")]
    elif isinstance(value, (list, tuple)):
        items = [str(x).strip() for x in value]
    else:
        raise ValueError(f"{context} 必须是列表或逗号分隔字符串")
    out: list[str] = []
    for item in items:
        if not item:
            continue
        if len(item) > item_limit:
            raise ValueError(f"{context} 单项超过 {item_limit} 字符")
        if item not in out:
            out.append(item)
    if len(out) > limit:
        raise ValueError(f"{context} 最多 {limit} 项")
    return out


def _parse_alert_rule(kind: str, raw: Any, base: AlertRuleConfig) -> AlertRuleConfig:
    ctx = f"alerts.rules.{kind}"
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"{ctx} 必须是字典（键值对）。")
    channels_raw = raw.get("channels", base.channels)
    if isinstance(channels_raw, str):
        channels_raw = [x.strip() for x in channels_raw.split(",") if x.strip()]
    if not isinstance(channels_raw, (list, tuple)):
        raise ValueError(f"{ctx}.channels 必须是列表")
    channels: list[str] = []
    for item in channels_raw:
        name = str(item or "").strip().lower()
        if name not in ALERT_CHANNELS:
            raise ValueError(f"{ctx}.channels 只支持 {' / '.join(ALERT_CHANNELS)}")
        if name not in channels:
            channels.append(name)
    return AlertRuleConfig(
        enabled=_cfg_bool(raw, "enabled", base.enabled, ctx),
        channels=channels,
        cooldown_seconds=_cfg_int(
            raw, "cooldown_seconds", base.cooldown_seconds, 0, 86400, ctx),
        repeat_interval_seconds=_cfg_int(
            raw, "repeat_interval_seconds", base.repeat_interval_seconds, 0, 86400, ctx),
        max_repeats=_cfg_int(raw, "max_repeats", base.max_repeats, 0, 100, ctx),
        projects=_alert_list(raw.get("projects", base.projects), f"{ctx}.projects"),
        priorities=_alert_list(raw.get("priorities", base.priorities), f"{ctx}.priorities"),
    )


def _parse_alert_email(raw: Any, base: AlertEmailConfig) -> AlertEmailConfig:
    ctx = "alerts.email"
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"{ctx} 必须是字典（键值对）。")
    enabled = _cfg_bool(raw, "enabled", base.enabled, ctx)
    host = _alert_text(raw.get("smtp_host", base.smtp_host), f"{ctx}.smtp_host", limit=255)
    security = str(raw.get("security", base.security) or "ssl").strip().lower()
    if security not in ALERT_SMTP_SECURITY:
        raise ValueError(f"{ctx}.security 只支持 {' / '.join(ALERT_SMTP_SECURITY)}")
    username = _alert_text(raw.get("username", base.username), f"{ctx}.username", limit=320)
    password = str(raw.get("password", base.password) or "")
    password_ref = str(raw.get("password_ref", base.password_ref) or "").strip()
    from_addr = _alert_text(
        raw.get("from", raw.get("from_addr", base.from_addr)),
        f"{ctx}.from", limit=320)
    to = _alert_list(raw.get("to", base.to), f"{ctx}.to", limit=20, item_limit=320)
    for addr in to:
        parsed = parseaddr(addr)[1]
        if not parsed or "@" not in parsed or any(ch.isspace() for ch in parsed):
            raise ValueError(f"{ctx}.to 含非法邮箱地址：{addr}")
    subject_prefix = _alert_text(
        raw.get("subject_prefix", base.subject_prefix), f"{ctx}.subject_prefix",
        limit=40) or "[Orcsy]"
    if enabled:
        if not host:
            raise ValueError(f"{ctx}.smtp_host 不能为空（启用邮件告警时必填）")
        if not to:
            raise ValueError(f"{ctx}.to 至少配置一个收件人（启用邮件告警时必填）")
        if not (from_addr or username):
            raise ValueError(f"{ctx}.from 不能为空（启用邮件告警时必填）")
    return AlertEmailConfig(
        enabled=enabled,
        smtp_host=host,
        smtp_port=_cfg_int(raw, "smtp_port", base.smtp_port, 1, 65535, ctx),
        security=security,
        username=username,
        password=password,
        password_ref=password_ref,
        from_addr=from_addr,
        to=to,
        subject_prefix=subject_prefix,
        verify_tls=_cfg_bool(raw, "verify_tls", base.verify_tls, ctx),
        timeout_seconds=_cfg_int(
            raw, "timeout_seconds", base.timeout_seconds, 1, 120, ctx),
    )


def _parse_alert_webhook(raw: Any, base: AlertWebhookConfig) -> AlertWebhookConfig:
    ctx = "alerts.webhook"
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"{ctx} 必须是字典（键值对）。")
    enabled = _cfg_bool(raw, "enabled", base.enabled, ctx)
    url = _alert_text(raw.get("url", base.url), f"{ctx}.url", limit=2000)
    if url:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError(f"{ctx}.url 必须以 http(s):// 开头且包含主机名")
        if any(ch.isspace() for ch in url):
            raise ValueError(f"{ctx}.url 不能包含空白字符")
    if enabled and not url:
        raise ValueError(f"{ctx}.url 不能为空（启用 Webhook 告警时必填）")
    headers_raw = raw.get("headers", base.headers)
    if headers_raw is None:
        headers_raw = {}
    if not isinstance(headers_raw, dict):
        raise ValueError(f"{ctx}.headers 必须是字典（键值对）。")
    if len(headers_raw) > 30:
        raise ValueError(f"{ctx}.headers 最多 30 项")
    headers: dict[str, str] = {}
    for key, value in headers_raw.items():
        name = _alert_text(key, f"{ctx}.headers 的键", limit=100)
        if not name:
            raise ValueError(f"{ctx}.headers 的键不能为空")
        headers[name] = _alert_text(value, f"{ctx}.headers.{name}", limit=1000)
    return AlertWebhookConfig(
        enabled=enabled,
        url=url,
        secret=str(raw.get("secret", base.secret) or ""),
        secret_ref=str(raw.get("secret_ref", base.secret_ref) or "").strip(),
        verify_tls=_cfg_bool(raw, "verify_tls", base.verify_tls, ctx),
        timeout_seconds=_cfg_int(
            raw, "timeout_seconds", base.timeout_seconds, 1, 120, ctx),
        headers=headers,
    )


def parse_alerts_config(raw: Any, *, current: AlertConfig | None = None) -> AlertConfig:
    """解析/校验 alerts 配置（load_config 与看板保存共用；缺键沿用当前值）。"""
    base = current or AlertConfig()
    if raw is None:
        return base
    if not isinstance(raw, dict):
        raise ValueError("alerts 配置必须是字典（键值对）。")
    language = str(raw.get("language", base.language) or "zh").strip().lower()
    if language not in ("zh", "en"):
        raise ValueError("alerts.language 只支持 zh / en")
    raw_rules = raw.get("rules")
    if raw_rules is None:
        rules = dict(base.rules)
    elif not isinstance(raw_rules, dict):
        raise ValueError("alerts.rules 必须是字典（键值对）。")
    else:
        rules = dict(base.rules)
        defaults = _default_alert_rules()
        for kind in ALERT_RULE_KINDS:
            default_rule = rules.get(kind) or defaults[kind]
            rules[kind] = _parse_alert_rule(
                kind, raw_rules.get(kind), default_rule)
        # 预留/未来事件：保留配置原样，避免保存时被静默丢弃（当前无发送源）
        for kind, rule_raw in raw_rules.items():
            if kind in ALERT_RULE_KINDS:
                continue
            rules[str(kind)] = _parse_alert_rule(
                str(kind), rule_raw, AlertRuleConfig())
    return AlertConfig(
        enabled=_cfg_bool(raw, "enabled", base.enabled, "alerts"),
        scan_seconds=_cfg_int(raw, "scan_seconds", base.scan_seconds, 10, 300, "alerts"),
        max_per_minute=_cfg_int(
            raw, "max_per_minute", base.max_per_minute, 1, 600, "alerts"),
        language=language,
        email=_parse_alert_email(raw.get("email"), base.email),
        webhook=_parse_alert_webhook(raw.get("webhook"), base.webhook),
        rules=rules,
    )
