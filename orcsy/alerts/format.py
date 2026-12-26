"""告警事件模型与通知格式化：邮件/Webhook 文本、时间/脱敏/链接拼装（从 orcsy/alerts.py 拆出）。"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from orcsy.config import AlertConfig
from orcsy.runtime.logging_setup import get_logger
from orcsy.security.masking import MaskingSession

log = get_logger("alerts")
MAX_BODY_CHARS = 8000
MAX_SUMMARY_CHARS = 500
_EVENT_LEVELS: dict[str, str] = {
    "task_done": "✅ 已完成",
    "task_blocked": "⚠ 受阻",
    "review_rejected": "⚠ 审查退回",
    "review_pending": "⚠ 审查异常",
    "approval_pending": "⏸ 待审批",
    "project_paused": "⛔ 熔断",
    "budget_paused": "⛔ 预算暂停",
}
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
]
