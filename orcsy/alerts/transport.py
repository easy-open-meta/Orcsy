"""告警发送通道：SMTP 邮件、Webhook 请求、loopback 校验与凭据解析（从 orcsy/alerts.py 拆出）。"""

from __future__ import annotations

import hashlib
import hmac
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from typing import Any

import httpx

import orcsy.security.egress as egress
from orcsy.alerts.format import log
from orcsy.security.secret_store import get_secret_store

_RETRYABLE_ATTEMPTS = 3
_RETRY_DELAYS = (1.0, 5.0)
class _NonRetryableError(RuntimeError):
    """4xx / 认证失败等重试也不会成功的错误。"""
def _resolve_secret(plain: str, ref: str) -> str:
    if ref:
        store = get_secret_store()
        if store is not None:
            try:
                return store.get(ref) or plain
            except Exception:  # noqa: BLE001 — 凭据库不可用时回退明文
                log.warning("读取告警凭据失败，回退配置值", exc_info=True)
    return plain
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


__all__ = [
    "_NonRetryableError",
    "_RETRYABLE_ATTEMPTS",
    "_RETRY_DELAYS",
    "_resolve_secret",
    "send_email",
    "_is_loopback_url",
    "urlparse_host",
    "send_webhook",
]
