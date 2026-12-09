"""外部告警（邮件 / Webhook）：把需要人工关注的事件推给提前设定的通道。

旁路设计（同 notify/用量台账）：告警失败绝不影响任务执行；所有异常都吞掉并
写日志/审计。与本地提醒 `notify.py` 并存：

- 瞬时事件（任务完成/受阻/审查退回等）由 `notify_task_event()` 入队；
- 状态事件（待审批/项目熔断/预算暂停）由调度器的 `alerts-loop` 周期扫描，
  首次发现即发，未处理按规则间隔重复提醒，解决后清理去重键；
- 规则、冷却、限流、通道配置来自 config.yaml 的 `alerts` 节；默认关闭。

邮件模板与 Webhook payload 统一在 `format_email()` / `build_webhook_payload()`
生成；动态字段先脱敏再截断（`MaskingSession`），出网前再走 egress 白名单。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import queue
import smtplib
import ssl
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from typing import Any

import httpx

from . import egress
from .claims import claims_state_dir
from .config import AlertConfig, AlertRuleConfig
from .logging_setup import get_logger
from .masking import MaskingSession
from .secret_store import (
    ALERT_SMTP_SECRET_REF,  # noqa: F401 — 供 settings_service 复用同一 ref
    ALERT_WEBHOOK_SECRET_REF,  # noqa: F401
    get_secret_store,
)

log = get_logger("alerts")

MAX_QUEUE = 500
MAX_BODY_CHARS = 8000
MAX_SUMMARY_CHARS = 500
SENT_RETENTION_SECONDS = 7 * 86400
STATE_FILENAME = "alerts_state.json"

_EVENT_LEVELS: dict[str, str] = {
    "task_done": "✅ 已完成",
    "task_blocked": "⚠ 受阻",
    "review_rejected": "⚠ 审查退回",
    "review_pending": "⚠ 审查异常",
    "approval_pending": "⏸ 待审批",
    "project_paused": "⛔ 熔断",
    "budget_paused": "⛔ 预算暂停",
}
_RETRYABLE_ATTEMPTS = 3
_RETRY_DELAYS = (1.0, 5.0)


class _NonRetryableError(RuntimeError):
    """4xx / 认证失败等重试也不会成功的错误。"""


@dataclass
class AlertEvent:
    """一条待发送告警（瞬时事件直接构造；状态事件由扫描构造）。"""

    kind: str
    level: str = ""
    title: str = ""
    project: str = ""
    task_id: str = ""
    task_title: str = ""
    priority: str = ""
    status: str = ""
    reason: str = ""
    summary: str = ""
    link: str = ""
    key: str = ""
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    occurred_at: str = field(default_factory=lambda: _now_str())
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class _KeyState:
    last_sent: float = 0.0
    count: int = 0     # 已重复次数（不含首次）


def _now_str() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def _fmt_ts(value: float | str | None) -> str:
    if value is None or value == "":
        return ""
    try:
        ts = float(value)
    except (TypeError, ValueError):
        return str(value)
    if ts <= 0:
        return ""
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def _clip(text: str, limit: int) -> str:
    raw = str(text or "").strip()
    return raw if len(raw) <= limit else raw[:limit] + "…"


def _mask_text(text: str) -> str:
    try:
        masked, _hits = MaskingSession().mask_text(text)
        return masked
    except Exception:  # noqa: BLE001 — 脱敏旁路失败时保持原文（与 notify 旁路语义一致）
        log.warning("告警内容脱敏失败（忽略）", exc_info=True)
        return text


def _safe_clip(text: object, limit: int) -> str:
    """先脱敏再截断：避免把密钥截成半截后漏检。"""
    return _clip(_mask_text(str(text or "")), limit)


def _resolve_secret(plain: str, ref: str) -> str:
    if ref:
        store = get_secret_store()
        if store is not None:
            try:
                return store.get(ref) or plain
            except Exception:  # noqa: BLE001 — 凭据库不可用时回退明文
                log.warning("读取告警凭据失败，回退配置值", exc_info=True)
    return plain


def _dashboard_link(config: Any) -> str:
    web = getattr(config, "web", None)
    base = str(getattr(web, "public_url", "") or "").strip().rstrip("/")
    if base:
        return base + "/#/projects"
    host = str(getattr(web, "host", "") or "")
    if host in ("", "0.0.0.0", "::", "[::]"):
        host = "127.0.0.1"
    port = int(getattr(web, "port", 5116) or 5116)
    return f"http://{host}:{port}/#/projects"


def _audit(action: str, event: AlertEvent, *, result: str = "ok",
           detail: dict | None = None) -> None:
    try:
        from .audit import record as audit_record
        audit_record(
            action, actor="system:alerts",
            target=f"{event.project}/{event.task_id}".strip("/"),
            result=result,
            detail={"kind": event.kind, "event_id": event.event_id, **(detail or {})},
        )
    except Exception:  # noqa: BLE001 — 审计旁路
        log.debug("告警审计写入失败（忽略）", exc_info=True)


def _fmt_list(value: object, limit: int = 5) -> str:
    items = [str(x) for x in (value or []) if str(x)]
    if not items:
        return ""
    head = "、".join(items[:limit])
    return head + ("…" if len(items) > limit else "")


def _extra_lines(event: AlertEvent) -> list[str]:
    """按事件类型生成正文的专属字段块（纯文本）。"""
    x = event.extra or {}
    lines: list[str] = []
    kind = event.kind
    if kind == "task_done":
        commit = str(x.get("commit") or "")
        if commit:
            lines.append(f"提交：{commit}{'（已推送）' if x.get('pushed') else ''}")
        summary_text = x.get("summary") or event.summary
        if summary_text:
            lines.append(f"摘要：{_safe_clip(summary_text, MAX_SUMMARY_CHARS)}")
        files = x.get("files_changed")
        if isinstance(files, int) and files >= 0:
            lines.append(f"变更：{files} 个文件")
        if x.get("duration_seconds"):
            lines.append(f"用时：{int(x['duration_seconds'])} 秒 · {int(x.get('turns') or 0)} 轮")
    elif kind in ("task_blocked",):
        lines.append(f"原因：{event.reason or '未分类'}")
        if x.get("block_notes"):
            lines.append(f"说明：{_safe_clip(x.get('block_notes'), MAX_SUMMARY_CHARS)}")
        if x.get("review_round"):
            lines.append(f"审查轮次：{x.get('review_round')}/{x.get('review_max_rounds') or '?'}")
        if x.get("branch"):
            lines.append(f"分支：{x['branch']}")
    elif kind == "review_rejected":
        source = {"ci": "CI 门禁", "quality": "质量门",
                  "security": "安全审查"}.get(str(x.get("source") or ""), "独立审查")
        lines.append(f"来源：{source}")
        lines.append(f"轮次：第 {x.get('round', 0)} 轮"
                     f"{('/' + str(x['max_rounds'])) if x.get('max_rounds') else ''}")
        if x.get("review_summary"):
            lines.append(f"问题：{_safe_clip(x.get('review_summary'), MAX_SUMMARY_CHARS)}")
        lines.append("处置：" + ("已达上限，转人工裁决" if x.get("final") else "已自动返工"))
    elif kind == "review_pending":
        error_text = _safe_clip(x.get("review_error") or event.reason, MAX_SUMMARY_CHARS)
        lines.append(f"失败原因：{error_text}")
        lines.append(f"轮次：第 {x.get('round', 0)} 次"
                     f"{('/' + str(x['max_rounds'])) if x.get('max_rounds') else ''}")
    elif kind == "approval_pending":
        type_label = {"tool": "工具操作", "risk": "合入风险",
                      "quorum": "多人会签", "task": "任务级审批"}.get(
                          str(x.get("type") or ""), "审批")
        lines.append(f"审批类型：{type_label}")
        if x.get("detail"):
            lines.append(f"等待内容：{_safe_clip(x.get('detail'), 300)}")
        if x.get("risk_level"):
            lines.append(f"风险等级：{x['risk_level']}")
        if x.get("approved_count") is not None:
            lines.append(f"会签进度：{x.get('approved_count')}/{x.get('required', '?')}")
        if x.get("timeout_at"):
            lines.append(f"超时时间：{x['timeout_at']}")
        if x.get("external_url"):
            lines.append(f"外部审批：{x['external_url']}")
    elif kind == "project_paused":
        lines.append(f"原因：{event.reason or '触发熔断阈值'}")
        stats = []
        if x.get("consecutive_failures") is not None:
            stats.append(f"连续失败 {x['consecutive_failures']} 次")
        if x.get("failure_rate") is not None:
            stats.append(f"窗口失败率 {round(float(x['failure_rate']) * 100)}%"
                         f"（{x.get('window_failures', 0)}/{x.get('window_samples', 0)}）")
        if stats:
            lines.append("统计：" + " · ".join(stats))
        lines.append("恢复：看板项目卡片「恢复」按钮"
                     + ("，或等待自动恢复窗口" if x.get("auto_resume") else ""))
    elif kind == "budget_paused":
        used = x.get("used_tokens")
        limit = x.get("limit_tokens")
        if used is not None and limit:
            lines.append(f"用量：{used}/{limit} tokens")
        lines.append("恢复：次日自动恢复，或在「预算与成本」调高每日上限")
    elif event.summary:
        lines.append(f"摘要：{_safe_clip(event.summary, MAX_SUMMARY_CHARS)}")
    return lines


def format_email(event: AlertEvent, config: Any) -> tuple[str, str]:
    """统一邮件模板：返回 (subject, body)。纯文本、动态字段先脱敏后截断。"""
    alerts_cfg: AlertConfig = getattr(config, "alerts", None) or AlertConfig()
    prefix = (alerts_cfg.email.subject_prefix or "[Orcsy]").strip()
    level = event.level or _EVENT_LEVELS.get(event.kind, "ℹ 通知")
    task_part = (event.task_id + " " + event.task_title).strip()
    subject = f"{prefix}[{level}] {event.project}" + (f" · {task_part}" if task_part else "")
    subject = _mask_text(_clip(subject, 120))

    headline = event.title or (event.summary or level)
    lines: list[str] = [headline, ""]
    if event.project:
        lines.append(f"项目：{event.project}")
    if task_part or event.priority:
        lines.append("任务：" + task_part + (f"（{event.priority}）" if event.priority else ""))
    if event.status:
        lines.append(f"状态：{event.status}")
    lines.extend(_extra_lines(event))
    lines.append("")
    if event.link:
        lines.append(f"处理入口：{event.link}")
    lines.append(f"时间：{event.occurred_at}")
    lines.append(f"事件 ID：{event.event_id}")
    lines.append("")
    lines.append("—— 本邮件由 Orcsy 自动发送，请勿直接回复。")
    body = _mask_text(_clip("\n".join(lines), MAX_BODY_CHARS))
    return subject, body


def build_webhook_payload(event: AlertEvent, config: Any) -> str:
    """统一 Webhook JSON（结构化字段；按事件附带专属块）。

    长文本字段先脱敏再截断，保证整段 JSON 始终可解析（不截断 JSON 本身）。
    """
    payload: dict[str, Any] = {
        "id": event.event_id,
        "kind": event.kind,
        "level": event.level or _EVENT_LEVELS.get(event.kind, "info"),
        "occurred_at": event.occurred_at,
        "project": event.project,
        "task_id": event.task_id,
        "task_title": _clip(event.task_title, 200),
        "priority": event.priority,
        "status": event.status,
        "reason": _safe_clip(event.reason, 300),
        "summary": _safe_clip(event.summary, MAX_SUMMARY_CHARS),
        "link": event.link,
    }
    long_fields = ("block_notes", "review_summary", "review_error", "detail", "reasons")
    for key, value in (event.extra or {}).items():
        if value in (None, "", [], {}):
            continue
        payload[key] = (_safe_clip(value, MAX_SUMMARY_CHARS)
                        if key in long_fields else value)
    text = json.dumps(payload, ensure_ascii=False)
    return _mask_text(text)


# ---- 通道发送 ----

def send_email(cfg: Any, subject: str, body: str, *, kind: str,
               event_id: str) -> None:
    """SMTP 发送（启用校验由调用方完成）；失败抛异常由 worker 重试。"""
    email_cfg = cfg.alerts.email
    host = email_cfg.smtp_host
    port = int(email_cfg.smtp_port)
    to = [parseaddr(x)[1] for x in email_cfg.to if parseaddr(x)[1]]
    if not host or not to:
        raise _NonRetryableError("邮件通道未配置 smtp_host 或收件人 to；请填写后点「保存告警设置」再测试")
    # 主题由后端模板生成；仍做一次 CR/LF 净化，杜绝头注入（防御性）
    subject = str(subject or "").replace("\r", " ").replace("\n", " ")[:200]
    # 发件人兼容三种写法：a@b / Name <a@b> / 只填显示名（邮箱回退用户名）。
    # 只填显示名时不能把「Orcsy预警中心」当邮箱塞进 From，SMTP 会拒信。
    raw_from = str(email_cfg.from_addr or "").strip()
    from_name, from_email = parseaddr(raw_from)
    if not from_email or "@" not in from_email:
        if raw_from:
            from_name = raw_from
        from_email = parseaddr(email_cfg.username)[1]
    if not from_email or "@" not in from_email:
        raise _NonRetryableError(
            "发件人邮箱为空：请在「发件人」填写邮箱（可写「名称 <邮箱>」），"
            "或填写用户名作为发件邮箱")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((from_name or "Orcsy", from_email))
    msg["To"] = ", ".join(to)
    msg["X-Orcsy-Event"] = kind
    msg["X-Orcsy-Event-Id"] = event_id
    msg.set_content(body)
    password = _resolve_secret(email_cfg.password, email_cfg.password_ref)
    context = ssl.create_default_context()
    if not email_cfg.verify_tls:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    timeout = int(email_cfg.timeout_seconds)
    if email_cfg.security == "ssl":
        with smtplib.SMTP_SSL(host, port, timeout=timeout, context=context) as smtp:
            if email_cfg.username:
                smtp.login(email_cfg.username, password)
            smtp.send_message(msg)
    elif email_cfg.security == "starttls":
        with smtplib.SMTP(host, port, timeout=timeout) as smtp:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
            if email_cfg.username:
                smtp.login(email_cfg.username, password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=timeout) as smtp:
            if email_cfg.username:
                smtp.login(email_cfg.username, password)
            smtp.send_message(msg)


def _is_loopback_url(url: str) -> bool:
    host = (urlparse_host(url) or "").lower()
    if host == "localhost":
        return True
    try:
        import ipaddress
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def urlparse_host(url: str) -> str:
    from urllib.parse import urlparse
    try:
        return urlparse(url).hostname or ""
    except ValueError:
        return ""


def send_webhook(cfg: Any, payload_text: str, *, kind: str,
                 event_id: str) -> None:
    """POST JSON；egress 白名单 + 可选 HMAC；4xx 不重试。"""
    webhook_cfg = cfg.alerts.webhook
    url = webhook_cfg.url
    if not url:
        raise _NonRetryableError("Webhook 通道未配置 url；请填写后点「保存告警设置」再测试")
    egress.check(url, purpose="alert_webhook")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Orcsy-Alerts/1.0",
        "X-Orcsy-Event": kind,
        "X-Orcsy-Event-Id": event_id,
    }
    headers.update({str(k): str(v) for k, v in (webhook_cfg.headers or {}).items()})
    secret = _resolve_secret(webhook_cfg.secret, webhook_cfg.secret_ref)
    body = payload_text.encode("utf-8")
    if secret:
        ts = str(int(time.time()))
        digest = hmac.new(secret.encode("utf-8"), ts.encode("ascii") + b"." + body,
                          hashlib.sha256).hexdigest()
        headers["X-Orcsy-Alert-Timestamp"] = ts
        headers["X-Orcsy-Alert-Signature"] = f"sha256={digest}"
    with httpx.Client(verify=webhook_cfg.verify_tls,
                      timeout=webhook_cfg.timeout_seconds,
                      follow_redirects=False,
                      trust_env=not _is_loopback_url(url)) as client:
        resp = client.post(url, content=body, headers=headers)
    if 200 <= resp.status_code < 300:
        return
    if resp.status_code >= 500 or resp.status_code in (408, 429):
        raise RuntimeError(f"Webhook HTTP {resp.status_code}")
    raise _NonRetryableError(f"Webhook HTTP {resp.status_code}：{resp.text[:200]}")


# ---- 分发器 ----

class AlertDispatcher:
    """规则过滤 + 冷却/限流 + 队列 worker + 状态持久化。"""

    def __init__(self, config: Any) -> None:
        self._config = config
        self._state_dir = claims_state_dir(config)
        self._state_path = self._state_dir / STATE_FILENAME
        self._lock = threading.Lock()
        self._keys: dict[str, _KeyState] = self._load_state()
        self._queue: queue.Queue[tuple[AlertEvent, list[str]]] = queue.Queue(
            maxsize=MAX_QUEUE)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._dirty = False
        self._rate: deque[float] = deque()
        self._recent: deque[dict] = deque(maxlen=20)
        self._last_error = ""

    # ---- 生命周期 ----

    def update(self, config: Any) -> None:
        with self._lock:
            self._config = config
        self._ensure_worker()

    def _ensure_worker(self) -> None:
        if not getattr(self._config.alerts, "enabled", False):
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._worker, name="alerts-send", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        self._save_state(force=True)

    # ---- 规则/通道 ----

    def _rule_for(self, event: AlertEvent) -> AlertRuleConfig | None:
        cfg = self._config.alerts
        rule = cfg.rules.get(event.kind)
        if rule is None or not rule.enabled:
            return None
        if rule.projects and event.project not in rule.projects:
            return None
        if rule.priorities and event.priority and event.priority not in rule.priorities:
            return None
        return rule

    def _channels_for(self, rule: AlertRuleConfig) -> list[str]:
        cfg = self._config.alerts
        out: list[str] = []
        for name in rule.channels:
            if name == "email" and cfg.email.enabled and cfg.email.smtp_host and cfg.email.to:
                out.append(name)
            elif name == "webhook" and cfg.webhook.enabled and cfg.webhook.url:
                out.append(name)
        return out

    def _enqueue(self, event: AlertEvent, channels: list[str]) -> bool:
        cfg = self._config.alerts
        now = time.time()
        with self._lock:
            while self._rate and now - self._rate[0] >= 60:
                self._rate.popleft()
            if len(self._rate) >= cfg.max_per_minute:
                _audit("alert.suppressed", event, result="suppressed",
                       detail={"reason": "rate_limit"})
                return False
            self._rate.append(now)
        try:
            self._queue.put_nowait((event, channels))
        except queue.Full:
            _audit("alert.suppressed", event, result="suppressed",
                   detail={"reason": "queue_full"})
            return False
        return True

    # ---- 瞬时事件 ----

    def emit(self, event: AlertEvent) -> None:
        cfg = self._config.alerts
        if not cfg.enabled:
            return
        rule = self._rule_for(event)
        if rule is None:
            return
        channels = self._channels_for(rule)
        if not channels:
            return
        key = event.key or f"{event.kind}:{event.project}:{event.task_id}"
        now = time.time()
        with self._lock:
            state = self._keys.get(key)
            if (state is not None and rule.cooldown_seconds > 0
                    and now - state.last_sent < rule.cooldown_seconds):
                return
        if self._enqueue(event, channels):
            with self._lock:
                self._keys[key] = _KeyState(last_sent=now, count=0)
                self._dirty = True

    # ---- 状态事件扫描 ----

    def scan_tick(self, agents: dict | None = None, *, now: float | None = None) -> None:
        cfg = self._config.alerts
        if not cfg.enabled:
            return
        now = time.time() if now is None else now
        events: list[AlertEvent] = []
        ok_prefixes: list[str] = []

        def _collect(prefix: str, fn) -> None:
            try:
                events.extend(fn())
                ok_prefixes.append(prefix)
            except Exception:  # noqa: BLE001 — 单个来源失败不阻塞其它来源
                log.warning("告警扫描失败：%s", prefix, exc_info=True)

        _collect("approval:tool:", lambda: self._tool_approval_events(agents))
        _collect("approval:risk:", self._risk_approval_events)
        _collect("approval:quorum:", self._quorum_approval_events)
        if agents is not None:
            _collect("approval:task:", lambda: self._task_approval_events(agents))
        _collect("paused:", self._paused_events)
        if agents is not None:
            _collect("budget:", lambda: self._budget_events(agents))

        seen: set[str] = set()
        for event in events:
            seen.add(event.key)
            rule = self._rule_for(event)
            if rule is None:
                continue
            channels = self._channels_for(rule)
            if not channels:
                continue
            with self._lock:
                state = self._keys.get(event.key)
            if state is None:
                if self._enqueue(event, channels):
                    with self._lock:
                        self._keys[event.key] = _KeyState(last_sent=now, count=0)
                        self._dirty = True
                continue
            repeat = int(rule.repeat_interval_seconds)
            if (repeat <= 0 or state.count >= rule.max_repeats
                    or now - state.last_sent < repeat):
                continue
            if self._enqueue(event, channels):
                with self._lock:
                    state.last_sent = now
                    state.count += 1
                    self._dirty = True

        with self._lock:
            for key in list(self._keys):
                if key in seen:
                    continue
                if any(key.startswith(prefix) for prefix in ok_prefixes):
                    del self._keys[key]
                    self._dirty = True

    def _tool_approval_events(self, agents: dict | None) -> list[AlertEvent]:
        from .approvals import get_manager
        from .task_approval import find_task
        out: list[AlertEvent] = []
        timeout_minutes = int(getattr(self._config.permissions, "timeout_minutes", 10) or 10)
        for item in get_manager().pending():
            project = str(item.get("project") or "")
            task_id = str(item.get("task_id") or "")
            title = ""
            if agents:
                try:
                    found = find_task(agents, project, task_id)
                    if found:
                        title = found[1].title
                except Exception:  # noqa: BLE001 — 任务读取失败不影响审批告警
                    title = ""
            created = float(item.get("created_at") or 0)
            out.append(AlertEvent(
                kind="approval_pending",
                level=_EVENT_LEVELS["approval_pending"],
                title=f"有一项审批等待处理：{item.get('tool') or '工具操作'}",
                project=project, task_id=task_id, task_title=title,
                status="awaiting_approval",
                reason=f"{item.get('tool') or ''} {item.get('args_preview') or ''}".strip(),
                summary=title,
                link=_dashboard_link(self._config),
                key=f"approval:tool:{item.get('id')}",
                extra={"type": "tool", "id": item.get("id"),
                       "detail": f"{item.get('tool') or ''} {item.get('args_preview') or ''}".strip(),
                       "timeout_at": _fmt_ts(created + timeout_minutes * 60)},
            ))
        return out

    def _risk_approval_events(self) -> list[AlertEvent]:
        from .risk_approval import get_manager
        out: list[AlertEvent] = []
        for item in get_manager().pending():
            out.append(AlertEvent(
                kind="approval_pending",
                level=_EVENT_LEVELS["approval_pending"],
                title=f"合入风险审批等待处理：{item.get('task_id') or ''}",
                project=str(item.get("project") or ""),
                task_id=str(item.get("task_id") or ""),
                task_title=str(item.get("title") or ""),
                status="awaiting_approval",
                reason=_fmt_list(item.get("reasons")),
                summary=str(item.get("title") or ""),
                link=_dashboard_link(self._config),
                key=f"approval:risk:{item.get('id')}",
                extra={"type": "risk", "id": item.get("id"),
                       "risk_level": item.get("risk_level"),
                       "detail": f"{len(item.get('files') or [])} 个文件 "
                                 f"+{item.get('additions', 0)}/-{item.get('deletions', 0)}",
                       "timeout_at": _fmt_ts(float(item.get("created_at") or 0)
                                             + float(item.get("timeout_seconds") or 0))},
            ))
        return out

    def _quorum_approval_events(self) -> list[AlertEvent]:
        from .quorum_approval import get_manager
        out: list[AlertEvent] = []
        for item in get_manager(self._state_dir).pending():
            out.append(AlertEvent(
                kind="approval_pending",
                level=_EVENT_LEVELS["approval_pending"],
                title="多人会签等待处理：" + (str(item.get("task_id") or "")),
                project=str(item.get("project") or ""),
                task_id=str(item.get("task_id") or ""),
                task_title=str(item.get("title") or ""),
                status="awaiting_approval",
                reason=_fmt_list(item.get("reasons")),
                summary=str(item.get("title") or ""),
                link=_dashboard_link(self._config),
                key=f"approval:quorum:{item.get('id')}",
                extra={"type": "quorum", "id": item.get("id"),
                       "risk_level": item.get("risk_level"),
                       "approved_count": item.get("approved_count"),
                       "required": item.get("required"),
                       "timeout_at": _fmt_ts(item.get("expires_at")),
                       "external_url": item.get("external_url")},
            ))
        return out

    def _task_approval_events(self, agents: dict) -> list[AlertEvent]:
        from .task_approval import list_pending
        out: list[AlertEvent] = []
        for item in list_pending(agents):
            project = str(item.get("project") or "")
            task_id = str(item.get("id") or "")
            out.append(AlertEvent(
                kind="approval_pending",
                level=_EVENT_LEVELS["approval_pending"],
                title=f"任务等待执行审批：{item.get('title') or task_id}",
                project=project, task_id=task_id,
                task_title=str(item.get("title") or ""),
                priority=str(item.get("priority") or ""),
                status="awaiting_approval",
                reason=str(item.get("source") or ""),
                summary=str(item.get("title") or ""),
                link=_dashboard_link(self._config),
                key=f"approval:task:{project}:{task_id}",
                extra={"type": "task", "id": task_id,
                       "detail": str(item.get("source") or ""),
                       "timeout_at": str(item.get("timeout_at") or "")},
            ))
        return out

    def _paused_events(self) -> list[AlertEvent]:
        from .resilience import get_resilience_store
        out: list[AlertEvent] = []
        for project, status in get_resilience_store().snapshot().items():
            if not status.get("paused"):
                continue
            out.append(AlertEvent(
                kind="project_paused",
                level=_EVENT_LEVELS["project_paused"],
                title=f"项目因{status.get('pause_reason') or '触发熔断阈值'}已自动暂停",
                project=project,
                status="paused",
                reason=str(status.get("pause_reason") or ""),
                link=_dashboard_link(self._config),
                key=f"paused:{project}",
                extra={"consecutive_failures": status.get("consecutive_failures"),
                       "failure_rate": status.get("failure_rate"),
                       "window_failures": status.get("window_failures"),
                       "window_samples": status.get("window_samples"),
                       "paused_by": status.get("paused_by"),
                       "auto_resume": bool((status.get("limits") or {}).get("auto_resume"))},
            ))
        return out

    def _budget_events(self, agents: dict) -> list[AlertEvent]:
        from .budget import get_budget_config
        limit = int(get_budget_config().max_tokens_per_project_per_day or 0)
        day_key = time.strftime("%Y-%m-%d")
        out: list[AlertEvent] = []
        for project, agent in agents.items():
            if not getattr(agent, "budget_paused", False):
                continue
            day = getattr(agent, "budget_day", {}) or {}
            key_day = str(day.get("date") or day_key)
            out.append(AlertEvent(
                kind="budget_paused",
                level=_EVENT_LEVELS["budget_paused"],
                title="项目今日 token 预算已用尽，暂停领取新任务",
                project=project,
                status="budget_paused",
                reason="每日 token 预算用尽",
                link=_dashboard_link(self._config),
                key=f"budget:{project}:{key_day}",
                extra={"used_tokens": day.get("total_tokens"),
                       "limit_tokens": limit},
            ))
        return out

    # ---- worker ----

    def _worker(self) -> None:
        log.info("告警发送线程启动")
        while not self._stop.is_set() or not self._queue.empty():
            try:
                event, channels = self._queue.get(timeout=0.5)
            except queue.Empty:
                self._save_state()
                continue
            for channel in channels:
                ok, error = self._deliver(channel, event)
                with self._lock:
                    self._recent.appendleft({
                        "at": _now_str(), "kind": event.kind, "channel": channel,
                        "ok": ok, "error": _clip(error, 200),
                        "project": event.project, "task_id": event.task_id,
                    })
                    if not ok:
                        self._last_error = _clip(error, 300)
            self._save_state()
        log.info("告警发送线程退出")

    def _deliver(self, channel: str, event: AlertEvent,
                 attempts: int = _RETRYABLE_ATTEMPTS) -> tuple[bool, str]:
        attempt = 0
        while attempt < attempts:
            try:
                if channel == "email":
                    subject, body = format_email(event, self._config)
                    send_email(self._config, subject, body,
                               kind=event.kind, event_id=event.event_id)
                else:
                    payload = build_webhook_payload(event, self._config)
                    send_webhook(self._config, payload,
                                 kind=event.kind, event_id=event.event_id)
                _audit("alert.sent", event, detail={"channel": channel})
                return True, ""
            except _NonRetryableError as e:
                error = _clip(_mask_text(str(e)), 200)
                _audit("alert.failed", event, result="failed",
                       detail={"channel": channel, "error": error, "retry": False})
                return False, error
            except smtplib.SMTPAuthenticationError as e:
                # 认证失败重试也不会成功，立刻失败并暴露原因
                error = _clip(_mask_text(f"SMTP 认证失败：{e}"), 200)
                _audit("alert.failed", event, result="failed",
                       detail={"channel": channel, "error": error, "retry": False})
                return False, error
            except Exception as e:  # noqa: BLE001 — 网络/协议错误可重试
                attempt += 1
                error = _clip(_mask_text(str(e)), 200)
                if attempt >= attempts:
                    _audit("alert.failed", event, result="failed",
                           detail={"channel": channel, "error": error})
                    return False, error
                if attempt - 1 < len(_RETRY_DELAYS):
                    time.sleep(_RETRY_DELAYS[attempt - 1])
        return False, "重试次数耗尽"

    # ---- 状态 ----

    def _load_state(self) -> dict[str, _KeyState]:
        path = self._state_path
        if path is None or not path.is_file():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        cutoff = time.time() - SENT_RETENTION_SECONDS
        out: dict[str, _KeyState] = {}
        for key, value in (raw.get("keys") or {}).items():
            try:
                last = float(value.get("last") or 0)
                if last < cutoff:
                    continue
                out[str(key)] = _KeyState(last_sent=last,
                                          count=int(value.get("count") or 0))
            except (TypeError, ValueError):
                continue
        return out

    def _save_state(self, force: bool = False) -> None:
        with self._lock:
            if not self._dirty and not force:
                return
            self._dirty = False
            data = {"version": 1, "keys": {
                key: {"last": st.last_sent, "count": st.count}
                for key, st in self._keys.items()
                if st.last_sent > 0
            }}
        path = self._state_path
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            os.replace(tmp, path)
        except OSError as e:
            log.warning("告警去重状态写入失败（忽略）：%s", e)

    def status(self) -> dict[str, Any]:
        with self._lock:
            recent = list(self._recent)[:10]
            queue_size = self._queue.qsize()
            last_error = self._last_error
        cfg = self._config.alerts
        return {
            "enabled": cfg.enabled,
            "queue": queue_size,
            "last_error": last_error,
            "recent": recent[:10],
            "channels": {
                "email": cfg.email.enabled and bool(cfg.email.smtp_host and cfg.email.to),
                "webhook": cfg.webhook.enabled and bool(cfg.webhook.url),
            },
        }


# ---- 模块级单例与便捷入口 ----

_DISPATCHER: AlertDispatcher | None = None
_DISPATCHER_LOCK = threading.Lock()


def configure(config: Any) -> AlertDispatcher:
    """按完整 AppConfig 注入/更新告警运行时（看板保存、调度器 reload 共用）。"""
    global _DISPATCHER
    with _DISPATCHER_LOCK:
        if _DISPATCHER is None:
            _DISPATCHER = AlertDispatcher(config)
        else:
            _DISPATCHER.update(config)
    return _DISPATCHER


def get_dispatcher() -> AlertDispatcher | None:
    return _DISPATCHER


def notify_task_event(kind: str, *, project: str, task_id: str, title: str,
                      headline: str = "", priority: str = "", status: str = "",
                      reason: str = "", summary: str = "", level: str = "",
                      extra: dict | None = None) -> None:
    """瞬时任务事件入口（完成/受阻/审查）；未配置或关闭时零开销。"""
    dispatcher = _DISPATCHER
    if dispatcher is None:
        return
    default_headline = {
        "task_done": f"任务已完成：{title}",
        "task_blocked": f"任务受阻，需要人工处理：{title}",
        "review_rejected": f"审查不通过：{title}",
        "review_pending": f"审查执行失败：{title}",
    }.get(kind, title)
    event = AlertEvent(
        kind=kind,
        level=level or _EVENT_LEVELS.get(kind, "ℹ 通知"),
        title=headline or default_headline,
        project=project, task_id=task_id, task_title=title,
        priority=priority, status=status, reason=reason,
        summary=summary,
        link=_dashboard_link(dispatcher._config),
        key=f"{kind}:{project}:{task_id}",
        extra=extra or {},
    )
    try:
        dispatcher.emit(event)
    except Exception:  # noqa: BLE001 — 告警旁路，任何异常都不能影响任务
        log.warning("告警入队失败（忽略）", exc_info=True)


def scan_tick(agents: dict | None = None, *, now: float | None = None) -> None:
    dispatcher = _DISPATCHER
    if dispatcher is None:
        return
    try:
        dispatcher.scan_tick(agents, now=now)
    except Exception:  # noqa: BLE001 — 扫描旁路
        log.warning("告警扫描异常（忽略）", exc_info=True)


def status() -> dict[str, Any]:
    dispatcher = _DISPATCHER
    if dispatcher is None:
        return {"enabled": False, "queue": 0, "last_error": "",
                "recent": [], "channels": {"email": False, "webhook": False}}
    return dispatcher.status()


def stop() -> None:
    dispatcher = _DISPATCHER
    if dispatcher is not None:
        dispatcher.stop()


def test_channel(config: Any, channel: str) -> dict[str, Any]:
    """看板「发送测试」：绕过规则/冷却，同步发一条测试告警。"""
    channel = str(channel or "").strip().lower()
    if channel not in ("email", "webhook"):
        return {"ok": False, "channel": channel, "error": "未知通道"}
    event = AlertEvent(
        kind="test",
        level="ℹ 测试",
        title="Orcsy 告警通道测试",
        project="orcsy",
        task_id="test",
        task_title="配置测试",
        status="test",
        summary="看到这条说明告警通道已配置成功。",
        link=_dashboard_link(config),
        key=f"test:{channel}:{time.time():.0f}",
        extra={"detail": "这是一条手动触发的测试告警。"},
    )
    dispatcher = AlertDispatcher(config)
    ok, error = dispatcher._deliver(channel, event, attempts=1)
    return {"ok": ok, "channel": channel, "error": error or ""}


__all__ = [
    "AlertDispatcher",
    "AlertEvent",
    "build_webhook_payload",
    "configure",
    "format_email",
    "get_dispatcher",
    "notify_task_event",
    "scan_tick",
    "send_email",
    "send_webhook",
    "status",
    "stop",
    "test_channel",
]
