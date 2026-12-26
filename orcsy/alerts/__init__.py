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

import json
import os
import queue
import smtplib as smtplib
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

from orcsy.alerts.format import _EVENT_LEVELS as _EVENT_LEVELS
from orcsy.alerts.format import MAX_BODY_CHARS as MAX_BODY_CHARS
from orcsy.alerts.format import MAX_SUMMARY_CHARS as MAX_SUMMARY_CHARS
from orcsy.alerts.format import AlertEvent as AlertEvent
from orcsy.alerts.format import _clip as _clip
from orcsy.alerts.format import _dashboard_link as _dashboard_link
from orcsy.alerts.format import _extra_lines as _extra_lines
from orcsy.alerts.format import _fmt_list as _fmt_list
from orcsy.alerts.format import _fmt_ts as _fmt_ts
from orcsy.alerts.format import _mask_text as _mask_text
from orcsy.alerts.format import _now_str as _now_str
from orcsy.alerts.format import _safe_clip as _safe_clip
from orcsy.alerts.format import build_webhook_payload as build_webhook_payload
from orcsy.alerts.format import format_email as format_email
from orcsy.alerts.format import log as log
from orcsy.alerts.transport import _RETRY_DELAYS as _RETRY_DELAYS
from orcsy.alerts.transport import _RETRYABLE_ATTEMPTS as _RETRYABLE_ATTEMPTS
from orcsy.alerts.transport import _is_loopback_url as _is_loopback_url
from orcsy.alerts.transport import _NonRetryableError as _NonRetryableError
from orcsy.alerts.transport import _resolve_secret as _resolve_secret
from orcsy.alerts.transport import send_email as send_email
from orcsy.alerts.transport import send_webhook as send_webhook
from orcsy.alerts.transport import urlparse_host as urlparse_host
from orcsy.config import AlertRuleConfig
from orcsy.runtime.claims import claims_state_dir
from orcsy.security.secret_store import ALERT_SMTP_SECRET_REF as ALERT_SMTP_SECRET_REF
from orcsy.security.secret_store import ALERT_WEBHOOK_SECRET_REF as ALERT_WEBHOOK_SECRET_REF

MAX_QUEUE = 500
SENT_RETENTION_SECONDS = 7 * 86400
STATE_FILENAME = "alerts_state.json"
@dataclass
class _KeyState:
    last_sent: float = 0.0
    count: int = 0     # 已重复次数（不含首次）
def _audit(action: str, event: AlertEvent, *, result: str = "ok",
           detail: dict | None = None) -> None:
    try:
        from orcsy.runtime.audit import record as audit_record
        audit_record(
            action, actor="system:alerts",
            target=f"{event.project}/{event.task_id}".strip("/"),
            result=result,
            detail={"kind": event.kind, "event_id": event.event_id, **(detail or {})},
        )
    except Exception:  # noqa: BLE001 — 审计旁路
        log.debug("告警审计写入失败（忽略）", exc_info=True)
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
        from orcsy.security.approvals import get_manager
        from orcsy.tasks.approval import find_task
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
        from orcsy.security.risk_approval import get_manager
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
        from orcsy.security.quorum_approval import get_manager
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
        from orcsy.tasks.approval import list_pending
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
        from orcsy.runtime.resilience import get_resilience_store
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
        from orcsy.runtime.budget import get_budget_config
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
    "log",
    "_EVENT_LEVELS",
    "MAX_BODY_CHARS",
    "MAX_SUMMARY_CHARS",
    "AlertEvent",
    "_now_str",
    "_fmt_ts",
    "_clip",
    "_mask_text",
    "_safe_clip",
    "_dashboard_link",
    "_fmt_list",
    "_extra_lines",
    "format_email",
    "build_webhook_payload",
    "_NonRetryableError",
    "_RETRYABLE_ATTEMPTS",
    "_RETRY_DELAYS",
    "_resolve_secret",
    "send_email",
    "_is_loopback_url",
    "urlparse_host",
    "send_webhook",
    "MAX_QUEUE",
    "SENT_RETENTION_SECONDS",
    "STATE_FILENAME",
    "_KeyState",
    "_audit",
    "AlertDispatcher",
    "_DISPATCHER",
    "_DISPATCHER_LOCK",
    "configure",
    "get_dispatcher",
    "notify_task_event",
    "scan_tick",
    "status",
    "stop",
    "test_channel",
]
