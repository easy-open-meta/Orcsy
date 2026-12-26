"""Web 请求基础设施 / 鉴权 / 审计 / 登录 mixin（从 handler 拆出）。"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from http.cookies import SimpleCookie
from http.server import (
    BaseHTTPRequestHandler,
)

from orcsy.runtime.audit import get_audit_log
from orcsy.web.common import (
    _POST_AUDIT_ACTIONS,
    AUTH_COOKIE,
    SESSION_TTL,
    _is_https_request,
    get_client_ip,
    log,
)


class WebRequestMixin(BaseHTTPRequestHandler):
    """拆分出的 WebHandler 方法集。"""

    def log_message(self, fmt, *args):  # noqa: A002 — 静默默认访问日志
        pass

    # 慢请求计时在 _timed_dispatch（do_GET/do_POST 入口）：只计真正的处理段，
    # keep-alive 空闲等待不算（否则轮询间隔 5s 会让每条请求都被记成"慢 5s"）

    def _cors_headers(self) -> list[tuple[str, str]]:
        """为支持第三方系统/跨域单页调用生成标准 CORS 响应头。"""
        def _safe_header_value(value: object) -> str:
            # Origin 来自请求头、cors_origins 来自配置：去除 CR/LF 防响应头注入
            return str(value or "").replace("\r", "").replace("\n", "")

        origins = [_safe_header_value(x) for x in
                   (getattr(self.state.config.web, "cors_origins", None) or ["*"])]
        origins = [x for x in origins if x] or ["*"]
        req_origin = _safe_header_value(self.headers.get("Origin", ""))
        allow_origin = "*"
        if "*" not in origins and req_origin in origins:
            allow_origin = req_origin
        elif "*" not in origins and origins:
            allow_origin = origins[0]
        return [
            ("Access-Control-Allow-Origin", _safe_header_value(allow_origin)),
            ("Access-Control-Allow-Methods", "GET, POST, OPTIONS"),
            ("Access-Control-Allow-Headers", "Content-Type, Authorization, X-API-Key"),
            ("Access-Control-Max-Age", "86400"),
        ]

    def end_headers(self) -> None:  # noqa: N802 — BaseHTTPRequestHandler hook
        """把待发送的 JSON body 并入同一次 socket 写。

        Windows 默认接收窗口约 64KB：先写响应头、再单独 write(body) 时，大
        响应（例如 /api/state 的 70KB+）会在 sendall 处卡住，客户端只收到
        前 64KB。headers + body 合并成一次 sendall 可稳定送达。
        """
        body = getattr(self, "_body_after_headers", b"")
        if body:
            self._headers_buffer.append(b"\r\n")
            self._headers_buffer.append(body)
            self._body_after_headers = b""
            self.flush_headers()
        else:
            super().end_headers()

    def _json(self, obj: dict, code: int = 200,
              extra_headers: list[tuple[str, str]] | None = None) -> None:
        self._last_json_status = int(code)
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in self._cors_headers():
            self.send_header(name, value)
        for name, value in extra_headers or ():
            self.send_header(name, value)
        self._body_after_headers = body
        self.end_headers()

    def do_OPTIONS(self) -> None:  # noqa: N802
        """处理跨域预检请求（Preflight）：免鉴权直接返回允许的方法与头部。"""
        self.send_response(204)
        for name, value in self._cors_headers():
            self.send_header(name, value)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _read_raw_body(self) -> bytes:
        cached = getattr(self, "_raw_body_bytes", None)
        if cached is not None:
            return cached
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 1_000_000:
            self._raw_body_bytes = b""
            return b""
        self._raw_body_bytes = self.rfile.read(length)
        return self._raw_body_bytes

    def _read_body(self) -> dict:
        raw = self._read_raw_body()
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    # ---- 鉴权守卫 ----

    def _cookie_token(self) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        try:
            jar: SimpleCookie = SimpleCookie()
            jar.load(raw)
        except Exception:  # noqa: BLE001 — Cookie 头畸形按未登录处理
            return None
        morsel = jar.get(AUTH_COOKIE)
        return morsel.value if morsel else None

    def _bearer_token(self) -> str | None:
        """从 Authorization: Bearer <token_or_key> 提取凭证。"""
        auth_hdr = self.headers.get("Authorization", "").strip()
        if auth_hdr.lower().startswith("bearer "):
            val = auth_hdr[7:].strip()
            return val if val else None
        return None

    def _api_key(self) -> str | None:
        """从 X-API-Key 头提取静态 API 密钥。"""
        k = self.headers.get("X-API-Key", "").strip()
        return k if k else None

    # ---- 写操作审计（V1-R5） ----

    def _client_ip(self) -> str:
        try:
            return get_client_ip(self.client_address[0], self.headers,
                                 self.state.config.web.trusted_proxies)
        except Exception:  # noqa: BLE001 — 审计不能影响请求
            return ""

    def _actor_identity(self) -> str:
        """审计主体：API Key 只记哈希前缀；会话用户记 user；免鉴权记 local。"""
        for raw in (self._api_key(), self._bearer_token()):
            if raw and self.state.is_valid_api_key(raw):
                tag = hashlib.pbkdf2_hmac(
                    "sha256", raw.encode("utf-8"), b"orcsy-audit-actor-tag", 1000
                ).hex()[:8]
                return f"api_key:{tag}"
        bearer = self._bearer_token()
        if bearer and self.state.token_valid(bearer):
            return "user"
        cookie = self._cookie_token()
        if cookie and self.state.token_valid(cookie):
            return "user"
        if not self.state.auth_enabled:
            return "local"
        return "anonymous"

    def _audit(self, action: str, *, target: str = "", result: str = "ok",
               detail: object = None, actor: str | None = None) -> None:
        try:
            get_audit_log().record(
                action, actor=actor or self._actor_identity(),
                ip=self._client_ip(), target=target, result=result,
                detail=detail)
        except Exception:  # noqa: BLE001 — 审计失败不影响业务
            log.warning("审计写入失败（忽略）：%s", action, exc_info=True)

    @staticmethod
    def _audit_target(body: dict) -> str:
        project = str(body.get("project") or body.get("name")
                      or body.get("original_name") or "").strip()
        obj = str(body.get("id") or body.get("file")
                  or body.get("run_id") or "").strip()
        if project and obj:
            return f"{project}/{obj}"
        return project or obj

    def _audit_post(self, path: str, body: dict) -> None:
        action = _POST_AUDIT_ACTIONS.get(path)
        if not action:
            return
        status = int(getattr(self, "_last_json_status", 200) or 200)
        if status == 401:
            return  # 未认证请求由登录/失败日志覆盖，避免噪音
        result = "ok" if status < 400 else "error"
        detail: dict = {"status": status}
        if path in ("/api/config", "/api/task", "/api/project"):
            detail["keys"] = sorted(str(k) for k in body.keys())
        elif path == "/api/task/batch-create":
            # 只记行数与开关，不记标题/正文（审计不落任务内容）
            detail["dry_run"] = bool(body.get("dry_run"))
            raw_items = body.get("items")
            detail["lines"] = (len(raw_items) if isinstance(raw_items, list)
                               else len(str(body.get("text") or "").splitlines()))
            detail["skip_duplicates"] = bool(
                body.get("skip_duplicates", True))
            detail["include_archived"] = bool(body.get("include_archived"))
        elif path == "/api/task/import-markdown":
            # 只记文档数与开关，不记文件名/标题/正文
            detail["dry_run"] = bool(body.get("dry_run"))
            raw_files = body.get("files")
            detail["files"] = len(raw_files) if isinstance(raw_files, list) else 0
            detail["skip_duplicates"] = bool(
                body.get("skip_duplicates", True))
            detail["include_archived"] = bool(body.get("include_archived"))
        elif path == "/api/task/comments":
            # 只记元数据，不记评论正文（同审计日志「不记任务正文」约定）；
            # mentions 是服务端解析结果，请求 body 里没有，不记录假数据
            detail["chars"] = len(str(body.get("body") or ""))
        elif path == "/api/project/chat":
            # 群聊消息：只记元数据，不记正文（同评论口径）
            detail["chars"] = len(str(body.get("body") or ""))
        elif path == "/api/task/approval":
            detail["decision"] = "approved" if body.get("approved") else "rejected"
            detail["count"] = (len(body["ids"]) if isinstance(body.get("ids"), list)
                               else 1)
        elif path == "/api/task/rollback":
            detail["run_id"] = str(body.get("run_id") or "")[:80]
        elif path == "/api/task/review/disposition":
            detail["run_id"] = str(body.get("run_id") or "")[:80]
            detail["issue_id"] = str(body.get("issue_id") or "")[:40]
            detail["action"] = str(body.get("action") or "")[:20]
        self._audit(action, target=self._audit_target(body),
                    result=result, detail=detail,
                    actor=getattr(self, "_audit_actor", None))

    def _authorized(self) -> bool:
        """三模鉴权判定：未开鉴权放行；或通过 Bearer / X-API-Key / Cookie 任一凭据认证。"""
        if not self.state.auth_enabled:
            return True
        # 1. Bearer Token：兼容动态会话 Token 与静态 API Key
        bearer = self._bearer_token()
        if bearer:
            if self.state.token_valid(bearer) or self.state.is_valid_api_key(bearer):
                return True
        # 2. X-API-Key 请求头
        api_k = self._api_key()
        if api_k and self.state.is_valid_api_key(api_k):
            return True
        # 3. 会话 Cookie
        cookie_t = self._cookie_token()
        if cookie_t and self.state.token_valid(cookie_t):
            return True
        return False

    def _deny(self) -> None:
        self._json({"ok": False, "unauthorized": True,
                    "message": "未登录或会话已过期"}, 401)

    def _handle_risk_callback(self, provider_name: str) -> None:
        """外部 Provider 回调：免登录但必须验 HMAC；失败返回 JSON 而非跳登录。"""
        from orcsy.providers import ProviderError
        try:
            status = self.state.risk_approval_callback(
                provider_name, dict(self.headers), self._read_raw_body())
            self._json({"ok": True, "status": status})
        except ProviderError as exc:
            self._json({"ok": False, "message": str(exc)}, 401)
        except ValueError as exc:
            self._json({"ok": False, "message": str(exc)}, 400)

    def _handle_login(self, body: dict) -> None:
        # 限速锚定真实客户端 IP：直连 = 对端 IP；受信任反代（trusted_proxies）
        # 后 = X-Forwarded-For 链中最右侧不受信任的 IP。不采信不受信任来源的
        # 转发头——可伪造，限速会失去意义
        client_ip = get_client_ip(self.client_address[0], self.headers,
                                  self.state.config.web.trusted_proxies)
        remember = bool(body.get("remember_me"))
        result = self.state.login(str(body.get("password") or ""),
                                  client_ip=client_ip, remember=remember)
        if not result.get("ok"):
            self._audit("auth.login", actor="anonymous", target="password",
                        result="fail",
                        detail={"reason": result.get("message", "密码错误")})
            return self._json(
                {"ok": False, "message": result.get("message", "密码错误")}, 401)
        token = result.get("token")
        self._audit("auth.login", actor="user", target="session", result="ok",
                    detail={"remember": remember})
        if token:
            # Cookie 与 Bearer Token 双轨（移动端远程访问）：iOS Safari 等移动
            # 浏览器在反代/切网/息屏场景极易丢 Cookie，前端把响应体里的 token
            # 持久化到 localStorage，后续请求带 Authorization: Bearer，双保险
            ttl = int(result.get("expires_in") or SESSION_TTL)
            secure = "; Secure" if _is_https_request(self) else ""
            cookie = (f"{AUTH_COOKIE}={token}; HttpOnly; Path=/; "
                      f"Max-Age={ttl}; SameSite=Lax{secure}")
            self._json({"ok": True, "token": token, "expires_in": ttl},
                       extra_headers=[("Set-Cookie", cookie)])
        else:
            self._json({"ok": True})  # 鉴权未开启：无需会话

    # ---- 路由 ----

    # 超过该耗时的请求记一条慢请求日志：长任务期间如果某处理路径变慢
    # （锁竞争/大文件读/正则回溯），这里是唯一能留下证据的地方。
    # 顺带记录活跃线程数——线程泄漏（每轮执行留挂线程）会推高它。
    SLOW_REQUEST_MS = 2000

    def _timed_dispatch(self, handler) -> None:  # noqa: ANN001
        """只给真正的处理段计时。

        不能包 handle_one_request：HTTP/1.1 keep-alive 下它会在 readline 上
        阻塞等待同连接的下一条请求（轮询间隔 5s → 每条都被记成"慢 5s"，
        空闲连接则等到 75s 超时——全部是等待不是处理，日志全是噪音）。"""
        started = time.monotonic()
        try:
            handler()
        finally:
            dur_ms = round((time.monotonic() - started) * 1000)
            if dur_ms >= self.SLOW_REQUEST_MS:
                log.warning("慢请求 %s %s：%d ms（活跃线程 %d）",
                            getattr(self, "command", "?"),
                            getattr(self, "path", "?"),
                            dur_ms, threading.active_count())
