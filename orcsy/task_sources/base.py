"""任务源（Task Source）内核：统一数据模型、Provider 协议与 HTTP 助手。

设计见 docs/design-task-sources.md §3。适配器只负责「拉」：test / list_scopes / fetch；
去重、落盘、来源横幅与截断统一在 importer.py，配置清洗与注册表在包入口。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx

from orcsy.security.egress import EgressDenied
from orcsy.security.egress import check as egress_check

USER_AGENT = "orcsy-task-source/1"
MAX_BODY_CHARS = 20000          # 外部正文截断上限（与 Issues 导入一致）
MAX_TITLE_CHARS = 200           # 任务标题上限（与批量添加一致）
MAX_LABELS = 10
MAX_TASKS_PER_SYNC = 200        # 单次同步上限
MIN_PULL_INTERVAL = 60          # 自动拉取最小间隔（秒），防误填打爆外部 API

# 任务 ID / 文件名用：字母数字开头，允许 _ -，≤48
SOURCE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")
# provider 类型键：小写字母开头，允许小写字母/数字/下划线
PROVIDER_TYPE_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


class SourceError(Exception):
    """任务源错误：面向用户的中文信息，绝不含凭据。status 为非 0 时是上游 HTTP 状态码。"""

    def __init__(self, message: str, *, status: int = 0) -> None:
        super().__init__(message)
        self.status = int(status or 0)


@dataclass
class Scope:
    """可选的「面板 / 列表 / 项目」。"""

    id: str                  # 平台内稳定标识（execution_id / project / list_id）
    name: str                # 展示名
    parent: str = ""         # 上级展示（board / organization），仅 UI 用

    def to_dict(self) -> dict[str, str]:
        return {"id": self.id, "name": self.name, "parent": self.parent}


@dataclass
class ExternalTask:
    """适配器拉回的统一外部任务；正文须已转 Markdown 并截断。"""

    provider: str            # provider 短键（ado / zentao）
    source_id: str           # 项目内绑定的 source.id
    external_id: str         # 平台内 ID（Work Item ID / 任务号）
    title: str
    body: str = ""
    labels: list[str] = field(default_factory=list)
    priority: str = "P2"     # 已映射为 P0~P4
    url: str = ""
    status: str = ""         # 外部状态（只进来源行与 external_status）
    assigned_to: str = ""    # 外部负责人（只展示，不映射 assignee）
    updated_at: str = ""


class Provider(Protocol):
    """任务源适配器协议：cfg 为已清洗的 source 字典，credential 为已解析的凭据。"""

    key: str                 # 短键，进任务文件名
    label: str               # 展示名
    type: str                # 注册键（配置里的 type）

    def test(self, cfg: dict[str, Any], credential: str) -> dict[str, Any]:
        """鉴权 + 版本探测；成功返回可展示信息，失败抛 SourceError。"""

    def list_scopes(self, cfg: dict[str, Any], credential: str) -> list[Scope]:
        """返回可选面板/列表。"""

    def fetch(self, cfg: dict[str, Any], credential: str,
              scope: dict[str, Any]) -> list[ExternalTask]:
        """拉取未完成项（过滤已关闭、正文截断 ≤20k、标签 ≤10）。"""


def sanitize_url(url: str) -> str:
    """错误信息里只保留 scheme://host[:port]/path，剥离 userinfo 与查询串（可能带 token）。"""
    try:
        p = urlparse(str(url or ""))
        host = p.hostname or ""
        port = f":{p.port}" if p.port else ""
        path = p.path
        return f"{p.scheme}://{host}{port}{path}" if host else "(无效 URL)"
    except ValueError:
        return "(无效 URL)"


def validate_base_url(value: str, context: str = "base_url") -> str:
    """base_url 只允许 http(s) 且不得带用户名密码（凭据只走 SecretStore）。"""
    url = str(value or "").strip()
    if not url:
        raise SourceError(f"{context} 不能为空")
    try:
        p = urlparse(url)
    except ValueError as e:
        raise SourceError(f"{context} 不是合法 URL") from e
    if p.scheme not in ("http", "https") or not p.hostname:
        raise SourceError(f"{context} 必须是 http(s) 地址")
    if p.username or p.password:
        raise SourceError(f"{context} 不得包含用户名密码，请把凭据填到凭据栏")
    return url.rstrip("/")


def http_json(method: str, url: str, *, headers: dict[str, str] | None = None,
              params: dict[str, Any] | None = None,
              json_body: Any = None, data: Any = None,
              auth: tuple[str, str] | None = None,
              timeout: float = 30,
              with_headers: bool = False) -> Any:
    """统一 HTTP+JSON 助手：出网白名单校验、回环不走代理、传输层抖动退避重试。

    错误一律转 SourceError（信息里只出现脱敏后的 URL；status 带上游状态码）；
    401/403/429 给出可操作提示。传 ``with_headers=True`` 时返回 (json, headers)
    供需要读分页响应头的适配器使用。
    """
    safe = sanitize_url(url)
    try:
        egress_check(url, purpose="task_source")
    except EgressDenied as e:
        raise SourceError(str(e)) from e
    host = urlparse(url).hostname or ""
    trust_env = host not in ("127.0.0.1", "localhost", "::1")  # 回环地址不走系统代理
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})}
    last_err: Exception | None = None
    resp: httpx.Response | None = None
    for attempt in range(5):
        try:
            resp = httpx.request(method, url, headers=hdrs, params=params, json=json_body,
                                 content=data, auth=auth, timeout=timeout,
                                 trust_env=trust_env)
            break
        except httpx.HTTPError as e:
            last_err = e
            if attempt < 4 and isinstance(e, httpx.TransportError):
                # 本机代理阵发劫持出站建连（RST/超时），退避重试可自愈
                time.sleep(0.5 * (attempt + 1))
                continue
            raise SourceError(f"请求任务源失败：{safe}（{type(e).__name__}）") from e
    if resp is None:
        raise SourceError(f"请求任务源失败：{safe}（{type(last_err).__name__}）")
    if resp.status_code == 401:
        raise SourceError(f"任务源认证失败（401）：凭据缺失或无效。{safe}", status=401)
    if resp.status_code == 403:
        raise SourceError(f"任务源拒绝访问（403）：凭据权限不足或触发限流。{safe}", status=403)
    if resp.status_code == 404:
        raise SourceError(f"任务源地址不存在（404）：请检查 base_url 与面板路径。{safe}", status=404)
    if resp.status_code == 429:
        retry_after = resp.headers.get("Retry-After", "")
        hint = f"；请 {retry_after} 秒后重试" if retry_after.strip().isdigit() else ""
        raise SourceError(f"任务源限流（429）{hint}。{safe}", status=429)
    if resp.status_code >= 400:
        # 平台常见把可读原因放进 JSON 的 error/message（字符串）；仅取短文本，不泄露响应体
        detail = ""
        try:
            body = resp.json()
            if isinstance(body, dict):
                for key in ("error", "message"):
                    val = body.get(key)
                    if isinstance(val, str) and val.strip():
                        detail = val.strip().replace("\r", " ").replace("\n", " ")[:200]
                        break
        except Exception:
            pass
        suffix = f"（{detail}）" if detail else ""
        raise SourceError(f"任务源返回 HTTP {resp.status_code}{suffix}：{safe}",
                          status=resp.status_code)
    if resp.status_code == 204 or not resp.content:
        return ({}, resp.headers) if with_headers else {}
    try:
        parsed = resp.json()
    except ValueError as e:
        raise SourceError(f"任务源响应不是 JSON：{safe}") from e
    return (parsed, resp.headers) if with_headers else parsed
