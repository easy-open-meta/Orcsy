"""auth 领域 AppState mixin（从 web_state.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import time

from orcsy.security.auth import verify_password
from orcsy.web.common import SESSION_TTL, SESSION_TTL_REMEMBER


class WebStateAuthMixin:
    """AppState 的 auth 领域方法集；由 web_state.AppState 继承组合。"""

    LOGIN_WINDOW = 600.0      # 失败计数滑窗：10 分钟
    LOGIN_MAX_FAILS = 5       # 窗口内允许的失败次数
    LOGIN_LOCKOUT = 900.0     # 触发后的锁定时长：15 分钟
    LOGIN_FAIL_DELAY = 0.8    # 每次失败/锁定响应的延迟：抬高暴力破解成本

    @property
    def auth_enabled(self) -> bool:
        """配置了登录密码或静态 API Key 即开启鉴权；均留空 = 关闭（本机使用零打扰）。"""
        return bool(self.config.web.auth_password) or bool(self.config.web.api_keys)

    def is_valid_api_key(self, key: str | None) -> bool:
        """校验静态 API 密钥（恒定时间比对，抗时序侧信道攻击）。"""
        if not key or not self.config.web.api_keys:
            return False
        k = str(key).strip()
        for valid_key in self.config.web.api_keys:
            if valid_key and hmac.compare_digest(k, str(valid_key).strip()):
                return True
        return False

    def login(self, password: str, client_ip: str = "",
              remember: bool = False) -> dict:
        """校验登录密码；成功颁发会话 token（由 handler 负责下发 Cookie 与响应体）。

        限速（L1）：同 IP 滑窗内失败达 LOGIN_MAX_FAILS 次即锁定 LOGIN_LOCKOUT
        秒，锁定期间直接拒绝、不做密码比对；登录成功清零该 IP 的失败计数。
        remember=True 时签发长有效期会话（30 天）：手机远程访问息屏/切网频繁，
        短会话极易掉登录；token 同时随响应体下发（Bearer 双轨鉴权）。
        """
        if not self.auth_enabled:
            return {"ok": True, "token": None, "expires_in": 0}
        now = time.time()
        with self._auth_lock:
            locked_until = self._login_locked_until.get(client_ip, 0.0)
            if locked_until and now >= locked_until:  # 锁定期满：恢复尝试
                self._login_locked_until.pop(client_ip, None)
                locked_until = 0.0
            if not locked_until:
                stamps = [t for t in self._login_failures.get(client_ip, [])
                          if now - t < self.LOGIN_WINDOW]
                if len(stamps) >= self.LOGIN_MAX_FAILS:
                    # 滑窗内失败达上限：锁定 LOGIN_LOCKOUT（独立于滑窗——
                    # 不是等 10 分钟窗口过期就自动解锁），期满重新计数
                    locked_until = now + self.LOGIN_LOCKOUT
                    self._login_locked_until[client_ip] = locked_until
                    self._login_failures[client_ip] = []
                else:
                    self._login_failures[client_ip] = stamps
        if locked_until > now:
            time.sleep(self.LOGIN_FAIL_DELAY)  # 与失败延迟一致：锁定期间也抬高探测成本
            return {"ok": False,
                    "message": "尝试次数过多，账号已临时锁定，请 15 分钟后再试"}
        if not verify_password(str(password or ""), self.config.web.auth_password):
            time.sleep(self.LOGIN_FAIL_DELAY)  # 失败延迟：抬高暴力破解成本
            with self._auth_lock:
                self._login_failures.setdefault(client_ip, []).append(now)
            return {"ok": False, "message": "密码错误"}
        token = secrets.token_urlsafe(32)
        ttl = SESSION_TTL_REMEMBER if remember else SESSION_TTL
        with self._auth_lock:
            self._login_failures.pop(client_ip, None)  # 成功即清零失败计数
            self._login_locked_until.pop(client_ip, None)
            self._prune_sessions()
            self._auth_tokens[token] = time.time() + ttl
            self._save_sessions()
        return {"ok": True, "token": token, "expires_in": int(ttl)}

    def _clear_login_throttle(self) -> None:
        """清空登录限速状态（密码变更/测试重置用）：旧失败不应继续锁新密码。"""
        with self._auth_lock:
            self._login_failures.clear()
            self._login_locked_until.clear()

    def logout(self, token: str | None) -> dict:
        with self._auth_lock:
            self._auth_tokens.pop(token or "", None)
            self._save_sessions()
        return {"ok": True}

    def token_valid(self, token: str | None) -> bool:
        if not token:
            return False
        with self._auth_lock:
            expiry = self._auth_tokens.get(token)
            if expiry is None:
                return False
            if expiry < time.time():
                del self._auth_tokens[token]
                return False
            return True

    def auth_status(self, token: str | None, api_key: str | None = None) -> dict:
        enabled = self.auth_enabled
        authed = ((not enabled)
                  or self.token_valid(token)
                  or self.is_valid_api_key(token)
                  or self.is_valid_api_key(api_key))
        # app 标记供启动时的「已有实例」探测使用：/api/auth 是免登录端点，
        # 带鉴权也能识别出这是 Orcsy，而不是把 401 当成端口被别的程序占用。
        return {"ok": True, "app": "orcsy", "enabled": enabled, "authed": authed}

    def _prune_sessions(self) -> None:
        """清掉过期会话（调用方须持有 _auth_lock）。"""
        now = time.time()
        self._auth_tokens = {t: e for t, e in self._auth_tokens.items() if e >= now}
        self._save_sessions()

    def _load_sessions(self) -> None:
        """启动时恢复持久化的会话（过期条目顺带剔除；文件缺失/损坏按空处理）。"""
        try:
            raw = json.loads(self._auth_store.read_text(encoding="utf-8"))
            now = time.time()
            self._auth_tokens = {str(k): float(v) for k, v in raw.items()
                                 if isinstance(v, (int, float)) and float(v) > now}
        except (OSError, ValueError, AttributeError):
            self._auth_tokens = {}

    def _save_sessions(self) -> None:
        """会话落盘（原子写；失败仅失去跨重启免登录，不影响本次登录）。"""
        try:
            tmp = self._auth_store.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._auth_tokens), encoding="utf-8")
            os.replace(tmp, self._auth_store)
            try:
                os.chmod(self._auth_store, 0o600)  # 令牌文件仅属主可读
            except OSError:
                pass
        except OSError:
            pass

    def _invalidate_sessions(self) -> None:
        """密码变更/清除后注销全部会话：旧 Cookie 立即失效，需用新密码重登。

        顺带清空登录限速状态：旧密码时期的失败/锁定不应妨碍新密码登录。
        """
        with self._auth_lock:
            self._auth_tokens.clear()
            self._save_sessions()
            self._login_failures.clear()
            self._login_locked_until.clear()
