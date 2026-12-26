"""本地调试工具集：驱动本地浏览器、管理开发服务与调试本地 API。

包含三大组共 14 个工具：
- dev_server 组（3 个）：dev_server_start, dev_server_logs, dev_server_stop
- http_request（1 个）：本地与内网 API 测试
- browser 组（10 个）：browser_navigate, browser_snapshot, browser_click,
  browser_type, browser_wait, browser_screenshot, browser_console,
  browser_network, browser_eval, browser_close
"""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin, urlparse

from orcsy.runtime.logging_setup import get_logger
from orcsy.runtime.runner import AppSideExecRefused
from orcsy.security.hosts import assert_host_allowed, extract_host_and_port

if TYPE_CHECKING:
    from orcsy.tools import ToolContext

log = get_logger("tools_debug")

MAX_HTTP_RESPONSE_CHARS = 8000
MAX_REDIRECT_HOPS = 5
REDIRECT_STATUSES = frozenset((301, 302, 303, 307, 308))


def _ensure_session(ctx: ToolContext) -> object:
    session = getattr(ctx, "session", None)
    if session is None:
        raise RuntimeError("当前任务未初始化调试会话（未开启本地调试或测试环境未注入 session）")
    return session


def _note_app_side_refusal(ctx: ToolContext, target: str) -> None:
    """App 侧执行被策略拒绝：往运行台账写一条安全事件（台账旁路，不影响返回）。"""
    recorder = getattr(ctx, "run_recorder", None)
    if recorder is None:
        return
    try:
        recorder.event("security_event", action="app_side_exec_refused", target=target)
    except Exception:  # noqa: BLE001 — 台账旁路
        pass


# ---- 1. dev_server 系列工具 ----

def tool_dev_server_start(ctx: ToolContext, args: dict) -> str:
    session = _ensure_session(ctx)
    name = str(args.get("name", "")).strip()
    command = args.get("command", [])
    cwd_rel = str(args.get("cwd", ".")).strip()
    ready_url = str(args.get("ready_url", "")).strip()
    ready_timeout = int(args.get("ready_timeout_seconds", 60) or 60)
    custom_env = args.get("env")
    if custom_env is not None and not isinstance(custom_env, dict):
        return "错误：env 必须是键值对字典"

    try:
        res = session.services.start(
            name,
            command,
            cwd_rel=cwd_rel,
            ready_url=ready_url,
            ready_timeout_seconds=ready_timeout,
            custom_env=custom_env,
            stop_event=ctx.stop_event,
        )
        return (
            f"服务 '{res['name']}' 已成功在后台启动：\n"
            f"- 进程 PID：{res['pid']}\n"
            f"- 分配端口：{res['port']}\n"
            f"- 基础地址：{res['base_url']}\n"
            f"- 服务状态：已就绪（可调用 dev_server_logs 查看实时日志或用 http_request 调试）"
        )
    except AppSideExecRefused as e:
        _note_app_side_refusal(ctx, "dev_server_start")
        return (
            f"错误：{e}"
            "Runner 模式下暂不支持后台常驻服务（迁移到 Runner 尚未实现）："
            "短时命令改用 run_command；确实需要常驻服务的调试，调用 finish(action=blocked) "
            "说明所需环境，不要反复重试。")
    except Exception as e:
        return f"错误：启动服务失败：{e}"


def tool_dev_server_logs(ctx: ToolContext, args: dict) -> str:
    session = _ensure_session(ctx)
    name = str(args.get("name", "")).strip()
    if not name:
        return "错误：name 不能为空"
    tail = int(args.get("tail", 80) or 80)
    since_last = bool(args.get("since_last", False))
    return session.services.logs(name, tail=tail, since_last=since_last)


def tool_dev_server_stop(ctx: ToolContext, args: dict) -> str:
    session = _ensure_session(ctx)
    name = args.get("name")
    if name is not None:
        name = str(name).strip() or None
    return session.services.stop(name)


# ---- 2. http_request 本地 API 调试工具 ----

def tool_http_request(ctx: ToolContext, args: dict) -> str:
    session = _ensure_session(ctx)
    raw_url = str(args.get("url", "")).strip()
    if not raw_url:
        return "错误：url 不能为空"

    method = str(args.get("method", "GET")).strip().upper()
    allowed_methods = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
    if method not in allowed_methods:
        return f"错误：不支持的 HTTP 方法 '{method}'（允许：{', '.join(sorted(allowed_methods))}）"

    parsed = urlparse(raw_url)
    if parsed.scheme not in ("http", "https"):
        return f"错误：仅支持 http 或 https 协议（当前：{parsed.scheme or '空'}）"

    headers = args.get("headers")
    if headers is not None and not isinstance(headers, dict):
        return "错误：headers 必须是键值对字典"
    clean_headers = {str(k): str(v) for k, v in (headers or {}).items()}

    json_data = args.get("json")
    body_data = args.get("body")
    if json_data is not None and body_data is not None:
        return "错误：json 与 body 不能同时提供"

    timeout = min(int(args.get("timeout_seconds", 20) or 20), 120)
    follow_redirects = bool(args.get("follow_redirects", True))

    import httpx

    client: httpx.Client = session.http_client
    effective_hosts = session.effective_hosts

    # 循环重定向防护：每一跳必须重新过 assert_host_allowed
    current_url = raw_url
    for hop in range(MAX_REDIRECT_HOPS):
        host, _ = extract_host_and_port(current_url)
        try:
            assert_host_allowed(host, effective_hosts)
        except ValueError as e:
            return f"错误：白名单安全拦截：{e}"

        t0 = time.monotonic()
        try:
            # 仅第一跳带 body，重定向跳转通常为 GET（303 等标准语义）
            req_kwargs: dict[str, Any] = {
                "headers": clean_headers,
                "timeout": timeout,
            }
            if hop == 0:
                if json_data is not None:
                    req_kwargs["json"] = json_data
                elif body_data is not None:
                    req_kwargs["content"] = str(body_data).encode("utf-8")

            resp = client.request(method if hop == 0 else "GET", current_url, **req_kwargs)
            duration_ms = int((time.monotonic() - t0) * 1000)
        except httpx.TimeoutException:
            return f"错误：请求超时（>{timeout}s，目标：{current_url}）"
        except httpx.RequestError as e:
            return f"错误：请求失败：{e}"

        # 检查是否需要重定向
        if follow_redirects and resp.status_code in REDIRECT_STATUSES:
            loc = (resp.headers.get("location") or "").strip()
            if not loc:
                break
            current_url = urljoin(current_url, loc)
            next_scheme = urlparse(current_url).scheme
            if next_scheme not in ("http", "https"):
                return f"错误：重定向到不支持的协议 '{next_scheme}'"
            continue
        break
    else:
        return f"错误：重定向次数超过上限（>{MAX_REDIRECT_HOPS} 跳）"

    # 格式化响应输出
    status_line = f"[HTTP {resp.status_code} {resp.reason_phrase} · {duration_ms}ms]"

    # 提取关键响应头
    shown_headers = []
    for h in ("content-type", "location", "set-cookie"):
        val = resp.headers.get(h)
        if val:
            if h == "set-cookie":
                # 只暴露 cookie 名，防止大模型将敏感 session token 直接回显
                cookie_names = [c.split("=")[0].strip() for c in val.split(";") if "=" in c]
                shown_headers.append(f"Set-Cookie: {', '.join(cookie_names[:5])}")
            else:
                shown_headers.append(f"{h.title()}: {val[:120]}")

    for k, v in resp.headers.items():
        if k.lower().startswith("x-") and len(shown_headers) < 6:
            shown_headers.append(f"{k}: {v[:120]}")

    head_section = "\n".join(shown_headers)

    # 响应 Body
    content_type = (resp.headers.get("content-type") or "").lower()
    body_text = ""
    is_binary = not any(
        t in content_type for t in ("text/", "application/json", "application/xml", "application/javascript")
    )

    if is_binary and resp.content:
        body_text = f"（二进制响应，共 {len(resp.content)} 字节）"
    else:
        try:
            body_text = resp.text
            # 若是 JSON 则美化排版
            if "application/json" in content_type or (body_text.strip().startswith(("{", "["))):
                try:
                    parsed_json = resp.json()
                    body_text = json.dumps(parsed_json, ensure_ascii=False, indent=2)
                except Exception:
                    pass
        except Exception as e:
            body_text = f"（正文解码失败：{e}）"

    if len(body_text) > MAX_HTTP_RESPONSE_CHARS:
        orig_len = len(body_text)
        body_text = (
            body_text[:MAX_HTTP_RESPONSE_CHARS]
            + f"\n\n…（正文过长已截断，前 {MAX_HTTP_RESPONSE_CHARS} / 共 {orig_len} 字符）"
        )

    out = f"{status_line}\n"
    if head_section:
        out += f"{head_section}\n\n"
    else:
        out += "\n"
    out += body_text if body_text else "（空正文）"
    return out


# ---- 3. browser 系列工具 ----

def tool_browser_navigate(ctx: ToolContext, args: dict) -> str:
    session = _ensure_session(ctx)
    try:
        return session.browser_navigate(args)
    except Exception as e:
        return f"错误：浏览器导航失败：{e}"


def tool_browser_snapshot(ctx: ToolContext, args: dict) -> str:
    session = _ensure_session(ctx)
    try:
        return session.browser_snapshot(args)
    except Exception as e:
        return f"错误：获取页面快照失败：{e}"


def tool_browser_click(ctx: ToolContext, args: dict) -> str:
    session = _ensure_session(ctx)
    try:
        return session.browser_click(args)
    except Exception as e:
        return f"错误：点击操作失败：{e}"


def tool_browser_type(ctx: ToolContext, args: dict) -> str:
    session = _ensure_session(ctx)
    try:
        return session.browser_type(args)
    except Exception as e:
        return f"错误：输入操作失败：{e}"


def tool_browser_wait(ctx: ToolContext, args: dict) -> str:
    session = _ensure_session(ctx)
    try:
        return session.browser_wait(args)
    except Exception as e:
        return f"错误：等待操作失败：{e}"


def tool_browser_screenshot(ctx: ToolContext, args: dict) -> str:
    session = _ensure_session(ctx)
    try:
        out = session.browser_screenshot(args)
    except Exception as e:
        return f"错误：截图失败：{e}"
    if not str(out).startswith("错误"):
        # 完成证据：成功截图数量（不保存图片内容，图片本身在临时/工件目录）
        ctx.evidence["screenshots"] = int(ctx.evidence.get("screenshots") or 0) + 1
    return out


def tool_browser_console(ctx: ToolContext, args: dict) -> str:
    session = _ensure_session(ctx)
    try:
        return session.browser_console(args)
    except Exception as e:
        return f"错误：获取控制台日志失败：{e}"


def tool_browser_network(ctx: ToolContext, args: dict) -> str:
    session = _ensure_session(ctx)
    try:
        return session.browser_network(args)
    except Exception as e:
        return f"错误：获取网络请求记录失败：{e}"


def tool_browser_eval(ctx: ToolContext, args: dict) -> str:
    session = _ensure_session(ctx)
    try:
        return session.browser_eval(args)
    except Exception as e:
        return f"错误：JavaScript 执行失败：{e}"


def tool_browser_close(ctx: ToolContext, args: dict) -> str:
    session = _ensure_session(ctx)
    try:
        return session.browser_close(args)
    except Exception as e:
        return f"错误：关闭浏览器失败：{e}"
        return session.browser_close(args)
    return "浏览器已关闭"


# ---- 4. 工具定义注册表 ----

DEBUG_TOOLS: dict[str, tuple[str, dict, object]] = {
    "dev_server_start": (
        "Start a local dev/test service in the background (e.g. npm run dev, python app.py), with automatic port allocation."
        " Use {PORT} in the command or arguments; the system replaces it with the allocated port and sets PORT in the environment."
        " Optionally configure ready_url (e.g. http://127.0.0.1:{PORT}/health) to wait for readiness.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Service identifier, e.g. web, api"},
                "command": {"type": "array", "items": {"type": "string"},
                            "description": "Command argv list, supports {PORT}, e.g. [\"npm\", \"run\", \"dev\", \"--\", \"--port\", \"{PORT}\"]"},
                "cwd": {"type": "string", "description": "Working directory (relative to project root, default .)"},
                "ready_url": {"type": "string", "description": "Optional health-check URL, supports {PORT}, e.g. http://127.0.0.1:{PORT}/"},
                "ready_timeout_seconds": {"type": "integer", "description": "Readiness timeout seconds (default 60)"},
                "env": {"type": "object", "description": "Optional extra environment variables"},
            },
            "required": ["name", "command"],
        },
        tool_dev_server_start,
    ),
    "dev_server_logs": (
        "Read latest stdout/stderr logs of a background dev service to inspect status or stack traces.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Service name"},
                "tail": {"type": "integer", "description": "Number of latest log lines, default 80"},
                "since_last": {"type": "boolean", "description": "Only return lines added since the last read, default false"},
            },
            "required": ["name"],
        },
        tool_dev_server_logs,
    ),
    "dev_server_stop": (
        "Stop a background dev service. Prefer stopping started services before finishing; if not stopped, the system cleans them up at task end.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Service name to stop; empty stops all background services"},
            },
            "required": [],
        },
        tool_dev_server_stop,
    ),
    "http_request": (
        "Send an HTTP request to a local/intranet dev service to debug REST/GraphQL APIs or check service health."
        " Restricted by host allowlist (default only localhost / 127.0.0.1 etc.); supports method, headers, JSON/text body, and cookie sessions.",
        {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Target URL, e.g. http://127.0.0.1:8080/api/v1/users"},
                "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
                           "description": "HTTP method, default GET"},
                "headers": {"type": "object", "description": "Request headers dictionary"},
                "json": {"type": "object", "description": "JSON body (sets Content-Type: application/json automatically)"},
                "body": {"type": "string", "description": "Raw text request body"},
                "timeout_seconds": {"type": "integer", "description": "Request timeout seconds, default 20"},
                "follow_redirects": {"type": "boolean", "description": "Follow redirects (each hop checked by allowlist), default true"},
            },
            "required": ["url"],
        },
        tool_http_request,
    ),
    "browser_navigate": (
        "Navigate the local browser to a URL (only allowlisted local/intranet debug services);"
        " starts an isolated temporary browser automatically if none is running.",
        {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Target page URL, e.g. http://127.0.0.1:3000/login"},
                "wait_until": {"type": "string", "enum": ["load", "networkidle"], "description": "Wait condition for page load, default load"},
                "browser": {"type": "string", "enum": ["chrome", "edge"], "description": "Optional browser engine for this call (default follows global setting)"},
            },
            "required": ["url"],
        },
        tool_browser_navigate,
    ),
    "browser_snapshot": (
        "Get a structured text snapshot tree of the current page, listing visible elements and their refs"
        " (e.g. [e12] button \"Sign in\"). Use element refs for click/type actions. Prefer calling before and after interactions.",
        {
            "type": "object",
            "properties": {
                "ref": {"type": "string", "description": "Optional container ref to view only that element and its subtree"},
                "max_chars": {"type": "integer", "description": "Text limit in chars, default 6000"},
            },
            "required": [],
        },
        tool_browser_snapshot,
    ),
    "browser_click": (
        "Click an element on the page. Prefer the ref from browser_snapshot (e.g. \"e12\"); CSS selector also accepted.",
        {
            "type": "object",
            "properties": {
                "ref": {"type": "string", "description": "Element ref (e.g. \"e12\")"},
                "selector": {"type": "string", "description": "CSS selector (use either ref or selector)"},
                "double": {"type": "boolean", "description": "Whether to double-click, default false"},
            },
            "required": [],
        },
        tool_browser_click,
    ),
    "browser_type": (
        "Type text into an input or editable element on the page. Supports clearing existing content or submitting with Enter.",
        {
            "type": "object",
            "properties": {
                "ref": {"type": "string", "description": "Target element ref (e.g. \"e13\")"},
                "text": {"type": "string", "description": "Text to type"},
                "clear": {"type": "boolean", "description": "Clear the field before typing, default true"},
                "submit": {"type": "boolean", "description": "Press Enter after typing, default false"},
            },
            "required": ["text"],
        },
        tool_browser_type,
    ),
    "browser_wait": (
        "Wait for an expected page change, such as text appearing, selector becoming ready, or URL changing.",
        {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Page text to wait for"},
                "selector": {"type": "string", "description": "CSS selector to wait for"},
                "url_contains": {"type": "string", "description": "URL fragment to wait for"},
                "timeout_seconds": {"type": "integer", "description": "Max wait timeout seconds, default 15"},
            },
            "required": [],
        },
        tool_browser_wait,
    ),
    "browser_screenshot": (
        "Capture the current page as a PNG in the artifacts directory (for human review; the model cannot parse images)."
        " Returns the saved path and dimensions.",
        {
            "type": "object",
            "properties": {
                "ref": {"type": "string", "description": "Optional element ref to capture only that element"},
                "full_page": {"type": "boolean", "description": "Capture the full scrollable page, default false"},
            },
            "required": [],
        },
        tool_browser_screenshot,
    ),
    "browser_console": (
        "Get console logs, warnings, and uncaught JavaScript errors captured by the browser.",
        {
            "type": "object",
            "properties": {
                "level": {"type": "string", "enum": ["all", "error", "warn", "info"], "description": "Filter log level, default all"},
                "clear": {"type": "boolean", "description": "Clear captured buffer after reading, default false"},
            },
            "required": [],
        },
        tool_browser_console,
    ),
    "browser_network": (
        "Get the browser's captured HTTP request history to diagnose failed API calls (4xx/5xx) or resource loading issues."
        " Pass reqid to inspect the first 4KB of that request's response body.",
        {
            "type": "object",
            "properties": {
                "failed_only": {"type": "boolean", "description": "Only list failed requests (4xx, 5xx, or network errors), default false"},
                "url_contains": {"type": "string", "description": "Filter requests by URL fragment"},
                "reqid": {"type": "string", "description": "Inspect response body of a specific network request"},
            },
            "required": [],
        },
        tool_browser_network,
    ),
    "browser_eval": (
        "Evaluate a JavaScript expression in the current page's global context and return a serialized result (e.g. read globals, localStorage).",
        {
            "type": "object",
            "properties": {
                "expression": {"type": "string", "description": "JavaScript expression to run, e.g. \"localStorage.getItem('token')\""},
            },
            "required": ["expression"],
        },
        tool_browser_eval,
    ),
    "browser_close": (
        "Explicitly close the current browser instance and destroy the temporary session. The system also closes it at task end; no need to call unless desired.",
        {
            "type": "object",
            "properties": {},
            "required": [],
        },
        tool_browser_close,
    ),
}
