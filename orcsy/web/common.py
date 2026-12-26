"""Web 层公共常量与辅助函数（从 orcsy/web.py 拆出，P1 巨石文件拆分）。

会话/Cookie 常量、审计动作白名单、掩码、客户端 IP、局域网地址、二维码等纯函数；
被 web_state / web_handler 共用，对外仍经 `orcsy.web` 导入。"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from functools import wraps
from http.server import BaseHTTPRequestHandler

from orcsy.runtime.logging_setup import get_logger
from orcsy.security.secret_store import get_secret_store

log = get_logger("web")

_NAME_RE = re.compile(r"^[\w][\w\-]*$")

# 登录会话：Cookie 名与有效期（秒）；会话仅存内存，进程重启后需重新登录
AUTH_COOKIE = "orcsy_session"
SESSION_TTL = 7 * 24 * 3600
# 「记住我」会话有效期：手机远程访问场景息屏/切网频繁，短会话极易掉登录
SESSION_TTL_REMEMBER = 30 * 24 * 3600

# 写操作审计动作映射（V1-R5）：只记改变状态的 POST，GET 只记 API Key 使用
_POST_AUDIT_ACTIONS = {
    "/api/logout": "auth.logout",
    "/api/task": "task.save",
    "/api/task/batch-create": "task.batch_create",
    "/api/task/import-markdown": "task.markdown_import",
    "/api/task/status": "task.status",
    "/api/task/reorder": "task.reorder",
    "/api/task/stop": "task.stop",
    "/api/task/rollback": "task.rollback",
    "/api/exec-sandbox/cleanup": "settings.sandbox_cleanup",
    "/api/task/review/disposition": "task.review_disposition",
    "/api/task/delete": "task.delete",
    "/api/task/delete-batch": "task.delete_batch",
    "/api/task/clear": "task.clear",
    "/api/config": "settings.save",
    "/api/alerts/test": "alerts.test",
    "/api/project": "project.save",
    "/api/project/delete": "project.delete",
    "/api/project/commit": "project.commit",
    "/api/project/discard": "project.discard",
    "/api/project/git-init": "project.git_init",
    "/api/project/issues-sync": "project.issues_sync",
    "/api/project/chat": "project.chat",
    "/api/project/resume": "project.resume",
    "/api/approval": "approval.respond",
    "/api/task/comments": "task.comment",
    "/api/task/approval/request": "task.approval_request",
    "/api/task/approval": "task.approval",
    "/api/task/adopt-comments": "task.adopt_comments",
    "/api/skill": "skill.save",
    "/api/skill/remove": "skill.remove",
    "/api/skill/enabled": "skill.toggle",
    "/api/skill/import": "skill.import",
    "/api/skill/import-batch": "skill.import_batch",
    "/api/mirror/apply": "mirror.apply",
    "/api/app-autostart": "app.autostart",
    "/api/app-restart": "app.restart",
    "/api/update/apply": "update.apply",
    "/api/update/install": "update.install",
    "/api/runlog/migration/retry": "runlog.migration_retry",
}

# 浏览目录时忽略的噪音项
_DIR_IGNORE = {"$Recycle.Bin", "System Volume Information", "Windows", "AppData",
               "node_modules", ".git", ".venv", "__pycache__", ".worktree-arranger"}


def _secret_transaction(fn):  # noqa: ANN001, ANN202 — 简单装饰器
    """看板保存失败时回滚本次写入的 SecretStore 变更。"""
    @wraps(fn)
    def wrapper(*args, **kwargs):  # noqa: ANN002, ANN003
        store = get_secret_store()
        if store is None:
            return fn(*args, **kwargs)
        store.begin_transaction()
        try:
            result = fn(*args, **kwargs)
        except BaseException:
            store.rollback_transaction()
            raise
        store.commit_transaction()
        return result
    return wrapper


def mask_secret(value: str) -> str:
    """设置页展示用的掩码：保留首尾各 4 位可辨认，其余打码；短值/空值全打码。

    密钥/令牌绝不随 /api/state 明文外发（安全审计 2026-11-04 H2）：已配置的
    事实 + 首尾可辨认片段足够设置页提示「留空保持不变」。
    """
    v = (value or "").strip()
    if not v:
        return ""
    if len(v) <= 12:
        return "••••••••"
    return f"{v[:4]}…{v[-4:]}"


def _mask_alert_url(url: str) -> str:
    """告警 Webhook URL 常把 token 放在 path/query：回显只留 scheme://host/…"""
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        from urllib.parse import urlparse
        parsed = urlparse(raw)
        if parsed.hostname:
            return f"{parsed.scheme}://{parsed.hostname}/…"
    except ValueError:
        pass
    return "••••••••"


def _http_status_hint(status: int) -> str:
    """把 HTTP 状态码翻译成普通用户能看的原因提示（存储目标推送失败用）。"""
    return {
        400: "请求无效（HTTP 400）",
        401: "鉴权失败：用户名/密码不正确",
        403: "无权限写入（HTTP 403）",
        404: "路径不存在：WebDAV 地址可能不对",
        405: "目标不支持 PUT（可能不是 WebDAV 目录）",
        409: "目录不存在、不可写或被占用（HTTP 409）",
        423: "资源被锁定（HTTP 423）",
        507: "存储空间不足（HTTP 507）",
    }.get(status, f"HTTP {status}")


def _is_ip_trusted(ip_str: str, trusted_list: list[str]) -> bool:
    """判断 IP 是否属于受信任代理名单（支持单 IP 与 CIDR 网段；非法值按不信任处理）。"""
    try:
        addr = ipaddress.ip_address(ip_str.strip())
        for net in trusted_list or ():
            net_s = str(net).strip()
            if not net_s:
                continue
            if "/" in net_s:
                if addr in ipaddress.ip_network(net_s, strict=False):
                    return True
            elif addr == ipaddress.ip_address(net_s):
                return True
    except ValueError:
        return False
    return False


def get_client_ip(peer_ip: str, headers, trusted_proxies: list[str]) -> str:
    """安全解析真实客户端 IP（移动端远程访问：反代/穿透部署下的登录限速锚点）。

    只有当直连对端 IP 属于 trusted_proxies 时，才允许采信 X-Forwarded-For /
    X-Real-IP，且取代理链路中最右侧不受信任的 IP（防伪造）；否则一律使用
    直连对端 IP。这样反代部署下限速锁定的是真实外网客户端，而不是恒等于
    127.0.0.1 的对端——避免本机被误锁导致整个看板拒绝服务（DoS）。
    headers 传请求头对象（BaseHTTPRequestHandler.headers 或同构 dict/Mapping）。
    """
    peer_ip = str(peer_ip or "")
    if not _is_ip_trusted(peer_ip, trusted_proxies):
        return peer_ip

    def _hdr(name: str) -> str:
        try:
            return str(headers.get(name) or "").strip()
        except Exception:  # noqa: BLE001 — 畸形头按缺失处理
            return ""

    xff = _hdr("X-Forwarded-For")
    if not xff:
        return _hdr("X-Real-IP") or peer_ip
    ips = [item.strip() for item in xff.split(",") if item.strip()]
    for ip in reversed(ips):
        if not _is_ip_trusted(ip, trusted_proxies):
            return ip
    return ips[0] if ips else peer_ip


def lan_ipv4_addresses() -> list[str]:
    """枚举本机非回环局域网 IPv4 地址（手机扫码/连接向导用；标准库零探测流量）。

    UDP connect 技巧取默认路由源地址（不实际发包）+ getaddrinfo(hostname) 补齐
    多网卡。候选按「手机可达概率」排序而非默认路由优先：装了 VPN/代理的机器
    默认路由常指向虚拟 tun 网卡（198.18.0.0/15 假 IP 网段等），手机在同一 Wi-Fi
    根本够不到——真实局域网网段（192.168.x → 172.16-31.x → 10.x）排前，
    虚拟/基准测试网段排最后。去重并剔除回环/链路本地。
    """
    found: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0)
            s.connect(("8.8.8.8", 80))  # 不发任何包：只为触发内核选路，取源 IP
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = str(info[4][0] or "")
            if ip and not ip.startswith(("127.", "169.254.")):
                found.append(ip)
    except OSError:
        pass
    # 去重保序；过滤明显非局域网的 0.0.0.0
    seen: set[str] = set()
    candidates: list[str] = []
    for ip in found:
        if ip and ip != "0.0.0.0" and ip not in seen:
            seen.add(ip)
            candidates.append(ip)

    def _rank(ip: str) -> int:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return 9
        if addr in ipaddress.ip_network("198.18.0.0/15"):   # VPN 假 IP/基准测试网段
            return 8
        if addr in ipaddress.ip_network("192.168.0.0/16"):  # 家用/办公 Wi-Fi 最常见
            return 0
        if addr in ipaddress.ip_network("172.16.0.0/12"):   # Docker/内网段
            return 2
        if addr in ipaddress.ip_network("10.0.0.0/8"):      # 企业内网/部分 VPN
            return 3
        return 5

    return sorted(candidates, key=lambda ip: (_rank(ip), candidates.index(ip)))


def qr_svg(text: str, scale: int = 6) -> str | None:
    """生成 SVG 二维码文本（手机连接向导用）；segno 不可用时返回 None 优雅降级。"""
    if not text:
        return None
    try:
        import io

        import segno

        buf = io.BytesIO()  # segno 的 SVG 写入器按 bytes 输出
        segno.make(text, error="m").save(buf, kind="svg", scale=scale, border=2)
        return buf.getvalue().decode("utf-8")
    except Exception:  # noqa: BLE001 — 二维码生成失败不影响主流程
        return None


def _is_https_request(handler: BaseHTTPRequestHandler) -> bool:
    """请求是否经由 HTTPS 到达用户：X-Forwarded-Proto: https 且对端是受信任
    代理（proto 头可伪造，不受信任来源不采信——误设 Secure 会弄坏 Cookie 回传）。
    用于给会话 Cookie 追加 Secure 标记（移动端 PWA/反代 HTTPS 部署）。"""
    proto = str(handler.headers.get("X-Forwarded-Proto") or "").strip().lower()
    if proto != "https":
        return False
    return _is_ip_trusted(handler.client_address[0],
                          handler.state.config.web.trusted_proxies)


# 新项目/导入项目的 AGENT.md 初始内容：统一走 templates.default_guide（唯一来源）


def read_log_tail(path: str, max_bytes: int = 60000) -> str:
    # 尾部窗口取 60KB：日志里现在有模型思考内容（每轮可达数千字），
    # 窗口太小会只剩最近一两条，看板里看不到执行主线
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            return f.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _browse_root_entries(os_name: str, home: str) -> list[str]:
    """目录选择器「根入口」清单：Windows 列盘符；POSIX 列常用根目录
    （含 Docker 部署约定的 /data /projects）；用户目录仅存在时列出——
    不存在的目录列出来就是点不进去的死链接（Linux/容器部署曾踩过）。

    参数化 os_name/home、只用 os.path 字符串接口：两个平台分支都能在
    Windows 上直接单测（不触发 pathlib 的平台 flavor 限制）。"""
    roots: list[str] = []
    if os_name == "nt":
        import string

        for letter in string.ascii_uppercase:
            drive = f"{letter}:/"
            if os.path.isdir(drive):
                roots.append(drive)
    else:
        for cand in ("/", "/home", "/data", "/projects",
                     "/mnt", "/media", "/opt", "/srv"):
            if os.path.isdir(cand):
                roots.append(cand)
    for sub in ("Documents", "Desktop", "Downloads"):
        d = os.path.join(home, sub)
        if os.path.isdir(d):
            roots.append(d)
    return roots

__all__ = [
    "AUTH_COOKIE",
    "SESSION_TTL",
    "SESSION_TTL_REMEMBER",
    "_DIR_IGNORE",
    "_NAME_RE",
    "_POST_AUDIT_ACTIONS",
    "_browse_root_entries",
    "_http_status_hint",
    "_is_https_request",
    "_is_ip_trusted",
    "_mask_alert_url",
    "_secret_transaction",
    "get_client_ip",
    "lan_ipv4_addresses",
    "log",
    "mask_secret",
    "qr_svg",
    "read_log_tail",
]
