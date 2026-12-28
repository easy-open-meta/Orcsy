"""外部告警自检：配置校验、统一邮件模板、规则冷却/重复、通道发送与安全边界。

覆盖：
- alerts 配置解析/校验与 save→load 往返（含 secret ref 不落明文）；
- 统一邮件模板：主题/首行/专属字段块/未知事件兜底/先脱敏后截断；
- 瞬时事件冷却、去重状态持久化（重启不重复轰炸）；
- 状态事件首次发送、按 repeat_interval 重发、max_repeats 封顶、解决后清键；
- 邮件通道（替身 smtplib）与 Webhook 通道（本地回环桩 + HMAC 签名）；
- egress 白名单拒绝非白名单 Webhook 主机。

运行：uv run python tests/test_alerts.py
"""

from __future__ import annotations

import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402

import orcsy.security.egress as egress  # noqa: E402
from orcsy import alerts
from orcsy.config import AppConfig, MaskingConfig, alert_to_yaml, parse_alerts_config
from orcsy.security.masking import configure as configure_masking


def _cfg(tmp: Path, *, email: bool = False, webhook: bool = False) -> AppConfig:
    cfg = AppConfig()
    cfg.source_path = tmp / "config.yaml"
    cfg.web.public_url = "https://orcsy.example.com"
    cfg.alerts = parse_alerts_config({
        "enabled": True,
        "email": {
            "enabled": email,
            "smtp_host": "smtp.example.com",
            "smtp_port": 465,
            "security": "ssl",
            "username": "alerts@example.com",
            "to": ["ops@example.com"],
            "from": "Orcsy <alerts@example.com>",
        },
        "webhook": {
            "enabled": webhook,
            "url": "https://hooks.example.com/orcsy",
        },
    })
    return cfg


def _wait_for(check, timeout: float = 3.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("等待条件超时")


def check_config_roundtrip_and_validation() -> None:
    raw = {
        "enabled": True,
        "email": {
            "enabled": True, "smtp_host": "smtp.example.com",
            "to": ["a@example.com"], "from": "o@example.com",
            "password_ref": "secret://orcsy/alerts/smtp",
        },
        "webhook": {"enabled": True, "url": "https://hooks.example.com/x"},
        "rules": {"task_done": {"enabled": False, "channels": ["email"]}},
    }
    cfg = parse_alerts_config(raw)
    assert cfg.enabled and cfg.email.enabled and cfg.webhook.enabled
    assert cfg.rules["task_done"].enabled is False
    assert cfg.rules["task_done"].channels == ["email"]
    assert cfg.rules["task_blocked"].enabled is True  # 未写的规则沿用默认
    yaml_doc = alert_to_yaml(cfg)
    assert "password" not in yaml_doc["email"], "有 ref 时不应写明文密码"
    assert yaml_doc["email"]["password_ref"] == "secret://orcsy/alerts/smtp"
    assert parse_alerts_config(yaml_doc).email.password_ref == "secret://orcsy/alerts/smtp"

    for bad in (
            {"email": {"enabled": True, "to": ["a@example.com"]}},          # 缺 host
            {"webhook": {"enabled": True, "url": "ftp://example.com/x"}},   # 非 http(s)
            {"rules": {"task_done": {"channels": ["sms"]}}},                # 未知通道
            {"scan_seconds": 1},                                            # 越界
    ):
        try:
            parse_alerts_config(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"应拒绝非法配置：{bad}")
    assert parse_alerts_config(None).enabled is False  # 缺省关闭
    print("ok: 告警配置解析/校验/secret ref 往返")


def check_email_template() -> None:
    configure_masking(MaskingConfig(enabled=True))
    cfg = _cfg(Path(tempfile.mkdtemp(prefix="orcsy-alert-fmt-")))
    ev = alerts.AlertEvent(
        kind="task_blocked", level="⚠ 受阻",
        title="任务受阻，需要人工处理",
        project="demo", task_id="T-1", task_title="修复导出",
        priority="P1", status="blocked", reason="review_rounds_exceeded",
        summary="连续 3 次审查不通过",
        link=alerts._dashboard_link(cfg),
        extra={"block_notes": "审查连续 3 次指出超时",
               "review_round": 3, "review_max_rounds": 3,
               "branch": "arranger/demo"},
    )
    subject, body = alerts.format_email(ev, cfg)
    assert subject == "[Orcsy][⚠ 受阻] demo · T-1 修复导出", subject
    for line in ("任务受阻，需要人工处理", "项目：demo", "任务：T-1 修复导出（P1）",
                 "原因：review_rounds_exceeded", "说明：审查连续 3 次指出超时",
                 "处理入口：https://orcsy.example.com/#/projects",
                 "事件 ID："):
        assert line in body, (line, body)

    # 先去脱敏后截断：长文本里的密钥应被替换，而不是被截成半截漏检
    secret = "sk-" + "a" * 30
    ev2 = alerts.AlertEvent(
        kind="task_done", level="✅ 已完成", title="任务已完成",
        project="p", task_id="t", task_title="演示", status="done",
        summary=secret + " tail", link="https://orcsy.example.com/#/projects",
    )
    _, body2 = alerts.format_email(ev2, cfg)
    assert secret not in body2 and "[REDACTED:" in body2, body2

    # 未知事件走通用骨架，不丢告警
    ev3 = alerts.AlertEvent(kind="mystery", title="未知事件", project="p",
                            summary="still delivered")
    subj3, body3 = alerts.format_email(ev3, cfg)
    assert "ℹ 通知" in subj3 and "still delivered" in body3
    print("ok: 统一邮件模板（主题/字段块/脱敏/兜底）")


class _FakeSMTP:
    records: list[dict] = []

    def __init__(self, *args, **kwargs) -> None:
        self.args = args
        self.kwargs = kwargs
        self.login_args = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        self.login_args = (user, password)

    def send_message(self, msg):
        _FakeSMTP.records.append({
            "msg": msg, "login": self.login_args, "kwargs": self.kwargs,
        })


def check_email_channel() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="orcsy-alert-mail-"))
    cfg = _cfg(tmp, email=True)
    cfg.alerts.email.password = "smtp-pass"
    saved = alerts.smtplib.SMTP_SSL
    _FakeSMTP.records.clear()
    alerts.smtplib.SMTP_SSL = _FakeSMTP  # type: ignore[assignment]
    try:
        alerts.send_email(cfg, "测试主题", "测试正文", kind="test", event_id="evt-1")
    finally:
        alerts.smtplib.SMTP_SSL = saved  # type: ignore[assignment]
    assert len(_FakeSMTP.records) == 1
    rec = _FakeSMTP.records[0]
    msg = rec["msg"]
    assert msg["Subject"] == "测试主题"
    assert msg["To"] == "ops@example.com"
    assert "alerts@example.com" in msg["From"]
    assert msg["X-Orcsy-Event"] == "test"
    assert rec["login"] == ("alerts@example.com", "smtp-pass")
    assert rec["kwargs"].get("timeout") == 15

    # 发件人只填显示名（如「Orcsy预警中心」）：邮箱回退用户名，不能当邮箱塞 From
    cfg.alerts.email.from_addr = "Orcsy预警中心"
    _FakeSMTP.records.clear()
    alerts.smtplib.SMTP_SSL = _FakeSMTP  # type: ignore[assignment]
    try:
        alerts.send_email(cfg, "测试主题", "测试正文", kind="test", event_id="evt-2")
    finally:
        alerts.smtplib.SMTP_SSL = saved  # type: ignore[assignment]
    assert "alerts@example.com" in _FakeSMTP.records[0]["msg"]["From"],         _FakeSMTP.records[0]["msg"]["From"]

    # 看板「发送测试」：同一配置同步发一条，返回 ok=True
    _FakeSMTP.records.clear()
    alerts.smtplib.SMTP_SSL = _FakeSMTP  # type: ignore[assignment]
    try:
        result = alerts.test_channel(cfg, "email")
    finally:
        alerts.smtplib.SMTP_SSL = saved  # type: ignore[assignment]
    assert result["ok"] is True and result["channel"] == "email", result
    assert len(_FakeSMTP.records) == 1
    print("ok: 邮件通道（SSL/认证/收件人/事件头/发送测试）")


class _HookHandler(BaseHTTPRequestHandler):
    status = 200
    records: list[dict] = []
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        type(self).records.append({
            "body": body, "headers": {k.lower(): v for k, v in self.headers.items()},
        })
        self.send_response(type(self).status)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()


def _send_webhook_retry(cfg: AppConfig, payload: str, *, kind: str,
                        event_id: str) -> None:
    """回环偶发 RST：仅对传输层异常重试；HTTP 5xx/4xx 业务异常原样抛出。"""
    last: Exception | None = None
    for attempt in range(10):
        try:
            alerts.send_webhook(cfg, payload, kind=kind, event_id=event_id)
            return
        except httpx.TransportError as exc:
            last = exc
            time.sleep(0.25 * (attempt + 1))
    raise last  # type: ignore[misc]


def check_webhook_channel() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _HookHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        tmp = Path(tempfile.mkdtemp(prefix="orcsy-alert-hook-"))
        cfg = _cfg(tmp, webhook=True)
        cfg.alerts.webhook.url = f"http://127.0.0.1:{server.server_port}/hook"
        cfg.alerts.webhook.secret = "hook-secret"
        _HookHandler.status = 200
        _HookHandler.records.clear()
        _send_webhook_retry(cfg, '{"id":"e1"}', kind="test", event_id="e1")
        rec = _HookHandler.records[0]
        assert rec["body"] == b'{"id":"e1"}'
        assert rec["headers"].get("x-orcsy-event") == "test"
        sig = rec["headers"].get("x-orcsy-alert-signature", "")
        ts = rec["headers"].get("x-orcsy-alert-timestamp", "")
        assert sig.startswith("sha256=") and ts, rec["headers"]
        import hashlib
        import hmac
        expected = hmac.new(b"hook-secret", ts.encode() + b"." + rec["body"],
                            hashlib.sha256).hexdigest()
        assert sig == f"sha256={expected}"

        _HookHandler.status = 500
        try:
            _send_webhook_retry(cfg, "{}", kind="test", event_id="e2")
        except alerts._NonRetryableError as e:
            raise AssertionError("5xx 应可重试而不是 NonRetryable") from e
        except RuntimeError:
            pass
        else:
            raise AssertionError("5xx 应抛错")

        _HookHandler.status = 404
        try:
            _send_webhook_retry(cfg, "{}", kind="test", event_id="e3")
        except alerts._NonRetryableError:
            pass
        else:
            raise AssertionError("4xx 应为不可重试错误")
        print("ok: Webhook 通道（回环/JSON/事件头/HMAC/5xx 重试分类）")
    finally:
        server.shutdown()
        server.server_close()


def check_cooldown_and_persistence() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="orcsy-alert-state-"))
    cfg = _cfg(tmp, email=True, webhook=True)
    cfg.alerts.rules["task_done"].cooldown_seconds = 3600
    sent: list[str] = []
    saved_mail, saved_hook = alerts.send_email, alerts.send_webhook
    alerts.send_email = lambda *a, **k: sent.append("email")
    alerts.send_webhook = lambda *a, **k: sent.append("webhook")
    try:
        d = alerts.AlertDispatcher(cfg)
        d.update(cfg)
        alerts._DISPATCHER = d
        alerts.notify_task_event("task_done", project="p", task_id="t1",
                                 title="任务A", status="done")
        _wait_for(lambda: len(sent) == 2)  # email + webhook
        alerts.notify_task_event("task_done", project="p", task_id="t1",
                                 title="任务A", status="done")
        time.sleep(0.2)
        assert len(sent) == 2, "冷却窗口内不应重复发送"
        with d._lock:
            d._keys["task_done:p:t1"].last_sent -= 7200
        alerts.notify_task_event("task_done", project="p", task_id="t1",
                                 title="任务A", status="done")
        _wait_for(lambda: len(sent) == 4)
        d.stop()

        # 重启：去重状态持久化，冷却内不再重复发送
        d2 = alerts.AlertDispatcher(cfg)
        assert "task_done:p:t1" in d2._keys
        d2.update(cfg)
        alerts._DISPATCHER = d2
        alerts.notify_task_event("task_done", project="p", task_id="t1",
                                 title="任务A", status="done")
        time.sleep(0.2)
        assert len(sent) == 4, "重启后不应重复轰炸"
        d2.stop()
    finally:
        alerts._DISPATCHER = None
        alerts.send_email, alerts.send_webhook = saved_mail, saved_hook
    print("ok: 瞬时事件冷却 + 去重状态跨重启")


def check_stateful_scan_repeat() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="orcsy-alert-scan-"))
    cfg = _cfg(tmp, email=True, webhook=True)
    rule = cfg.alerts.rules["approval_pending"]
    rule.repeat_interval_seconds = 60
    rule.max_repeats = 1
    sent: list[str] = []
    saved_mail, saved_hook = alerts.send_email, alerts.send_webhook
    alerts.send_email = lambda *a, **k: sent.append("email")
    alerts.send_webhook = lambda *a, **k: sent.append("webhook")
    try:
        d = alerts.AlertDispatcher(cfg)
        d.update(cfg)
        pending = [alerts.AlertEvent(
            kind="approval_pending", level="⏸ 待审批",
            title="有一项审批等待处理：run_command",
            project="p", task_id="t1", task_title="演示",
            status="awaiting_approval", key="approval:tool:1",
            extra={"type": "tool", "id": "1", "detail": "run_command"},
        )]
        d._tool_approval_events = lambda agents: list(pending)  # type: ignore[assignment]
        for name in ("_risk_approval_events", "_quorum_approval_events",
                     "_task_approval_events", "_paused_events", "_budget_events"):
            setattr(d, name, lambda *a: [])
        now = time.time()
        d.scan_tick({}, now=now)
        _wait_for(lambda: len(sent) == 2)
        d.scan_tick({}, now=now + 30)
        time.sleep(0.15)
        assert len(sent) == 2, "未到重复间隔不应重发"
        d.scan_tick({}, now=now + 61)
        _wait_for(lambda: len(sent) == 4)  # 第 1 次重复（email+webhook）
        d.scan_tick({}, now=now + 200)
        time.sleep(0.15)
        assert len(sent) == 4, "超过 max_repeats 不应再发"
        d._tool_approval_events = lambda agents: []  # type: ignore[assignment]
        d.scan_tick({}, now=now + 300)
        assert "approval:tool:1" not in d._keys, "解决后应清理去重键"
        d.stop()
    finally:
        alerts.send_email, alerts.send_webhook = saved_mail, saved_hook
    print("ok: 状态事件首次提醒/重复间隔/次数上限/解决后清键")


def check_egress_denied() -> None:
    cfg = _cfg(Path(tempfile.mkdtemp(prefix="orcsy-alert-egress-")), webhook=True)
    egress.init_egress(cfg)  # 先按配置推导白名单（hooks.example.com）
    cfg.alerts.webhook.url = "https://not-allowed.example.com/hook"
    try:
        try:
            alerts.send_webhook(cfg, "{}", kind="test", event_id="e")
        except egress.EgressDenied:
            pass
        else:
            raise AssertionError("非白名单 Webhook 主机应被拒绝")
    finally:
        egress.reset_for_tests()
    print("ok: Webhook 走 egress 白名单（非白名单拒绝）")


def main() -> int:
    _stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(_stdout_reconfigure):
        _stdout_reconfigure(encoding="utf-8", errors="replace")
    check_config_roundtrip_and_validation()
    check_email_template()
    check_email_channel()
    check_webhook_channel()
    check_cooldown_and_persistence()
    check_stateful_scan_repeat()
    check_egress_denied()
    print("\n外部告警测试全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
