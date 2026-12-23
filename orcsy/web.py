"""Web 可视化看板：看板页面 + JSON API，基于标准库 http.server。

API（均为 GET/POST JSON）：
  GET  /api/state        全量状态：调度器、各项目、任务列表、日志尾部；
                         ?summary=true 移动端轻量摘要（省略日志尾部与归档，省流量）
  POST /api/scan         手动触发一轮扫描（立即返回，后台执行）
  GET  /api/task         单个任务完整内容 ?project=&id=（编辑弹窗用，不截断；
                         含 version_token 版本快照供乐观锁比对）
  POST /api/task         创建/更新任务  {project, id, title, priority, status, description,
                         base_version?（乐观锁比对基准，版本不符返回 409 Conflict），
                         force_overwrite?（true=冲突时强制覆盖）}
  POST /api/task/delete  删除任务       {project, id}
  POST /api/task/status  修改任务状态   {project, id, status}（blocked→open 重新入队等）
  POST /api/task/reorder 看板拖拽排序落盘 {project, ids:[拖拽后的完整任务 id 顺序]}
                         （重写 frontmatter 的 order: N；仅影响显示，Agent 仍按优先级领取）
  POST /api/task/stop    强制停止执行中的任务 {project, id}（工具边界收尾为 cancelled，可重新入队）
  POST /api/models       拉取大模型列表 {provider?, base_url?, api_key?}（缺省用已存配置）
  POST /api/llm/test     测试大模型连通性 {provider?, base_url?, api_key?, model?}
                         （一条极短对话；缺省回退已存配置；失败返回 ok:false+原因）
  POST /api/commit-message  人工把关提交页「AI 生成」：{name} 按项目生效模型读
                         工作区 diff 生成一条规范 commit message（单轮无工具）

移动端远程访问（docs/design-mobile-remote-access.md）：
  GET  /api/system/endpoints  手机连接向导（免登录白名单）：本机局域网 IP/回环/
                              配置公网地址的可达 URL 清单 + 鉴权开关
  GET  /api/system/qr         连接二维码 ?url=…（需登录）：SVG 响应，<img> 直嵌
  GET  /manifest.webmanifest  PWA manifest（添加到手机主屏幕）
  GET  /appicon.png           PWA 应用图标（?size=192/512 缩放）

项目管理（可视化配置）：
  POST /api/browse       浏览本地目录    {path}，返回子目录列表（供新建项目选路径）
  POST /api/probe        静态探测技术栈  {path}，返回 stack/run/test（新建项目预填）
  POST /api/mkdir        新建文件夹      {path}（目录选择器内创建，父目录须存在）
  POST /api/project      新建/修改项目   {name, path, tasks_dir, guide_file,
                                          max_tasks_per_cycle, max_agent_turns,
                                          allowed_branch, allowed_commands, enabled,
                                          tools 可选：项目级工具开关覆盖 {工具名:bool}，
                                          null=跟随全局,
                                          permission_mode 可选：项目级访问权限覆盖
                                          （ask_on_change/autonomous/full_access），
                                          null=跟随全局,
                                          stack/run/test 可选：写入 AGENT.md 的 Project 节}
  POST /api/project/delete        删除项目（仅从配置移除，不动磁盘）
  POST /api/project/open-folder   用系统文件管理器打开项目根目录 {name}
  GET/POST /api/guide    读取/保存项目 AGENT.md {project, content?}
  POST /api/config       保存模型/调度/看板配置 {llm:{...}, scheduler:{...}, web:{...},
                         tools:{工具名:bool}, permissions:{mode, timeout_minutes}}
                         （分块保存；tools 为全局 Agent 工具开关，permissions 为
                         访问权限模式；非法值报 400）
                         保存后写回 config.yaml 并热重载调度器

人工审批（访问权限模式为 ask_on_change / autonomous 时，敏感工具调用挂起等待）：
  POST /api/approval     响应一条挂起的审批 {id, approved, always?}
                         （always=true 且批准时，该工具在本任务内不再询问；
                         挂起列表经 GET /api/state 的 approvals 字段曝光；
                         超时 permissions.timeout_minutes 自动拒绝）

合入前风险审批（risk_approval.enabled 时，高风险合入挂起等待）：
  POST /api/risk-approval 响应一条挂起请求 {id, approved, comment?}
                          （仅看板登录会话可批，API Key 返回 400；
                          列表经 GET /api/state 的 risk_approvals 字段曝光；
                          超时 risk_approval.timeout_minutes 阻断合入）

镜像源管理（内置+用户添加源，HTTP 测速选最快；详见 orcsy/mirrors.py）：
  POST /api/mirror/test   测速 {category?}（缺省测全部类别），结果存边车并返回
  POST /api/mirror/apply  把代理类最快源写进 env.vars（GOPROXY/PIP_INDEX_URL/
                          npm_config_registry），需先有测速成功的结果

登录鉴权（web.auth_password 非空时，除白名单外所有页面/API 需先登录）：
  GET  /api/auth         查询鉴权状态 {enabled, authed}（凭会话 Cookie 判定）
  POST /api/login        登录 {password, remember_me?}；成功下发 HttpOnly 会话
                         Cookie（7 天，remember_me=true 时 30 天）并在响应体
                         下发 token——前端持久化后以 Authorization: Bearer 双轨
                         鉴权（移动端反代/切网丢 Cookie 时的第二凭证）
  POST /api/logout       退出登录；服务端注销当前会话并清除 Cookie

程序自更新（零 UAC 静默换名安装，详见 orcsy/updater.py）：
  POST /api/update/check   检查 Gitee / GitHub Release 是否有新版本
  POST /api/update/apply   在线更新：下载 zip 更新包后走本地安装引擎
  POST /api/update/install 手动导入本地 zip 更新包 {path}，后台线程静默安装
                           （校验后立即返回；成功自动重启，出错写安装日志并自动打开）

程序手动重启（看护脚本等本进程退出后拉起当前 exe，仅 Windows 安装版）：
  POST /api/app-restart    重启程序：看板右上角「重启」按钮 / 托盘菜单「重启程序」

技能库（存于配置目录 skills/，绝不写入项目目录）：
  GET  /api/skill          读取单个技能 ?name=（编辑弹窗用：字段+正文）
  POST /api/skill          新建/更新技能 {original_name?, name, description, scope, enabled, body}
  POST /api/skill/delete   （已废弃，由 /api/skill/remove 取代）
  POST /api/skill/remove   删除技能 {names: [..]}（清掉技能库中的副本；导入技能可重新扫描找回，支持批量）
  POST /api/skill/enabled  启用/停用技能 {name, enabled}（定向改 frontmatter）
  POST /api/skill/import   导入本地技能目录 {path}（目录须含 SKILL.md，整目录复制）
  GET  /api/skill/scan     扫描常见 AI 工具的用户级技能目录（ZCode/Claude Code/Codex/OpenCode 等），
                           按工具分组返回可导入清单，exists 标记是否已导入
  POST /api/skill/import-batch  批量导入 {paths: [本地技能目录]}；同名已存在则跳过并记录
  POST /api/skill/open-folder  用系统文件管理器打开技能目录 {name}
"""

from __future__ import annotations

import base64
import hmac
import ipaddress
import json
import os
import re
import secrets
import hashlib
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from functools import wraps
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlsplit, urlunsplit

from . import __version__, git_service, masking, notify, settings_service, updater
from . import skills as skills_lib
from . import task_approval as task_approval_mod
from .task_comments import (
    MAX_BODY_CHARS,
    append_comment,
    comment_summary,
    get_mention_runner,
    mention_candidates,
    parse_mentions,
    read_comments,
)
from .project_chat import (
    chat_summary,
    post_message,
    read_chat,
)
from .agent import ProjectAgent
from . import alerts
from .approvals import MUTATING_TOOLS, RISKY_TOOLS, get_manager
from .quorum_approval import get_manager as get_quorum_manager
from .risk_approval import get_manager as get_risk_approval_manager
from .auth import verify_password
from .concurrency import snapshot_pools
from .secret_store import get_secret_store, make_ref, prepare_llm_mapping
from .exchange_rate import current as exchange_rate_current
from .exchange_rate import effective_usd_to_cny
from .task_sources import SourceError, normalize_task_sources, provider_types
from .runner import runner_health
from .config import (
    BUILT_IN_ROLES,
    ROLE_PROMPT_TEMPLATES,
    AgentProfileConfig,
    AppConfig,
    ProjectConfig,
    ProjectTeamConfig,
    ci_to_yaml,
    iter_project_review_conflicts,
    quality_to_yaml,
    normalize_llm_override,
    normalize_review_llm,
    resolve_commands,
    resolve_code_graph,
    resolve_commit_and_merge,
    resolve_git_author,
    resolve_llm,
    resolve_permission_mode,
    resolve_replan,
    resolve_project_team_members,
    resolve_review_llm,
    resolve_review_rounds,
    resolve_tools,
    resolve_worktree_isolation,
    review_enabled_for,
    save_config,
    validate_allowed_hosts,
    validate_code_graph_override,
    validate_permission_mode,
    validate_project_ci,
    validate_project_quality,
    validate_project_team,
    validate_replan_override,
)
from .git_ops import Git, GitError
from .issues import IssueError, normalize_repo, sync_issues
from .knowledge import normalize_knowledge_refs
from .llm import LLMError, list_models, test_connection
from .logging_setup import get_logger
from .mirrors import CATEGORIES, CATEGORY_KEYS, mirror_runtime_for
from .scheduler import Scheduler
from .skills import Skill
from .task_model import (
    Task,
    append_progress,
    collect_task_statuses,
    evaluate_task_dependencies,
    parse_task_file,
    remove_task_section,
    scan_tasks,
    upsert_task_section,
)
from .task_service import (
    TaskConflictError,
)
from .task_service import (
    adopt_comments as _svc_adopt_comments,
)
from .task_service import (
    auto_task_id as _svc_auto_task_id,
)
from .task_service import (
    clear_tasks as _svc_clear_tasks,
)
from .task_service import (
    create_or_update_task as _svc_create_or_update_task,
)
from .task_service import (
    delete_task as _svc_delete_task,
)
from .task_service import (
    delete_tasks_batch as _svc_delete_tasks_batch,
)
from .task_service import (
    get_task as _svc_get_task,
)
from .task_service import (
    next_task_order as _svc_next_task_order,
)
from .task_service import (
    reorder_tasks as _svc_reorder_tasks,
)
from .task_service import (
    requeue_qa_blocked_tasks as _svc_requeue_qa_blocked_tasks,
)
from .task_service import (
    set_task_status as _svc_set_task_status,
)
from .task_service import (
    task_path as _svc_task_path,
)
from .tools import (
    COMMAND_CATEGORIES,
    DEFAULT_ALLOWED_COMMANDS,
    DEFAULT_OFF_TOOLS,
    TOOL_CATEGORIES,
    TOOL_GROUPS,
    TOOLS,
    validate_tools_map,
)
from .usage import get_usage_store, init_usage_store
from .audit import get_audit_log, init_audit_log
from .budget import (configure as configure_budget, get_budget_store,
                     init_budget_store)
from .claims import claims_state_dir
from .egress import init_egress, snapshot as egress_snapshot
from .resilience import (configure as configure_resilience,
                         get_resilience_store, init_resilience_store)
from .runlog import apply_runlog_config, get_run_store, init_run_store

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


class AppState:
    """Web 层共享的应用状态与操作。"""

    # /api/login 限速参数（L1）：同 IP 滑窗内失败达上限即锁定，锁定期间直接
    # 拒绝不做密码比对。类属性便于测试缩短窗口；限速按 get_client_ip 解析的
    # 真实客户端 IP 计数（直连 = 对端 IP；受信任反代后 = 转发头里的真实 IP，
    # 防止反代部署误把 127.0.0.1 锁死造成全站拒绝服务）
    LOGIN_WINDOW = 600.0      # 失败计数滑窗：10 分钟
    LOGIN_MAX_FAILS = 5       # 窗口内允许的失败次数
    LOGIN_LOCKOUT = 900.0     # 触发后的锁定时长：15 分钟
    LOGIN_FAIL_DELAY = 0.8    # 每次失败/锁定响应的延迟：抬高暴力破解成本

    def __init__(self, config: AppConfig, scheduler: Scheduler,
                 log_path: str | None = None) -> None:
        self.config = config
        self.scheduler = scheduler
        # 解析后的日志绝对路径（cmd_web 传入）；不传则退回原始配置值
        # ——config.logging.file 常是相对路径，直接按进程 CWD 读会读错位置
        self.log_path = log_path
        # 技能库根目录（配置文件同级 skills/），运行期不变
        self.skills_dir = skills_lib.skills_base(config)
        # 用量台账锚定到配置目录（Scheduler 若已初始化则同路径幂等）
        init_usage_store(config)
        # 运行台账（V1-R1）：看板读取与调度写入共用同一单例；
        # 已初始化时复用（迁移进行中不能被第二次 force 重建）
        init_run_store(config)
        init_audit_log(config)
        # 统一出口白名单（V1-R6）：与 Scheduler 共用同一策略（幂等重建）
        init_egress(config)
        # 预算硬闸：模块配置 + 当日用量存储（与租约同 state/ 目录）
        configure_budget(config.budget)
        init_budget_store(config)
        # 熔断停机（V1-R4）：配置 + 项目健康状态
        configure_resilience(config.resilience)
        init_resilience_store(config)
        # 镜像源运行时（测速边车与 config.yaml 同目录；与 Scheduler 各持一份，
        # 数据经边车文件天然共享）
        self.mirror_runtime = mirror_runtime_for(config)
        # 任务结束提醒开关（模块级旁路，同镜像源运行时随配置注入）
        notify.configure(config.notify)
        # 外部告警（邮件 / Webhook）：配置注入；看板保存后随 _apply_config 热生效
        alerts.configure(config)
        # 数据脱敏规则（模块级旁路，同 notify 随配置注入；看板保存后即时生效）
        masking.configure(config.masking)
        # 模型规格缓存（model id → context_window/max_output_tokens）：看板拉取
        # 模型列表时更新；保存配置时用模型上报值钳制/校验输出与上下文上限——
        # 模型服务端的限制才是真上限。内存态，重启后由下次拉取重建
        self._model_meta: dict[str, dict] = {}
        # 厂商回报的档位能力缓存：key = capability_key(provider, base_url, model)。
        # 落盘 state/model_capabilities.json，重启后配置中的模型仍能显示档位。
        self._model_caps_path = claims_state_dir(config) / "model_capabilities.json"
        self._model_caps: dict[str, dict] = self._load_model_caps()
        # 盲测评测任务（ECO-01/02）：内存作业表；重启后需重新生成
        self._eval_jobs: dict[str, dict] = {}
        self._eval_lock = threading.Lock()
        self.agents = self._build_agents(config)
        # 程序自更新状态机：idle / checking / latest / available / downloading / restarting / error
        self.update_state: dict = {"phase": "idle"}
        # 附件下载鉴权头（GitHub 私有仓库 Bearer；Gitee 为空 dict）：仅在
        # check_update 成功后内存留存，不进 update_state、不随 /api/state 外发
        self._download_auth: dict[str, str] = {}
        # 实际监听地址（make_server 绑定成功后写回）：web.host 可在看板保存后热更
        # （内存值），但监听 socket 只在进程启动时确定——连接向导必须按实际绑定
        # 报告可达性，否则保存后未重启时会把「还没监听的局域网地址」标成可扫码
        self.bound_host: str = config.web.host
        # 登录会话：token -> 过期时间戳。内存态 + 落盘持久化（sessions.json，
        # 与 config 同目录、Docker 下在数据卷内）——进程重启/部署重建容器后
        # 「30 天免登录」依旧有效，不再被部署动作清空
        self._auth_tokens: dict[str, float] = {}
        self._auth_store = Path(skills_lib.skills_base(config)).parent / "sessions.json"
        self._load_sessions()
        self._auth_lock = threading.Lock()
        # 登录限速（L1）：ip -> 滑窗内失败时间戳 / 锁定到期时间戳。
        # 内存态，重启清零可接受
        self._login_failures: dict[str, list[float]] = {}
        self._login_locked_until: dict[str, float] = {}
        # 安装日志：<配置目录>/logs/install.log，升级全程留痕（仅出错时自动打开）
        self.install_log = updater.install_log_path(config)
        # 升级结果标记绑到本实例配置目录，避免 %TEMP% 共享标记被测试/其它实例
        # 消费成假失败弹窗；看护脚本会拿到同一个绝对路径。
        result_root = (config.source_path.parent if config.source_path
                       else Path(self.install_log).parent.parent)
        updater.configure_update_result_path(
            result_root / "state" / "orcsy-update-result.json")
        # 上次升级结果（看护脚本写、启动时消费）；一次曝光后清空
        self.update_result: dict | None = None
        self._consume_update_result()
        # ORCSY_SKIP_UPDATE_CHECK=1：跳过启动自动更新检查（测试进程/无外网
        # 环境）。该线程是 daemon，进程退出时若仍在网络请求中，会与 OpenSSL
        # finalize 竞争导致偶发 SIGSEGV（多个测试退出码 -11 的根因）。
        if (config.update.auto_check and config.update.repo
                and not os.environ.get("ORCSY_SKIP_UPDATE_CHECK")):
            threading.Thread(target=self._auto_update_check, daemon=True,
                             name="update-check").start()

    def _auto_update_check(self) -> None:
        """启动后静默检查一次更新：任何失败都只记日志，不打扰使用。"""
        try:
            self.update_check({})
        except Exception:  # noqa: BLE001 — 自检失败不影响启动
            log.info("启动自动检查更新失败（可忽略，可在设置页手动重试）")

    # ---- 登录鉴权 ----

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

    def harness_presets(self) -> dict:
        """本机外部 CLI 预设：只读探测可执行文件/版本，不读取或返回凭据。"""
        try:
            from .harness_presets import detect_harness_presets
            presets = detect_harness_presets()
        except Exception as e:  # noqa: BLE001 — 探测失败不能拖垮看板
            log.warning("外部 CLI 预设探测失败", exc_info=True)
            return {"ok": False, "presets": [], "message": f"探测失败：{e}"}
        return {"ok": True, "presets": presets}

    def lsp_matrix(self) -> dict:
        """LSP 运行时版本矩阵（只读探测）：逐语言 server/运行时就绪与版本。

        不启动任何 server；版本探测走 ``<bin> --version``。按需端点——
        不塞进 /api/state（5s 轮询会反复探测 PATH/子进程）。

        注意：探测在 **App 进程所在环境**执行。配置了 Runner 时 language
        server 实际在 Runner 容器内启动，此结果可能与 Runner 实际环境不一致
        （响应里带 runner_configured 供前端/用户判读）。
        """
        try:
            from .lsp import format_runtime_matrix, lsp_runtime_matrix
            rows = lsp_runtime_matrix()
        except Exception as e:  # noqa: BLE001 — 探测失败不能拖垮看板
            log.warning("LSP 运行时矩阵探测失败", exc_info=True)
            return {"ok": False, "rows": [], "text": "",
                    "runner_configured": False, "context": "app",
                    "message": f"探测失败：{e}"}
        runner_configured = False
        try:
            from .runner import get_runner
            runner_configured = get_runner() is not None
        except Exception:  # noqa: BLE001 — 探测旁路
            pass
        text = format_runtime_matrix(rows)
        if runner_configured:
            text = ("⚠ 已配置 Runner：language server 实际在 Runner 容器内启动，"
                    "以下为 App 进程环境的探测结果，可能与 Runner 实际环境不一致。\n"
                    + text)
        return {"ok": True, "rows": rows, "text": text,
                "runner_configured": runner_configured,
                "context": "runner" if runner_configured else "app"}

    def system_endpoints(self) -> dict:
        """手机连接向导：枚举本机可达的看板访问地址（局域网直连/公网域名/回环）。

        免登录白名单端点（/api/system/endpoints）：只回地址与鉴权开关，
        绝不回任何密钥/会话凭据。

        仅监听回环（web.host: 127.0.0.1）时：局域网候选地址仍列出但标记
        active=false（手机现在够不到），并回 all_loopback=true 与 hint——
        前端据此显示「如何开放手机访问」的操作指引，而不是渲染一个
        扫出来打不开的 127.0.0.1 二维码。
        """
        host = self.config.web.host
        port = self.config.web.port
        # 可达性按实际监听地址（bound_host）判断：看板保存可热更内存配置，
        # 但监听 socket 只在启动时绑定——保存后未重启时 host 已是 0.0.0.0
        # 而 bound_host 仍是回环，此时局域网地址不可达，必须标「未开放」
        bound = getattr(self, "bound_host", host)
        loopback_only = bound.startswith("127.") or bound in ("::1", "localhost")
        endpoints: list[dict] = []
        if self.config.web.public_url:
            endpoints.append({"name": "配置的公网地址", "url": self.config.web.public_url,
                              "active": True})
        # 绑定全零地址时每个局域网 IP 都可达；绑定具体 IP 时只列该绑定本身；
        # 仅回环时列出局域网候选但未开放（active=false，前端置灰并给指引）
        for ip in lan_ipv4_addresses():
            active = bound in ("0.0.0.0", "::")
            endpoints.append({"name": "局域网直连 (Wi-Fi)"
                                      + ("" if active else "（未开放）"),
                              "url": f"http://{ip}:{port}", "active": active})
        if bound not in ("0.0.0.0", "::") and not loopback_only:
            endpoints.append({"name": "看板绑定地址", "url": f"http://{bound}:{port}",
                              "active": True})
        endpoints.append({"name": "本机回环", "url": f"http://127.0.0.1:{port}",
                          "active": True})
        hint = ""
        if loopback_only:
            if host in ("0.0.0.0", "::"):
                # 内存配置已开放但监听未切换：保存后还没重启（或重启失败）
                hint = ("配置已保存（web.host: 0.0.0.0），但尚未重启生效——当前仍只监听"
                        "本机回环，手机无法访问。请重启 Orcsy 后再扫码；重启完成后本向导"
                        "会直接展示可扫码的局域网地址。")
            else:
                hint = ("看板当前仅监听本机回环地址（web.host: "
                        f"{host}），手机无法访问。勾选「一键开放手机访问」自动配置，"
                        "或把 config.yaml 的 web.host 改为 0.0.0.0 并设置"
                        " web.auth_password 登录密码后重启程序。")
        return {"ok": True, "port": port, "auth_required": self.auth_enabled,
                # 已配置登录密码：向导的「一键开放」据此决定是沿用还是生成新密码
                "password_configured": bool(self.config.web.auth_password),
                "all_loopback": loopback_only, "hint": hint,
                "endpoints": endpoints}

    # ---- 人工审批 ----

    def approval_respond(self, data: dict) -> dict:
        """看板响应一条挂起的审批请求（批准/拒绝，可带「本任务内始终允许」）。"""
        rid = str(data.get("id") or "").strip()
        if not rid:
            raise ValueError("缺少审批请求 id")
        ok = get_manager().respond(rid, bool(data.get("approved")),
                                   always=bool(data.get("always")))
        if not ok:
            raise ValueError("审批请求不存在或已处理（可能已被响应或超时自动拒绝）")
        return {"ok": True}

    def risk_approval_respond(self, data: dict, *, actor: str = "",
                              ip: str = "") -> dict:
        """看板响应一条合入前风险审批；API Key 不允许代批。"""
        rid = str(data.get("id") or "").strip()
        if not rid:
            raise ValueError("缺少风险审批请求 id")
        if str(actor or "").startswith("api_key:"):
            raise ValueError("风险审批仅允许看板登录会话，API Key 不可代批")
        approved = data.get("approved")
        if not isinstance(approved, bool):
            raise ValueError("approved 必须是布尔值")
        comment = str(data.get("comment") or "")[:500]
        ok = get_risk_approval_manager().respond(
            rid, approved, comment=comment, actor=actor, ip=ip)
        if not ok:
            raise ValueError(
                "风险审批请求不存在或已处理（可能已被响应、超时或任务已停止）")
        return {"ok": True}

    def risk_approval_callback(self, provider_name: str,
                               headers: dict[str, str], raw_body: bytes) -> str:
        """外部 Provider 回调入口：按 Provider 配置验签并应用 quorum 决定。"""
        name = str(provider_name or "").strip()
        if not name:
            raise ValueError("缺少 Provider 名称")
        provider_cfg = self.config.approval_providers.get(name)
        if provider_cfg is None:
            raise ValueError(f"未知审批 Provider：{name}")
        from .quorum_approval import get_manager as get_quorum_manager
        manager = get_quorum_manager(claims_state_dir(self.config))
        return manager.apply_callback(name, provider_cfg, headers, raw_body)

    # ---- 强制停止 ----

    def stop_task(self, data: dict) -> dict:
        """强制停止执行中的任务：置位停止信号，循环在工具边界收尾为 cancelled。"""
        from .task_control import get_task_controls

        project = str(data.get("project") or "")
        task_id = str(data.get("id") or "").strip()
        if project not in self.agents:
            raise ValueError(f"未知项目：{project}")
        if not task_id:
            raise ValueError("缺少任务 id")
        if not get_task_controls().stop(project, task_id):
            raise ValueError("该任务当前不在执行中（可能已结束）")
        log.info("Web 强制停止任务 %s/%s", project, task_id)
        return {"ok": True,
                "message": "已发送停止信号，任务将在当前工具调用边界中止并标记为已取消"}

    def task_transaction(self, params: dict) -> dict:
        """任务最近一次事务摘要（人工回滚按钮态与预览）。"""
        from .task_transaction import transaction_info

        project = str(params.get("project") or "").strip()
        task_id = str(params.get("id") or "").strip()
        if not project or not task_id:
            raise ValueError("project 与 id 不能为空")
        return transaction_info(self.agents, project, task_id,
                                str(params.get("run_id") or ""))

    def cleanup_windows_sandbox(self, data: dict, *, actor: str = "") -> dict:
        """清理 Windows 沙箱痕迹（仅看板登录会话；API Key 不可代操作）。

        回收沙箱在项目/工具链目录上的 ACL、删除临时目录、AppContainer
        profile 与低权限本地用户。执行中任务仍引用这些授权，故拒绝在
        有任务执行时清理。
        """
        if str(actor or "").startswith("api_key:"):
            raise ValueError("沙箱清理仅允许看板登录会话，API Key 不可代操作")
        for agent in self.agents.values():
            if getattr(agent, "active_roles", None):
                raise ValueError("仍有任务正在执行，请先停止相关任务后再清理沙箱痕迹")
        try:
            from .windows_sandbox import cleanup
        except (ImportError, ValueError) as e:
            raise ValueError("Windows 沙箱清理仅在 Windows 可用") from e
        report = cleanup(
            str(self.config.exec_sandbox.windows.profile or "OrcsySandbox"),
            localuser_name=str(
                self.config.exec_sandbox.windows.localuser_name or "OrcsySandboxUser"))
        return {"ok": not report.get("errors"), "report": report}

    def rollback_task_transaction(self, data: dict, *, actor: str = "") -> dict:
        """人工回滚任务事务（仅看板登录会话；API Key 不可代操作）。"""
        from .task_transaction import rollback_task

        if str(actor or "").startswith("api_key:"):
            raise ValueError("人工回滚仅允许看板登录会话，API Key 不可代操作")
        project = str(data.get("project") or "").strip()
        task_id = str(data.get("id") or "").strip()
        if not project or not task_id:
            raise ValueError("project 与 id 不能为空")
        return rollback_task(self.agents, project, task_id,
                             run_id=str(data.get("run_id") or ""), actor=actor)

    def review_issue_disposition(self, data: dict, *, actor: str = "") -> dict:
        """人工逐条接受/驳回 AI 审查意见（仅看板登录会话）。"""
        from datetime import datetime

        from .runlog import get_run_store
        from .task_control import get_task_controls

        if str(actor or "").startswith("api_key:"):
            raise ValueError("审查意见裁决仅允许看板登录会话，API Key 不可代操作")
        project = str(data.get("project") or "").strip()
        task_id = str(data.get("id") or "").strip()
        run_id = str(data.get("run_id") or "").strip()
        issue_id = str(data.get("issue_id") or "").strip()
        action = str(data.get("action") or "").strip().lower()
        reason = str(data.get("reason") or "").strip()
        if not project or not task_id or not run_id or not issue_id:
            raise ValueError("project / id / run_id / issue_id 不能为空")
        if action not in ("accept", "reject"):
            raise ValueError("action 必须是 accept 或 reject")
        if action == "reject" and not reason:
            raise ValueError("驳回审查意见必须填写理由")
        if get_task_controls().event(project, task_id) is not None:
            raise ValueError("任务正在执行，不能裁决审查意见")

        store = get_run_store()
        try:
            run = store.load_run(project, run_id, limit=1)
        except (FileNotFoundError, ValueError) as e:
            raise ValueError(f"运行记录不存在或不可读：{e}") from e
        meta = run.get("meta") or {}
        if str(meta.get("task_id") or "") != task_id:
            raise ValueError("run_id 与任务不匹配")
        issue = store.update_review_issue(
            project, run_id, issue_id,
            disposition=("rejected" if action == "reject" else "accepted"),
            disposition_reason=(reason[:500] if action == "reject" else ""),
            disposition_actor=actor or "user",
            disposition_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        if issue is None:
            raise ValueError("审查问题不存在或 review.json 不可写")
        fingerprint = str(issue.get("fingerprint") or
                          f"{issue.get('file') or ''}|"
                          f"{int(issue.get('line') or 0)}|"
                          f"{issue.get('severity') or ''}")
        store.append_event(
            project, run_id, "review_issue_disposition",
            actor=actor or "user", issue_id=issue_id, action=action,
            fingerprint=fingerprint, reason_chars=len(reason))
        updated = store.load_run(project, run_id, limit=1)

        found = task_approval_mod.find_task(self.agents, project, task_id)
        if found is not None:
            path = found[0]
            append_progress(
                path,
                f"⚖ 人工{'驳回' if action == 'reject' else '接受'}审查意见 "
                f"{issue_id}（{fingerprint}）"
                + (f"：{reason[:200]}" if reason else ""))
            rejected = [
                i for i in (updated.get("review_issues") or [])
                if str(i.get("disposition") or "") == "rejected"
            ]
            if rejected:
                lines = ["### 人工已驳回的审查意见", ""]
                for i in rejected:
                    loc = str(i.get("file") or "") + (
                        f":{i.get('line')}" if i.get("line") else "")
                    lines.append(
                        f"- [{i.get('severity') or '?'}] {loc or '（无文件）'} — "
                        f"{str(i.get('message') or '')[:500]}"
                        + (f"（理由：{str(i.get('disposition_reason') or '')[:300]}）"
                           if i.get("disposition_reason") else ""))
                upsert_task_section(path, "## 人工审查裁决", "\n".join(lines))
            else:
                remove_task_section(path, "## 人工审查裁决")

        issues = [i for i in (updated.get("review_issues") or [])
                  if isinstance(i, dict)]
        blocking = [
            i for i in issues
            if str(i.get("severity") or "") in ("blocker", "major")
            and not i.get("pre_existing")
            and i.get("verified", True)
            and str(i.get("disposition") or "") not in ("rejected", "withdrawn")
        ]
        rejected_count = sum(
            1 for i in issues
            if str(i.get("disposition") or "") == "rejected")
        return {
            "ok": True,
            "issue": issue,
            "blocking_remaining": len(blocking),
            "rejected": rejected_count,
            "all_blocking_rejected": bool(
                rejected_count and not blocking),
        }

    # ---- 任务评论区（#11）与任务级人类审批门（#12） ----

    @staticmethod
    def _human_author(actor: str, actor_name: str = "") -> dict:
        """评论/审批里的人类作者：会话用户记「用户」，API Key 记哈希前缀。"""
        actor = str(actor or "")
        if actor.startswith("api_key:"):
            return {"type": "human", "id": actor, "name": f"API Key({actor[8:]})"}
        return {"type": "human", "id": actor or "user", "name": actor_name or "用户"}

    def _comment_target(self, project: str, task_id: str):
        """评论/审批端点的公共定位：返回 (agent, task_id, task_path, Task)。

        沿用 task_path 的 ID 合法性与路径越界校验；归档任务仍可 GET 回看评论，
        发表评论由调用方按状态拒绝（add_task_comment）。
        """
        agent = self.agents.get(project)
        if agent is None:
            raise ValueError(f"未知项目：{project}")
        _svc_task_path(self.agents, project, task_id)  # 仅做校验
        found = task_approval_mod.find_task(self.agents, project, task_id)
        if found is None:
            raise ValueError(f"任务不存在：{task_id}")
        path, task = found
        return agent, task_id, path, task

    def task_comments(self, params: dict) -> dict:
        """任务评论列表 + 可 @ 成员 + 在途 @ 状态（任务弹窗打开/轮询时拉取）。"""
        project = str(params.get("project") or "").strip()
        task_id = str(params.get("id") or "").strip()
        agent, task_id, _path, task = self._comment_target(project, task_id)
        comments = read_comments(agent.tasks_dir, task_id)
        runner = get_mention_runner()
        inflight = runner.inflight_for(project, task_id) if runner is not None else []
        approval = None
        if not task.error and task.status == task_approval_mod.STATUS_AWAITING_APPROVAL:
            approval = task_approval_mod.describe(agent.tasks_dir, task)
            approval["project"] = project
        return {
            "ok": True, "comments": comments,
            "members": mention_candidates(agent),
            "inflight": inflight,
            "approval": approval,
            "status": task.status,
            "requires_human_approval": task.requires_human_approval,
            "task_approval_cfg": {
                "enabled": self.config.task_approval.enabled,
                "timeout_minutes": self.config.task_approval.timeout_minutes,
                "timeout_action": self.config.task_approval.timeout_action,
            },
        }

    def add_task_comment(self, data: dict, *, actor: str = "",
                         actor_name: str = "") -> dict:
        """发表一条人类评论；含 @成员 时入队征求只读意见。

        未知成员整条拒绝（ValueError → 400），不静默丢弃。
        """
        project = str(data.get("project") or "").strip()
        task_id = str(data.get("id") or "").strip()
        body = str(data.get("body") or "").strip()
        if not body:
            raise ValueError("评论内容不能为空")
        if len(body) > MAX_BODY_CHARS:
            raise ValueError(f"评论过长（最多 {MAX_BODY_CHARS} 字符）")
        reply_to = str(data.get("reply_to") or "").strip()
        agent, task_id, path, task = self._comment_target(project, task_id)
        if path.parent.name == "done" or task.status in ("done", "cancelled"):
            # 与看板只读态一致：归档/终态任务只能回看，不能新发言（否则
            # append_comment 会把新评论写到活跃 sidecar，与归档文件脑裂）
            raise ValueError("已归档或已终态（done/cancelled）的任务只读回看，不能发表评论")
        mentions = parse_mentions(body, mention_candidates(agent))
        rec = append_comment(
            agent.tasks_dir, task_id,
            author=self._human_author(actor, actor_name), body=body,
            mentions=mentions, reply_to=reply_to)
        log.info("Web 评论 %s/%s（%d 字，@%d 人）", project, task_id, len(body), len(mentions))
        if mentions:
            runner = get_mention_runner()
            if runner is not None:
                runner.submit(project, task_id)
        return {"ok": True, "comment": rec, "queued": mentions}

    def project_chat(self, params: dict) -> dict:
        """项目群聊消息列表 + 可 @ 成员 + 最后一条摘要（群聊页拉取）。"""
        project = str(params.get("project") or "").strip()
        agent = self.agents.get(project)
        if agent is None:
            raise ValueError(f"未知项目：{project}")
        return {
            "ok": True,
            "messages": read_chat(agent.tasks_dir),
            "members": mention_candidates(agent),
            "last": chat_summary(agent.tasks_dir),
        }

    def project_chat_send(self, data: dict, *, actor: str = "",
                          actor_name: str = "") -> dict:
        """群聊发消息：解析 @ → 建任务 + 指派（业务实现在 project_chat）。"""
        return post_message(
            self.agents,
            str(data.get("project") or "").strip(),
            str(data.get("body") or "").strip(),
            author=self._human_author(actor, actor_name))

    def adopt_comments(self, data: dict) -> dict:
        """把评论采纳进任务正文「补充需求」节（task_service.adopt_comments）。

        评论区是讨论与依据、对执行器不可见；正文才是唯一真值。awaiting 任务
        采纳即编辑（凭证作废、写回 open、重新触发审批），状态在返回体里回传。"""
        return _svc_adopt_comments(self.agents, data)

    def task_approval_request(self, data: dict, *, actor: str = "",
                              actor_name: str = "") -> dict:
        """人工对 open 任务发起审批（挂起等人决定）。"""
        project = str(data.get("project") or "").strip()
        task_id = str(data.get("id") or "").strip()
        return task_approval_mod.request(
            self.agents, project, task_id, actor=actor, actor_name=actor_name)

    def task_approval_respond(self, data: dict, *, actor: str = "",
                              actor_name: str = "") -> dict:
        """同意/拒绝任务审批；意见必填；API Key 不允许代批（同风险审批规则）。"""
        if str(actor or "").startswith("api_key:"):
            raise ValueError("任务审批仅允许看板登录会话，API Key 不可代批")
        approved = data.get("approved")
        if not isinstance(approved, bool):
            raise ValueError("approved 必须是布尔值")
        project = str(data.get("project") or "").strip()
        ids_raw = data.get("ids")
        if ids_raw is None:
            ids_raw = [data.get("id")]
        if not isinstance(ids_raw, list) or not ids_raw:
            raise ValueError("缺少任务 id")
        ids = [str(x).strip() for x in ids_raw if str(x).strip()][:100]
        return task_approval_mod.respond(
            self.agents, project, ids, approved=approved,
            comment=str(data.get("comment") or ""), actor=actor, actor_name=actor_name)

    # ---- 镜像源测速与应用 ----

    def mirror_test(self, data: dict) -> dict:
        """测速镜像源（可只测单类别），结果落边车并返回。

        HTTP 直连探测（绕过系统代理），全量约 20 个源并发测，最坏 ~15s——
        ThreadingHTTPServer 下不阻塞其它请求；前端按钮转 loading。
        """
        category = str((data or {}).get("category") or "").strip() or None
        if category and category not in CATEGORY_KEYS:
            raise ValueError(f"未知镜像类别：{category}（可用：{', '.join(CATEGORY_KEYS)}）")
        results = self.mirror_runtime.run_speedtest(category)
        ok = sum(1 for v in results.values() if v is not None)
        log.info("Web 镜像测速%s：%d/%d 可达",
                 f"（{category}）" if category else "", ok, len(results))
        return {"ok": True, "results": results,
                "speeds": self.mirror_runtime.load_speeds(),
                "message": f"测速完成：{ok}/{len(results)} 个源可达"}

    def mirror_apply(self, data: dict) -> dict:
        """把代理类（GOPROXY/pip/npm）最快源写进 env.vars（覆盖同名旧值）。"""
        fastest = self.mirror_runtime.apply_fastest()
        if not fastest:
            raise ValueError("没有可用的测速结果：请先点「测速」，成功后再应用最快源")
        merged = {**self.config.env.vars, **fastest}
        self.save_settings({"env": {"vars": merged}})
        log.info("Web 应用最快镜像源到 env.vars：%s", fastest)
        return {"ok": True, "applied": fastest,
                "message": "已写入 Agent 子进程环境变量："
                           + "，".join(f"{k}={v}" for k, v in fastest.items())}

    # ---- 查询 ----

    def replan_history(self, params: dict) -> dict:
        """ORC-01 计划快照与重规划历史（项目级只读 sidecar）。"""
        from .replanning import list_plans
        project = str(params.get("project") or "").strip()
        try:
            limit = int(params.get("limit") or 100)
        except (TypeError, ValueError):
            raise ValueError("limit 必须是整数") from None
        if project:
            agent = self.agents.get(project)
            if agent is None:
                raise ValueError(f"未知项目：{project}")
            plans = list_plans(agent.tasks_dir, limit=limit)
        else:
            plans = []
            for name, agent in self.agents.items():
                for item in list_plans(agent.tasks_dir, limit=limit):
                    plans.append({"project": name, **item})
            plans.sort(key=lambda x: (x.get("created_at") or ""), reverse=True)
            plans = plans[:max(1, min(limit, 500))]
        return {"ok": True, "project": project, "plans": plans}

    def metrics(self, params: dict) -> dict:
        """OBS-01 成本/质量/返工闭环指标；?project= 过滤，?compare=1 对比上一窗口。"""
        from .metrics import compare_metrics, compute_metrics
        from .runlog import get_run_store
        from .usage import get_usage_store

        try:
            days = int(params.get("days") or 14)
        except (TypeError, ValueError):
            raise ValueError("days 必须是整数") from None
        if not 1 <= days <= 180:
            raise ValueError("days 应为 1~180")
        want = str(params.get("project") or "").strip()
        projects = [
            (p.name, Path(p.path) / p.tasks_dir)
            for p in self.config.projects
            if (not want or p.name == want)
        ]
        if want and not projects:
            raise ValueError(f"未知项目：{want}")
        compare = str(params.get("compare") or "") in ("1", "true", "yes")
        runs_map = {}
        try:
            store = get_run_store()
            for name, _ in projects:
                runs = store.list_runs(project=name, limit=500)
                for run in runs:
                    try:
                        run["review_issues"] = store.review_issue_stats(
                            name, str(run.get("run_id") or ""))
                    except Exception:  # noqa: BLE001 — 统计旁路
                        pass
                runs_map[name] = runs
        except Exception:  # noqa: BLE001 — 台账不可用不影响用量指标
            runs_map = {}
        try:
            usage = get_usage_store().entries(days=days * 2 if compare else days)
        except Exception:  # noqa: BLE001
            usage = []
        budget = self.config.budget
        # 汇率取当前生效值（自动获取或手动）：指标与预算闸门口径一致
        rate = effective_usd_to_cny(budget)
        current = compute_metrics(projects, days=days, prices=budget.prices,
                                  usd_to_cny=rate,
                                  usage_entries=usage, runs_by_project=runs_map)
        if compare:
            previous = compute_metrics(projects, days=days,
                                       prices=budget.prices,
                                       usd_to_cny=rate,
                                       usage_entries=usage, runs_by_project=runs_map,
                                       previous=True)
            current["comparison"] = compare_metrics(current, previous)
        return {"ok": True, "metrics": current}

    # ---- 盲测评测（ECO-01/02）----

    def _eval_target(self, project_name: str,
                     manifest_rel: str = "") -> tuple[ProjectConfig, Path]:
        name = str(project_name or "").strip()
        project = next((p for p in self.config.projects if p.name == name), None)
        if project is None:
            raise ValueError(f"未知项目：{name}")
        rel = str(manifest_rel or "eval.yaml").strip()
        if not rel:
            rel = "eval.yaml"
        path = (project.path / rel).resolve()
        root = project.path.resolve()
        if path != root and root not in path.parents:
            raise ValueError("评测清单必须位于项目目录内")
        if path.suffix.lower() not in (".yaml", ".yml") or not path.is_file():
            raise ValueError(f"评测清单不存在或不是 YAML：{rel}")
        return project, path

    def eval_preview(self, params: dict) -> dict:
        from .evaluation import load_manifest
        project, path = self._eval_target(
            str(params.get("project") or ""), str(params.get("path") or ""))
        manifest = load_manifest(path)
        blind = sum(1 for t in manifest.tasks if t.split == "blind")
        heldout = sum(1 for t in manifest.tasks if t.split == "heldout")
        return {"ok": True, "manifest": {
            "name": manifest.name, "version": manifest.version,
            "baseline": manifest.baseline, "project": manifest.project,
            "tasks": len(manifest.tasks), "blind": blind, "heldout": heldout,
            "path": str(path.relative_to(project.path.resolve())),
        }}

    def eval_run(self, data: dict) -> dict:
        project, path = self._eval_target(
            str(data.get("project") or ""), str(data.get("path") or ""))
        job_id = f"eval-{int(time.time() * 1000)}-{secrets.token_hex(3)}"
        job = {"id": job_id, "status": "running", "project": project.name,
               "manifest": str(path.relative_to(project.path.resolve())),
               "started_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        with self._eval_lock:
            self._eval_jobs[job_id] = job
            # 只保留最近 20 个作业，避免长时间运行内存膨胀
            if len(self._eval_jobs) > 20:
                for old in sorted(self._eval_jobs, key=lambda k: self._eval_jobs[k].get(
                        "started_at", ""))[:len(self._eval_jobs) - 20]:
                    self._eval_jobs.pop(old, None)
        threading.Thread(target=self._eval_worker,
                         args=(job_id, project, path), daemon=True).start()
        return {"ok": True, "job": dict(job)}

    def _eval_worker(self, job_id: str, project: ProjectConfig,
                     manifest_path: Path) -> None:
        from .evaluation import build_report, load_manifest
        try:
            manifest = load_manifest(manifest_path)
            report = build_report(
                manifest, project=project.path, manifest_path=manifest_path,
                allowed_commands=resolve_commands(self.config.commands, project))
            with self._eval_lock:
                job = self._eval_jobs.get(job_id)
                if job is not None:
                    job.update(status="done", report=report,
                               _manifest=manifest, _manifest_path=manifest_path,
                               finished_at=time.strftime("%Y-%m-%d %H:%M:%S"))
        except Exception as e:  # noqa: BLE001 — 作业失败回传，不拖垮服务
            log.warning("评测作业 %s 失败：%s", job_id, e)
            with self._eval_lock:
                job = self._eval_jobs.get(job_id)
                if job is not None:
                    job.update(status="error", error=str(e),
                               finished_at=time.strftime("%Y-%m-%d %H:%M:%S"))

    def eval_job(self, params: dict) -> dict:
        job_id = str(params.get("id") or "").strip()
        with self._eval_lock:
            job = self._eval_jobs.get(job_id)
            if job is None:
                raise ValueError("评测作业不存在（可能已重启）")
            return {"ok": True, "job": {
                k: v for k, v in job.items() if not k.startswith("_")}}

    def eval_export(self, params: dict) -> tuple[bytes, str, str]:
        """导出评测工件包（zip）：报告/清单/schema/策略/提示词/轨迹/校验和。"""
        from .evaluation import export_bundle
        job_id = str(params.get("id") or "").strip()
        with self._eval_lock:
            job = self._eval_jobs.get(job_id)
            if job is None or job.get("status") != "done":
                raise ValueError("评测作业不存在或尚未完成")
            report = job.get("report")
            manifest = job.get("_manifest")
            project_name = str(job.get("project") or "")
        if not isinstance(report, dict) or manifest is None:
            raise ValueError("评测作业缺少报告/清单，无法导出")
        with tempfile.TemporaryDirectory(prefix="orcsy-eval-") as td:
            out = Path(td) / "bundle"
            export_bundle(report, manifest, out, config=self.config,
                          project_name=project_name)
            archive = shutil.make_archive(str(Path(td) / f"{job_id}"), "zip",
                                          root_dir=str(out))
            data = Path(archive).read_bytes()
        return data, "application/zip", f"{job_id}.zip"

    def _alerts_cfg_public(self) -> dict:
        """告警配置回显：密码/签名密钥/URL 只给掩码与 configured，供设置页三态保存。"""
        cfg = self.config.alerts
        email = cfg.email
        webhook = cfg.webhook
        password_masked = mask_secret(email.password)
        if not password_masked and email.password_ref:
            password_masked = "••••••••"
        secret_masked = mask_secret(webhook.secret)
        if not secret_masked and webhook.secret_ref:
            secret_masked = "••••••••"
        return {
            "enabled": cfg.enabled,
            "scan_seconds": cfg.scan_seconds,
            "max_per_minute": cfg.max_per_minute,
            "language": cfg.language,
            "email": {
                "enabled": email.enabled,
                "smtp_host": email.smtp_host,
                "smtp_port": email.smtp_port,
                "security": email.security,
                "username": email.username,
                "from": email.from_addr,
                "to": list(email.to),
                "subject_prefix": email.subject_prefix,
                "verify_tls": email.verify_tls,
                "timeout_seconds": email.timeout_seconds,
                "password_masked": password_masked,
                "password_configured": bool(email.password or email.password_ref),
            },
            "webhook": {
                "enabled": webhook.enabled,
                "verify_tls": webhook.verify_tls,
                "timeout_seconds": webhook.timeout_seconds,
                # 自定义头可能带 Authorization：只回键名 + 掩码值
                "headers": {str(k): mask_secret(str(v)) for k, v in webhook.headers.items()},
                "url_configured": bool(webhook.url),
                "url_masked": _mask_alert_url(webhook.url),
                "secret_masked": secret_masked,
                "secret_configured": bool(webhook.secret or webhook.secret_ref),
            },
            "rules": {
                kind: {
                    "enabled": rule.enabled,
                    "channels": list(rule.channels),
                    "cooldown_seconds": rule.cooldown_seconds,
                    "repeat_interval_seconds": rule.repeat_interval_seconds,
                    "max_repeats": rule.max_repeats,
                    "projects": list(rule.projects),
                    "priorities": list(rule.priorities),
                }
                for kind, rule in cfg.rules.items()
            },
        }

    def full_state(self, summary: bool = False) -> dict:
        """全量看板状态。summary=True 为移动端轻量摘要：剔除 60KB 日志尾部与
        归档任务列表（手机蜂窝网络下的轮询流量从 ~80KB 压到几 KB）。"""
        projects = []
        try:
            budget_today = get_budget_store().snapshot()
        except Exception:  # noqa: BLE001 — 用量文件异常不影响看板
            budget_today = {}
        bcfg = self.config.budget
        # 先读一次生效汇率：auto 模式会把内存回退值 usd_to_cny 同步为最近一次成功汇率，
        # 保证下面 budget_cfg.usd_to_cny 与 usd_to_cny_live 一致。
        budget_rate_live = exchange_rate_current(bcfg, allow_fetch=False)
        b_limit = int(bcfg.max_tokens_per_project_per_day or 0)
        pending_task_approvals_all: list[dict] = []
        try:
            health = get_resilience_store().snapshot()
        except Exception:  # noqa: BLE001 — 熔断状态异常不影响看板
            health = {}

        def _budget_paused(name: str) -> bool:
            if not bcfg.enabled or b_limit <= 0:
                return False
            day = budget_today.get(name) or {}
            return int(day.get("total_tokens") or 0) >= b_limit
        # 分段计时：轮询慢时能直接定位是哪段（任务文件解析/git 探测/日志尾部…）
        _t_all = time.monotonic()
        _seg: dict[str, float] = {}
        _seg_last = _t_all

        def _mark(seg: str) -> None:
            nonlocal _seg_last
            now = time.monotonic()
            _seg[seg] = _seg.get(seg, 0.0) + (now - _seg_last)
            _seg_last = now

        for name, agent in self.agents.items():
            _mark("其他")
            open_tasks, errors = scan_tasks(agent.tasks_dir)
            all_statuses, done_ids = collect_task_statuses(agent.tasks_dir)
            archive_dir = agent.tasks_dir / "done"
            # 归档折叠条只展示 标题/优先级/id：用轻量元数据（不含 2000 字符正文），
            # summary（移动端）与桌面都返回全部归档；单条约百字节，不返回正文，
            # 既保证折叠条计数与 done/ 目录一致，也不会把轮询流量撑爆
            archived = []
            if archive_dir.is_dir():
                for f in sorted(archive_dir.glob("*.md")):
                    t = parse_task_file(f)
                    archived.append({
                        "id": t.id, "title": t.title,
                        "priority": t.priority, "status": t.status,
                    })
            _mark(f"任务解析({name})")
            p = agent.project
            # 所有文件（含 in_progress/blocked/cancelled），不只是 open
            all_tasks = []
            pending_task_approvals: list[dict] = []
            if agent.tasks_dir.is_dir():
                for f in sorted(agent.tasks_dir.glob("*.md")):
                    t = parse_task_file(f)
                    dep_info = None if t.error else evaluate_task_dependencies(t, all_statuses, done_ids)
                    item = self._task_dict(t, dep_info)
                    # 评论数徽标（轻量：只数行数，不解析正文）
                    item["comment_count"] = comment_summary(agent.tasks_dir, t.id)["count"]
                    all_tasks.append(item)
                    # 任务级人工审批：挂起中的任务进顶栏「待审批」分区
                    if (not t.error
                            and t.status == task_approval_mod.STATUS_AWAITING_APPROVAL):
                        entry = task_approval_mod.describe(agent.tasks_dir, t)
                        entry["project"] = name
                        pending_task_approvals.append(entry)
            _mark(f"评论/依赖({name})")
            is_git = agent.executor.probe_git_repo()
            pending_git = (git_service.pending_changes(agent) if is_git
                           else {"is_git": False, "count": 0, "files": [], "repos": []})
            _mark(f"git探测({name})")
            projects.append({
                "name": name,
                "path": str(p.path),
                "enabled": p.enabled,
                # 预算软停状态与今日用量：按当前配置与用量实时计算，
                # 不依赖执行侧 Agent 实例（看板 Agent 不参与扫描）
                "budget_paused": _budget_paused(name),
                "budget_today": budget_today.get(name) or {},
                # 熔断状态（V1-R4）：paused / 原因 / 连续失败 / 窗口失败率
                "health": health.get(name) or {"paused": False},
                "tasks_dir": p.tasks_dir,
                "guide_file": p.guide_file,
                "max_tasks_per_cycle": p.max_tasks_per_cycle,
                "max_agent_turns": p.max_agent_turns,
                "allowed_branch": p.allowed_branch,
                "allowed_commands": p.allowed_commands,
                "premerge_test_enabled": p.premerge_test_enabled,
                "premerge_test_command": p.premerge_test_command,
                "ci": ci_to_yaml(p.ci),
                "quality_gate": quality_to_yaml(p.quality_gate),
                "code_graph": p.code_graph,
                "replan": p.replan,
                "knowledge_refs": p.knowledge_refs or [],
                "runner": p.runner,
                "harness": p.harness,
                # 项目级密钥同样只出掩码（H2 同规则）：项目专属模型 api_key 与
                # 仓库 token/密码都随 /api/state 外发，不能给明文
                "llm": self._project_llm_public(p.llm),
                # 项目级审查配置：原始覆盖值（review_enabled/review_llm/review_max_rounds）
                # + 生效值（开关/模型掩码/返工上限），前端展示「跟随全局」态用
                "review_enabled": p.review_enabled,
                "review_llm": self._project_llm_public(p.review_llm),
                "review_max_rounds": p.review_max_rounds,
                "review": self._project_review_public(p),
                "debug_allowed_hosts": p.debug_allowed_hosts or None,
                "commit_and_merge": p.commit_and_merge,
                "commit_and_merge_effective": resolve_commit_and_merge(self.config.git, p),
                "git_author_name": p.git_author_name,
                "git_author_email": p.git_author_email,
                "worktree_isolation_effective": resolve_worktree_isolation(self.config.git, p),
                "pending_git_changes": pending_git,
                # 项目群聊摘要（最后一条消息预览，看板卡片「群组化」用；轻量只读）
                "chat": chat_summary(agent.tasks_dir),
                "team": self._team_public(p.team),
                "team_enabled": bool(p.team and p.team.enabled),
                "team_members_effective": self._team_members_effective(p),
                "active_roles": dict(getattr(agent, "active_roles", {}) or {}),
                "repo": self._repo_public(p.repo),
                # 第三方任务源：零明文外发——只出来源配置、是否已配凭据与最近同步状态
                "task_sources": self._task_sources_public(p, name),
                # 项目级工具开关覆盖；null = 跟随全局（前端显示「跟随全局」态）
                "tools": p.tools or None,
                # 项目级访问权限覆盖（原始值）+ 当前生效值（前端展示用）
                "permission_mode": p.permission_mode,
                "permission_mode_effective": resolve_permission_mode(
                    self.config.permissions, p),
                # 定时拉取 Issues：repo.auto_pull_interval 启用时附最近一次自动拉取状态
                "issue_auto_pull": (
                    {**(self.scheduler.issue_pull_status.get(name) or {}),
                     "interval": p.repo["auto_pull_interval"]}
                    if (p.repo or {}).get("auto_pull_interval") else None
                ),
                # 实时探测而非会话缓存：用户可能事后手动 init git，5s 轮询
                # 也能看到最新状态（探测带 .git 存在性预判，开销可忽略）
                "is_git_repo": is_git,
                # 含 gitlink/嵌套仓库时已回退主工作区串行模式（见 design-nested-repo-compat）
                "nested_gitlinks": list(getattr(agent.executor, "gitlinks", [])),
                "guide_file_path": str(p.path / p.guide_file),
                "guide_exists": (p.path / p.guide_file).exists(),
                "tasks": all_tasks,
                "parse_errors": [{"id": t.id, "path": str(t.path), "error": t.error}
                                 for t in errors],
                "archived": archived,
            })
            pending_task_approvals_all.extend(pending_task_approvals)
        _mark("其他")
        # 总耗时 ≥2s：输出分段明细（慢请求 WARNING 只有总时长，这里给分解）
        total = time.monotonic() - _t_all
        if total >= 2.0:
            breakdown = "、".join(f"{k}={v * 1000:.0f}ms" for k, v in _seg.items()
                                  if v >= 0.05)
            log.warning("full_state 慢：%.0f ms（%s）", total * 1000, breakdown)
        store = get_secret_store()
        return {
            "version": __version__,
            "config_path": str(self.config.source_path) if self.config.source_path else "",
            # 凭据后端状态：keyring=OS 凭据库；file=0600 headless 降级；env=只读注入
            "secret_store": (store.status() if store is not None else {
                "backend": "none", "file": "", "file_secret": False,
                "file_mode": "", "secure_backend": False, "read_only": False,
            }),
            # 命令/LSP Runner 健康（15s 缓存，不可用时看板不能每 5s 卡 1.5s）
            "runner_health": runner_health(),
            "llm": {
                "provider": self.config.llm.provider,
                "model": self.config.llm.model,
                "base_url": self.config.llm.base_url,
                "key_configured": bool(self.config.llm.api_key),
                # 密钥只出掩码不出明文（H2）：看板设置页用它提示「已配置，留空保持」
                "api_key_masked": mask_secret(self.config.llm.api_key),
                "temperature": self.config.llm.temperature,
                "max_tokens": self.config.llm.max_tokens,
                "max_context_tokens": self.config.llm.max_context_tokens,
                "enable_thinking": self.config.llm.enable_thinking,
                "reasoning_effort": self.config.llm.reasoning_effort,
                "timeout_seconds": self.config.llm.timeout_seconds,
                "retry_count": self.config.llm.retry_count,
                "retry_cooldown_seconds": self.config.llm.retry_cooldown_seconds,
                "extra_body": self.config.llm.extra_body,
                "tool_protocol": self.config.llm.tool_protocol,
            },
            # 仅当前配置引用到的模型：厂商列表拉取时缓存的档位能力
            "model_capabilities": self._configured_model_caps(),
            # 全局审查配置：模型掩码同规则（api_key 不出明文）；model_configured
            # = 审查未启用默认态判定（设置页中性提示「配置一个不同模型即开启」）
            "review_cfg": {
                "enabled": self.config.review.enabled,
                "model_configured": self.config.review.llm is not None,
                "provider": self.config.review.llm.provider if self.config.review.llm else "openai",
                "model": self.config.review.llm.model if self.config.review.llm else "",
                "base_url": self.config.review.llm.base_url if self.config.review.llm else "",
                "api_key_masked": mask_secret(self.config.review.llm.api_key) if self.config.review.llm else "",
                "tool_protocol": self.config.review.llm.tool_protocol if self.config.review.llm else "",
                "enable_thinking": (self.config.review.llm.enable_thinking
                                    if self.config.review.llm else False),
                "reasoning_effort": (self.config.review.llm.reasoning_effort
                                     if self.config.review.llm else ""),
                "max_turns": self.config.review.max_turns,
                "max_review_rounds": self.config.review.max_review_rounds,
                "allow_test_commands": self.config.review.allow_test_commands,
                "squash_merge": self.config.review.squash_merge,
                "security_enabled": self.config.review.security_enabled,
                "security_fail_on": self.config.review.security_fail_on,
                "max_issues": self.config.review.max_issues,
                "require_evidence": self.config.review.require_evidence,
                "require_rework_verification":
                    self.config.review.require_rework_verification,
                "verify_repro": self.config.review.verify_repro,
            },
            "scheduler": self.scheduler.status(),
            "update": self._healed_update_state(),
            # 上次升级结果：一次性曝光给前端弹窗（读后即清，避免轮询反复弹）
            "update_result": self._pop_update_result(),
            "scheduler_cfg": {
                "interval_seconds": self.config.scheduler.interval_seconds,
                "max_parallel_agents": self.config.scheduler.max_parallel_agents,
            },
            # 子代理并发预算：max_parallel/adaptive 是配置值，pools 是运行时
            # 实际生效值（自适应撞过 429 时 limit 会低于 max_parallel）
            "subagent_cfg": {
                "max_parallel": self.config.subagent.max_parallel,
                "adaptive": self.config.subagent.adaptive,
                "pools": snapshot_pools(),
            },
            "web_cfg": {
                "host": self.config.web.host,
                "port": self.config.web.port,
                "open_browser": self.config.web.open_browser,
                # 只回显开关状态，绝不回显密码本身
                "auth_enabled": self.auth_enabled,
                "api_keys_configured": bool(self.config.web.api_keys),
                "api_keys_masked": [mask_secret(k) for k in self.config.web.api_keys],
                "cors_origins": list(self.config.web.cors_origins),
                # 反代部署（移动端远程访问）：信任代理链与对外公网地址
                "trusted_proxies": list(self.config.web.trusted_proxies),
                "public_url": self.config.web.public_url,
            },
            "update_cfg": {
                "repo": self.config.update.repo,
                # 令牌只出掩码不出明文（H2），与 llm.api_key 同规则
                "token_masked": mask_secret(self.config.update.token),
                "token_configured": bool(self.config.update.token),
                "auto_check": self.config.update.auto_check,
                "channel": self.config.update.channel,
            },
            "notify_cfg": {
                "sound": self.config.notify.sound,
                "system": self.config.notify.system,
            },
            # 外部告警（邮件 / Webhook）：密码/签名密钥/URL 只回掩码 + configured
            "alerts_cfg": self._alerts_cfg_public(),
            "alerts_status": alerts.status(),
            # 数据脱敏设置（custom_patterns 是用户自填正则，非密钥，直接回显）
            "masking_cfg": {
                "enabled": self.config.masking.enabled,
                "enhanced_rules": self.config.masking.enhanced_rules,
                "custom_patterns": list(self.config.masking.custom_patterns),
            },
            "logging": {"retention_days": self.config.logging.retention_days,
                        "max_total_mb": self.config.logging.max_total_mb},
            # 运行台账（V1-R1）：开关/保留期/占用上限 + 目录与当前占用（只读展示）
            "runlog": {
                "enabled": self.config.runlog.enabled,
                "dir": str(self.config.runlog.dir or ""),
                "retention_days": self.config.runlog.retention_days,
                "max_total_mb": self.config.runlog.max_total_mb,
            },
            # 目录迁移进度（前端据此锁定控件；迁移中每秒轮询专用端点）
            "runlog_migration": get_run_store().migration_status(),
            # 已注册的任务源适配器类型（看板绑定来源时渲染类型下拉）
            "task_source_types": provider_types(),
            # 预算硬闸：配置 + 各项目今日用量
            "budget_cfg": {
                "enabled": self.config.budget.enabled,
                "max_tokens_per_task": self.config.budget.max_tokens_per_task,
                "max_tokens_per_project_per_day":
                    self.config.budget.max_tokens_per_project_per_day,
                "max_cost_per_task_cny": self.config.budget.max_cost_per_task_cny,
                "usd_to_cny": self.config.budget.usd_to_cny,
                "usd_to_cny_source": self.config.budget.usd_to_cny_source,
                # 当前生效汇率（只读缓存，不触发网络请求）
                "usd_to_cny_live": budget_rate_live,
                "prices": {k: dict(v) for k, v in self.config.budget.prices.items()},
            },
            "budget_today": budget_today,
            # 熔断停机（V1-R4）：阈值配置 + 各项目健康状态（health 挂在项目上）
            "resilience_cfg": {
                "enabled": self.config.resilience.enabled,
                "max_consecutive_failures":
                    self.config.resilience.max_consecutive_failures,
                "window_minutes": self.config.resilience.window_minutes,
                "max_failure_rate": self.config.resilience.max_failure_rate,
                "min_samples": self.config.resilience.min_samples,
                "auto_resume": self.config.resilience.auto_resume,
            },
            # 统一出口白名单（V1-R6）：配置 + 推导主机 + 运行计数/最近拒绝
            "egress_cfg": {
                "mode": self.config.egress.mode,
                "extra_hosts": list(self.config.egress.extra_hosts),
                "audit": self.config.egress.audit,
            },
            "egress_status": egress_snapshot(),
            # 存储目标 + 备份/归档配置：密钥只出掩码不出明文（H2 同规则）
            "storage_targets": {
                name: {
                    "type": t.type,
                    "dir": t.dir,
                    "url": t.url,
                    "username": t.username,
                    "password_masked": mask_secret(t.password),
                    "endpoint": t.endpoint,
                    "bucket": t.bucket,
                    "region": t.region,
                    "access_key_masked": mask_secret(t.access_key),
                    "secret_key_masked": mask_secret(t.secret_key),
                    "session_token_masked": mask_secret(t.session_token),
                }
                for name, t in self.config.storage_targets.items()
            },
            "backup_cfg": {
                "enabled": self.config.backup.enabled,
                "target": self.config.backup.target,
                "keep_last": self.config.backup.keep_last,
                "schedule_enabled": self.config.backup.schedule_enabled,
                "schedule_interval": self.config.backup.schedule_interval,
                "schedule_unit": self.config.backup.schedule_unit,
            },
            "archive_cfg": {
                "enabled": self.config.archive.enabled,
                "target": self.config.archive.target,
                "include_runs": self.config.archive.include_runs,
                "keep_last": self.config.archive.keep_last,
            },
            # 工具开关：全局生效 map + 工具目录（名称/描述取自 TOOLS 注册表）。
            # finish 也进目录——前端把它渲染成「常开且禁用」的展示行，
            # validate_tools_map 会剥掉任何 finish 条目，配置语义不受影响
            "tools_cfg": dict(self.config.tools.enabled),
            "tools_catalog": [
                {
                    "name": name,
                    "description": desc,
                    "group": next((g for g, members in TOOL_GROUPS.items() if name in members), None),
                    "category": next((c["key"] for c in TOOL_CATEGORIES if name in c["tools"]), None),
                    "is_mutating": name in MUTATING_TOOLS,
                    "is_risky": name in RISKY_TOOLS,
                    "default_off": name in DEFAULT_OFF_TOOLS,
                }
                for name, (desc, _, _) in TOOLS.items()
            ],
            "tool_groups": {k: list(v) for k, v in TOOL_GROUPS.items()},
            "tool_categories": TOOL_CATEGORIES,
            "default_off_tools": sorted(DEFAULT_OFF_TOOLS),
            # 本地调试配置（Chrome/Edge 与后台服务）
            "local_debug_cfg": {
                "browser": self.config.local_debug.browser,
                "browser_executable": self.config.local_debug.browser_executable,
                "headless": self.config.local_debug.headless,
                "allowed_hosts": list(self.config.local_debug.allowed_hosts),
                "navigation_timeout_seconds": self.config.local_debug.navigation_timeout_seconds,
                "service_ready_timeout_seconds": self.config.local_debug.service_ready_timeout_seconds,
                "max_services": self.config.local_debug.max_services,
                "artifacts_retention_days": self.config.local_debug.artifacts_retention_days,
            },
            # Git 提交与合并配置（默认关闭，改动直接保留在工作区）
            "git_cfg": {
                "commit_and_merge": self.config.git.commit_and_merge,
                "author_name": self.config.git.author_name,
                "author_email": self.config.git.author_email,
            },
            # 任务评论区 @Agent 并发与预算上限（设置页「任务评论与 @Agent」）
            "task_comments_cfg": {
                "enabled": self.config.task_comments.enabled,
                "max_concurrent": self.config.task_comments.max_concurrent,
                "max_per_task": self.config.task_comments.max_per_task,
                "max_per_task_daily": self.config.task_comments.max_per_task_daily,
                "max_turns": self.config.task_comments.max_turns,
            },
            # 访问权限：全局配置 + 当前挂起的审批请求（看板 5s 轮询刷新，
            # 顶栏「待审批」徽标与审批面板都读这里）
            "permissions_cfg": {
                "mode": self.config.permissions.mode,
                "timeout_minutes": self.config.permissions.timeout_minutes,
            },
            "harnesses": {
                name: spec.to_dict() for name, spec in self.config.harnesses.items()
            },
            "operation_policy_cfg": {
                "enabled": self.config.operation_policy.enabled,
                "rules": dict(self.config.operation_policy.rules),
                "deny_patterns": list(self.config.operation_policy.deny_patterns),
            },
            "transactional_sandbox_cfg": {
                "enabled": self.config.transactional_sandbox.enabled,
                "mode": self.config.transactional_sandbox.mode,
                "rollback_on": list(self.config.transactional_sandbox.rollback_on),
            },
            "exec_sandbox_cfg": {
                "enabled": self.config.exec_sandbox.enabled,
                "scrub_env": self.config.exec_sandbox.scrub_env,
                "env_deny_patterns": list(self.config.exec_sandbox.env_deny_patterns),
                "env_allow": list(self.config.exec_sandbox.env_allow),
                "command_prefix": list(self.config.exec_sandbox.command_prefix),
                # Windows 沙箱块必须完整外发：此前漏出导致设置页草稿永远回退
                # 默认（enabled=false），任意保存都会把已开启的沙箱静默关掉
                "windows": {
                    "enabled": self.config.exec_sandbox.windows.enabled,
                    "profile": self.config.exec_sandbox.windows.profile,
                    "grant_project_acl": self.config.exec_sandbox.windows.grant_project_acl,
                    "grant_paths": list(self.config.exec_sandbox.windows.grant_paths),
                    "job_memory_mb": self.config.exec_sandbox.windows.job_memory_mb,
                    "job_process_limit": self.config.exec_sandbox.windows.job_process_limit,
                    "mode": self.config.exec_sandbox.windows.mode,
                    "localuser_name": self.config.exec_sandbox.windows.localuser_name,
                    "network_mode": self.config.exec_sandbox.windows.network_mode,
                    "network_allow": list(self.config.exec_sandbox.windows.network_allow),
                },
            },
            "lsp_cfg": {
                "enabled": self.config.lsp.enabled,
                "timeout_seconds": self.config.lsp.timeout_seconds,
                "max_results": self.config.lsp.max_results,
                "languages": list(self.config.lsp.languages),
            },
            "code_graph_cfg": {
                "enabled": self.config.code_graph.enabled,
                "max_files": self.config.code_graph.max_files,
                "max_file_kb": self.config.code_graph.max_file_kb,
            },
            "replan_cfg": {
                "enabled": self.config.replan.enabled,
                "max_replans": self.config.replan.max_replans,
                "time_multiplier": self.config.replan.time_multiplier,
            },
            "approvals": get_manager().pending(),
            # 合入前风险审批：配置 + 当前挂起请求（看板 5s 轮询刷新）
            "approval_providers": {
                name: self._provider_public(p)
                for name, p in self.config.approval_providers.items()
            },
            "approvers": {
                email: dict(ids)
                for email, ids in self.config.approvers.items()
            },
            "risk_approval_cfg": {
                "enabled": self.config.risk_approval.enabled,
                "policy": dict(self.config.risk_approval.policy),
                "timeout_minutes": self.config.risk_approval.timeout_minutes,
                "extra_high_risk_paths": list(
                    self.config.risk_approval.extra_high_risk_paths),
                "provider": self.config.risk_approval.provider,
                "quorum": dict(self.config.risk_approval.quorum),
                "allowed_approvers": {
                    level: list(emails)
                    for level, emails in
                    self.config.risk_approval.allowed_approvers.items()
                },
                "callback_url": self.config.risk_approval.callback_url,
                "poll_interval_seconds":
                    self.config.risk_approval.poll_interval_seconds,
            },
            "risk_approvals": [
                {**item, "mode": "single"}
                for item in get_risk_approval_manager().pending()
            ] + [
                {**item, "mode": "quorum"}
                for item in get_quorum_manager(
                    claims_state_dir(self.config)).pending()
            ],
            # 任务级人类审批门（执行前）：配置 + 挂起中的任务
            "task_approval_cfg": {
                "enabled": self.config.task_approval.enabled,
                "timeout_minutes": self.config.task_approval.timeout_minutes,
                "timeout_action": self.config.task_approval.timeout_action,
            },
            "task_approvals": pending_task_approvals_all,
            "task_comments_cfg": {
                "enabled": self.config.task_comments.enabled,
                "max_per_task_daily": self.config.task_comments.max_per_task_daily,
            },
            # 命令白名单开关：全局生效 map + 默认白名单目录（逐命令 NSwitch 用）
            "commands_cfg": dict(self.config.commands.enabled),
            "commands_catalog": list(DEFAULT_ALLOWED_COMMANDS),
            "command_categories": COMMAND_CATEGORIES,
            # Agent 子进程自定义环境变量（代理/国内镜像），设置页可视化编辑
            "env_cfg": dict(self.config.env.vars),
            # PATH 自动修复开关（env 节的 path_autofix）：env_cfg 本体保持
            # vars dict 结构（前端 Object.entries 直接消费），开关另用顶级键
            "env_path_autofix": self.config.env.path_autofix,
            # 镜像源管理：类别表 + 各类别源清单（内置在前、含启用态）+ 用户配置
            # + 测速结果边车（设置页「镜像源管理与测速选源」卡片全量数据）
            "mirror_categories": [
                {"key": c.key, "label": c.label, "kind": c.kind, "env_var": c.env_var}
                for c in CATEGORIES
            ],
            "mirrors_catalog": self.mirror_runtime.sources(),
            "mirrors_cfg": {
                "custom": {k: list(v) for k, v in self.config.mirrors.custom.items()},
                "disabled": list(self.config.mirrors.disabled),
            },
            "mirror_speeds": self.mirror_runtime.load_speeds(),
            # 模型用量：总体 + 各项目 + 按角色 + 近 12 周逐日 + 最近记录
            "usage": get_usage_store().summary(days=84),
            # 项目小组：全局内置角色元信息 + 用户自定义预设池（api_key 仅出掩码）
            "built_in_roles": BUILT_IN_ROLES,
            "role_prompt_templates": ROLE_PROMPT_TEMPLATES,
            "agent_profiles": {
                pid: self._profile_public(prof)
                for pid, prof in self.config.agent_profiles.items()
            },
            "app_autostart": self.app_autostart_status(),
            "skills_dir": str(self.skills_dir),
            "skills": [self._skill_dict(s) for s in skills_lib.load_skills(self.skills_dir)],
            "projects": projects,
            # 摘要模式省略 60KB 日志尾部：手机轮询流量大头，桌面端保持全量
            # 只读 cmd_web 传入的绝对日志路径；AppState 在嵌入/测试构造时
            # 没有 log_path，回退相对配置值会读错进程 CWD 下的同名文件。
            "log_tail": ("" if summary or not self.log_path
                         else read_log_tail(self.log_path)),
        }

    @staticmethod
    def _provider_public(p) -> dict:
        """审批 Provider 的可外发形态：token/app_secret/callback_secret 只出掩码。"""
        out = {
            "type": p.type,
            "base_url": p.base_url,
            "project_id": p.project_id,
            "repo": p.repo,
            "app_id": p.app_id,
            "approval_code": p.approval_code,
            "app_key": p.app_key,
            "process_code": p.process_code,
            "originator_user_id": p.originator_user_id,
            "dept_id": p.dept_id,
            "form_widget_id": p.form_widget_id,
            "form_component_values": [dict(v) for v in p.form_component_values],
            "verify_tls": p.verify_tls,
            "timeout_seconds": p.timeout_seconds,
        }
        for field in ("token", "callback_secret", "app_secret"):
            value = str(getattr(p, field) or "")
            out[f"{field}_masked"] = mask_secret(value)
            out[f"{field}_configured"] = bool(value)
        return out

    @staticmethod
    def _project_llm_public(llm: dict | None) -> dict | None:
        """项目专属模型绑定的可外发形态：api_key 只出掩码与「已配置」标记（H2 同规则）。"""
        if not llm:
            return None
        out = {k: v for k, v in llm.items() if k != "api_key"}
        key = str(llm.get("api_key") or "")
        ref = str(llm.get("api_key_ref") or "")
        out["api_key_masked"] = mask_secret(key) if key else ("••••••••" if ref else "")
        out["api_key_configured"] = bool(key or ref)
        return out

    def _project_review_public(self, p: ProjectConfig) -> dict:
        """项目审查门的生效状态块（看板项目卡片/设置页展示用）。

        enabled_effective：项目覆盖后的开关；model_configured/effective_model：
        两级解析后的审查模型（api_key 只出掩码）；effective_max_rounds：两级
        解析后的返工上限；warning：互斥冲突提示（运行时守卫同源判定）。
        """
        cfg = self.config.review
        eff_llm = resolve_review_llm(cfg, p.review_llm,
                                     context=f"项目 {p.name} 的 review_llm")
        # 互斥冲突提示（与保存/加载校验同源判定）：项目级之外还含小组各启用
        # 成员的生效模型——成员撞名时该成员审查被运行期守卫跳过，这里须亮出来
        warning = "\n".join(iter_project_review_conflicts(
            self.config.llm, cfg, self.config.agent_profiles, self.config.tools, p))
        return {
            "enabled_effective": review_enabled_for(cfg, p),
            "model_configured": eff_llm is not None,
            "effective_model": eff_llm.model if eff_llm else "",
            "api_key_masked": mask_secret(str(eff_llm.api_key)) if eff_llm else "",
            "effective_max_rounds": resolve_review_rounds(cfg, p),
            "warning": warning,
        }

    @staticmethod
    def _repo_public(repo: dict | None) -> dict | None:
        """项目仓库绑定的可外发形态：token/密码只出掩码与「已配置」标记（H2 同规则）。"""
        if not repo:
            return None
        out = {k: v for k, v in repo.items() if k not in ("token", "password")}
        out["token_masked"] = mask_secret(str(repo.get("token") or ""))
        # token_ref 是 SecretStore 引用（非密钥），可外发供前端回传；已迁移时也视为已配置
        out["token_configured"] = bool(repo.get("token") or repo.get("token_ref"))
        out["password_masked"] = mask_secret(str(repo.get("password") or ""))
        out["password_configured"] = bool(repo.get("password"))
        return out

    def _task_sources_public(self, project: ProjectConfig, name: str) -> list[dict]:
        """项目任务源的可外发形态：剥离 credential_ref，只出「已配置凭据」标记与同步状态。"""
        out: list[dict] = []
        for src in (getattr(project, "task_sources", None) or []):
            item = {k: v for k, v in src.items() if k != "credential_ref"}
            item["credential_configured"] = bool(src.get("credential_ref"))
            item["sync"] = dict(self.scheduler.task_source_status.get(
                (name, str(src.get("id") or ""))) or {})
            out.append(item)
        return out

    @classmethod
    def _profile_public(cls, prof: AgentProfileConfig) -> dict:
        """全局 Agent 角色预设的可外发形态（api_key 脱敏）。"""
        return {
            "id": prof.id,
            "name": prof.name,
            "role": prof.role,
            "description": prof.description,
            "llm": cls._project_llm_public(prof.llm),
            "tools": prof.tools or None,
            "max_turns": prof.max_turns,
            "produces_code": prof.produces_code,
            "allow_test_scripts": prof.allow_test_scripts,
            "extra_prompt": prof.extra_prompt,
        }

    @classmethod
    def _team_public(cls, team: ProjectTeamConfig | None) -> dict | None:
        """项目小组编排的可外发形态（成员 api_key 脱敏）。"""
        if team is None:
            return None
        return {
            "enabled": team.enabled,
            "execution_mode": team.execution_mode,
            "max_qa_rounds": team.max_qa_rounds,
            "max_split_depth": team.max_split_depth,
            "chain_within_cycle": team.chain_within_cycle,
            "max_chain_steps_per_cycle": team.max_chain_steps_per_cycle,
            "fallback_role": team.fallback_role,
            "members": [
                {
                    "id": m.id,
                    "profile": m.profile,
                    "enabled": m.enabled,
                    "name": m.name,
                    "role": m.role,
                    "description": m.description,
                    "llm": cls._project_llm_public(m.llm),
                    "tools": m.tools or None,
                    "max_turns": m.max_turns,
                    "produces_code": m.produces_code,
                    "allow_test_scripts": m.allow_test_scripts,
                    "extra_prompt": m.extra_prompt,
                    # 成员级执行器覆盖：空串=继承项目；external 需引用顶层 harnesses
                    "runner": m.runner,
                    "harness": m.harness,
                }
                for m in team.members
            ],
        }

    def _team_members_effective(self, p: ProjectConfig) -> list[dict]:
        """项目小组已启用成员的生效摘要列表（供看板展示角色徽标与实际模型）。"""
        if not p.team or not p.team.enabled:
            return []
        resolved = resolve_project_team_members(
            p, self.config.agent_profiles, self.config.llm, self.config.tools
        )
        return [
            {
                "id": m["id"],
                "role": m["role"],
                "name": m["name"],
                "icon": m["icon"],
                "description": m["description"],
                "model": m["llm"].model,
                "provider": m["llm"].provider,
                "produces_code": m["produces_code"],
                "allow_test_scripts": m["allow_test_scripts"],
                "max_turns": m["max_turns"],
                # 生效执行器（成员覆盖 → 项目 → 只读角色强制 builtin 的最终结果）
                "runner": m.get("runner", ""),
                "harness": m.get("harness", ""),
            }
            for m in resolved.values()
        ]

    @staticmethod
    def _task_dict(t: Task, dep_info: dict | None = None) -> dict:
        out = {
            "id": t.id, "title": t.title, "priority": t.priority,
            "rank": t.rank, "status": t.status, "labels": t.labels,
            "assignee": t.assignee, "error": t.error,
            "file": str(t.path),
            "description": t.description[:2000],
            # 看板拖拽排序的手动序号；null = 未手动排过（显示回退状态→优先级）
            "order": t.order,
            # 审查门状态：任务卡片「待审查」徽标 + 审查轮数
            "review_pending": t.review_pending,
            "review_round": t.review_round,
            # 受阻原因：budget_exceeded / stale_lease
            "block_reason": t.block_reason,
            # 受阻原因全文：Agent 给出的完整说明，看板卡片直接展示
            "block_notes": t.block_notes,
            # 项目小组协同与 DAG 依赖字段
            "depends_on": list(t.depends_on),
            "parent_id": t.parent_id,
            "split_depth": t.split_depth,
            "qa_round": t.qa_round,
            "created_by": t.created_by,
            "created_at": t.created_at,
            "finished_at": t.finished_at,
            "manual_revision_minutes": t.manual_revision_minutes,
            # 执行前人工审批标注：true 必等 / false 必不等 / null 跟随全局开关
            "requires_human_approval": t.requires_human_approval,
        }
        if dep_info is not None:
            out["dep_state"] = dep_info["dep_state"]
            out["blocking_deps"] = dep_info["blocking_deps"]
            out["dep_done_count"] = dep_info["done_count"]
            out["dep_total_count"] = dep_info["total_deps"]
        else:
            out["dep_state"] = "ready"
            out["blocking_deps"] = []
            out["dep_done_count"] = len(t.depends_on)
            out["dep_total_count"] = len(t.depends_on)
        return out

    # ---- 操作 ----

    def trigger_scan(self) -> dict:
        """后台线程触发一轮扫描，立即返回。"""
        if self.scheduler.is_running:
            return {"ok": False, "message": "上一轮扫描尚未结束"}
        threading.Thread(target=self.scheduler.run_cycle,
                         name="manual-scan", daemon=True).start()
        return {"ok": True, "message": "已触发一轮扫描"}

    def _task_path(self, project: str, task_id: str) -> Path:
        return _svc_task_path(self.agents, project, task_id)

    def create_or_update_task(self, data: dict) -> dict:
        """创建/更新任务文件（业务实现在 task_service，校验优先级与消息逐字不变）。"""
        return _svc_create_or_update_task(self.agents, data)

    def batch_create_tasks(self, data: dict) -> dict:
        """批量添加任务（任务源 M1）：逐行解析、去重、可选 dry_run。"""
        from .task_batch import batch_create
        return batch_create(self.agents, data)

    def import_markdown_tasks(self, data: dict) -> dict:
        """导入一个或多个 Markdown 文档为任务（标题/正文自动识别）。"""
        from .task_batch import import_markdown
        return import_markdown(self.agents, data)

    def _next_task_order(self, project: str) -> int:
        """新建任务的手动序号：项目内已有 order 的最大值 +1（无则 1）。"""
        return _svc_next_task_order(self.agents, project)

    def reorder_tasks(self, data: dict) -> dict:
        """看板拖拽排序落盘（业务实现在 task_service）。"""
        return _svc_reorder_tasks(self.agents, data)

    def _auto_task_id(self, project: str, priority: str, title: str) -> str:
        """从优先级 + 标题生成唯一任务 ID：P2-修复登录超时 / P1-fix-login。"""
        return _svc_auto_task_id(self.agents, project, priority, title)

    def set_task_status(self, data: dict) -> dict:
        return _svc_set_task_status(self.agents, data)

    def delete_task(self, data: dict) -> dict:
        return _svc_delete_task(self.agents, data)

    def delete_tasks_batch(self, data: dict) -> dict:
        """批量删除任务（业务实现在 task_service）。"""
        return _svc_delete_tasks_batch(self.agents, data)

    def clear_tasks(self, data: dict) -> dict:
        """一键清空项目任务（业务实现在 task_service）。"""
        return _svc_clear_tasks(self.agents, data)

    def get_task(self, params: dict) -> dict:
        """读取单个任务的完整内容（业务实现在 task_service）。"""
        return _svc_get_task(self.agents, params)

    # ---- 运行台账（V1-R1）：只读回放 ----

    def list_runs(self, params: dict) -> dict:
        """run 列表（摘要）。project 缺省 = 全部项目；agent 为名称子串过滤。"""
        project = str(params.get("project") or "").strip()
        task_id = str(params.get("task_id") or "").strip()
        agent = str(params.get("agent") or "").strip()
        try:
            limit = int(params.get("limit") or 50)
        except (TypeError, ValueError):
            limit = 50
        runs = get_run_store().list_runs(project or None, task_id, limit, agent)
        return {"ok": True, "runs": runs}

    def usage_role_entries(self, params: dict) -> dict:
        """某角色的用量明细（看板角色行展开用）：与 summary 的角色聚合同源同口径。

        不能复用 /api/runs：runlog 台账的 role 只有 ''/pm/backend/...，没有
        review 这个值，按 review 过滤必然为空（历史 bug）。
        """
        role = str(params.get("role") or "").strip()
        if not role:
            raise ValueError("role 不能为空")
        try:
            limit = int(params.get("limit") or 30)
        except (TypeError, ValueError):
            limit = 30
        return {"ok": True, "role": role,
                "entries": get_usage_store().role_entries(role, limit)}

    def get_run(self, params: dict) -> dict:
        """单个 run 的 meta + 事件分页 + 工件清单。"""
        project = str(params.get("project") or "").strip()
        run_id = str(params.get("run_id") or "").strip()
        if not project or not run_id:
            raise ValueError("project 与 run_id 不能为空")
        try:
            offset = int(params.get("offset") or 0)
            limit = int(params.get("limit") or 2000)
        except (TypeError, ValueError):
            offset, limit = 0, 2000
        out = get_run_store().load_run(
            project, run_id, offset=offset, limit=limit,
            agent=str(params.get("agent") or ""))
        return {"ok": True, **out}

    def run_artifact(self, params: dict) -> tuple[bytes, str]:
        project = str(params.get("project") or "").strip()
        run_id = str(params.get("run_id") or "").strip()
        name = str(params.get("name") or "").strip()
        if not project or not run_id or not name:
            raise ValueError("project / run_id / name 不能为空")
        return get_run_store().read_artifact(project, run_id, name)

    def runlog_migration_status(self) -> dict:
        return {"ok": True, "migration": get_run_store().migration_status()}

    def egress_status(self) -> dict:
        """出网白名单当前策略与运行计数（只读，不含密钥）。"""
        return {"ok": True, "egress": egress_snapshot()}

    def retry_runlog_migration(self) -> dict:
        try:
            state = get_run_store().retry_migration(background=True)
        except (ValueError, RuntimeError, OSError) as e:
            raise ValueError(str(e)) from e
        return {"ok": True, "migration": state}

    def resume_project(self, data: dict) -> dict:
        """人工恢复熔断暂停的项目（V1-R4）。"""
        name = str(data.get("project") or "").strip()
        if not name:
            raise ValueError("project 不能为空")
        if name not in self.agents:
            raise ValueError(f"项目不存在：{name}")
        st = get_resilience_store().resume(name, by="manual")
        log.warning("项目 %s 已由看板人工恢复熔断", name)
        return {"ok": True, "health": st}

    def audit_list(self, params: dict) -> dict:
        """写操作审计（V1-R5）：只读最近记录，支持 action/actor 过滤。"""
        try:
            limit = int(params.get("limit") or 200)
        except (TypeError, ValueError):
            limit = 200
        entries = get_audit_log().tail(
            limit=limit, action=str(params.get("action") or ""),
            actor=str(params.get("actor") or ""))
        return {"ok": True, "entries": entries}

    def make_dir(self, data: dict) -> dict:
        """在指定位置创建新文件夹（目录选择器「新建项目」流程用）。"""
        path = str(data.get("path", "")).strip().strip('"')
        if not path:
            raise ValueError("路径不能为空")
        p = Path(path)
        if p.parent == p or not p.parent.is_dir():
            raise ValueError(f"父目录不存在：{p.parent}")
        name = p.name
        if not name or re.search(r'[\\/:*?"<>|]', name):
            raise ValueError(f"文件夹名不合法：{name!r}（不能包含 \\/:*?\"<>|）")
        try:
            p.mkdir(parents=False, exist_ok=False)
        except FileExistsError:
            raise ValueError(f"文件夹已存在：{path}")  # noqa: B904 — 消息直出，链路无需保留
        except OSError as e:
            raise ValueError(f"创建失败：{e}")  # noqa: B904 — 消息直出，链路无需保留
        log.info("Web 创建目录 %s", p)
        return {"ok": True, "path": str(p)}

    @staticmethod
    def _clean_tier_capability(raw: object) -> dict | None:
        if not isinstance(raw, dict):
            return None
        values = raw.get("values")
        if not isinstance(values, list):
            values = []
        vals: list[str] = []
        seen: set[str] = set()
        for item in values[:64]:
            text = str(item or "").strip().lower()
            if text and text not in seen:
                seen.add(text)
                vals.append(text)
        supported = bool(raw.get("supported")) and bool(vals)
        return {
            "supported": supported,
            "param": str(raw.get("param") or "").strip(),
            "values": vals if supported else [],
            "needs_thinking": bool(raw.get("needs_thinking")),
            "source": str(raw.get("source") or "").strip(),
        }

    def _load_model_caps(self) -> dict[str, dict]:
        try:
            raw = json.loads(self._model_caps_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        out: dict[str, dict] = {}
        for key, value in raw.items():
            cap = self._clean_tier_capability(value)
            if cap is not None:
                out[str(key)] = cap
        return out

    def _save_model_caps(self) -> None:
        try:
            self._model_caps_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._model_caps_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._model_caps, ensure_ascii=False),
                           encoding="utf-8")
            os.replace(tmp, self._model_caps_path)
        except OSError as e:
            log.warning("模型档位能力缓存写入失败（忽略）：%s", e)

    def _remember_model_caps(self, provider: str, base_url: str,
                             models: list[dict]) -> None:
        from .model_tiers import capability_key
        for m in models:
            mid = str(m.get("id") or "").strip()
            if not mid:
                continue
            cap = self._clean_tier_capability(m.get("tier"))
            if cap is None:
                cap = {"supported": False, "param": "", "values": [],
                       "needs_thinking": False, "source": ""}
            key = capability_key(provider, base_url, mid)
            self._model_caps.pop(key, None)
            self._model_caps[key] = cap
        while len(self._model_caps) > 5000:
            self._model_caps.pop(next(iter(self._model_caps)), None)
        self._save_model_caps()

    def _configured_model_caps(self) -> dict[str, dict]:
        """当前配置实际引用到的模型 → 厂商回报的档位能力（state 只带这些）。"""
        try:
            from .config import (
                resolve_llm,
                resolve_review_llm,
                resolve_project_team_members,
            )
            from .model_tiers import capability_key
            llms: list[object] = [self.config.llm]
            if self.config.review.llm is not None:
                llms.append(self.config.review.llm)
            for prof in self.config.agent_profiles.values():
                if prof.llm:
                    try:
                        llms.append(resolve_llm(
                            self.config.llm, prof.llm,
                            context=f"预设 {prof.id} 的 llm"))
                    except Exception:  # noqa: BLE001 — 单条异常不影响状态输出
                        pass
            for proj in self.config.projects:
                if proj.llm:
                    try:
                        llms.append(resolve_llm(
                            self.config.llm, proj.llm,
                            context=f"项目 {proj.name} 的 llm"))
                    except Exception:  # noqa: BLE001
                        pass
                if proj.review_llm:
                    try:
                        resolved_review = resolve_review_llm(
                            self.config.review, proj.review_llm,
                            context=f"项目 {proj.name} 的 review_llm")
                        if resolved_review is not None:
                            llms.append(resolved_review)
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    team = resolve_project_team_members(
                        proj, self.config.agent_profiles,
                        self.config.llm, self.config.tools)
                    for member in team.values():
                        llms.append(member.get("llm"))
                except Exception:  # noqa: BLE001
                    pass
            out: dict[str, dict] = {}
            for llm in llms:
                if llm is None:
                    continue
                key = capability_key(
                    getattr(llm, "provider", ""),
                    getattr(llm, "base_url", ""),
                    getattr(llm, "model", ""))
                cap = self._model_caps.get(key)
                if cap is not None:
                    out[key] = cap
            return out
        except Exception:  # noqa: BLE001 — 状态输出旁路
            return {}

    def fetch_models(self, data: dict) -> dict:
        """拉取大模型服务的模型列表（请求体缺省时回退到已保存的接入配置）。"""
        llm = self.config.llm
        provider = str(data.get("provider") or llm.provider).strip().lower()
        base_url = str(data.get("base_url") or llm.base_url).strip()
        api_key = str(data.get("api_key") or llm.api_key).strip()
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("API 地址必须以 http(s):// 开头")
        try:
            models = list_models(provider, base_url, api_key, llm.timeout_seconds)
        except LLMError as e:
            return {"ok": False, "message": str(e)}
        if not models:
            return {"ok": False, "message": "服务返回了空模型列表，请检查 API 地址与密钥"}
        # OpenAI 兼容服务通常不带窗口元数据，用内置规格表补全（未命中保持 None）
        from .llm import model_spec

        for m in models:
            if m["context_window"] is None or m["max_output_tokens"] is None:
                spec = model_spec(m["id"])
                if spec:
                    m["context_window"] = m["context_window"] or spec[0]
                    m["max_output_tokens"] = m["max_output_tokens"] or spec[1]
        # 缓存模型规格：保存配置时按模型上报值钳制/校验 max_tokens 与上下文窗口
        for m in models:
            if m["context_window"] is not None or m["max_output_tokens"] is not None:
                self._model_meta[str(m["id"])] = m
        # 缓存厂商回报的档位能力（仅这份列表里的模型会显示档位选择）
        self._remember_model_caps(provider, base_url, models)
        return {"ok": True, "models": models}

    def test_model(self, data: dict) -> dict:
        """测试大模型连通性（看板「测试连接」按钮）：一条极短对话验证网络/密钥/模型名。

        请求体缺省字段回退到已存配置（与 fetch_models 同模式），看板可用表单
        草稿值在保存前先行测试。
        """
        llm = self.config.llm
        provider = str(data.get("provider") or llm.provider).strip().lower()
        base_url = str(data.get("base_url") or llm.base_url).strip()
        api_key = str(data.get("api_key") or llm.api_key).strip()
        model = str(data.get("model") or llm.model).strip()
        if provider not in ("openai", "anthropic"):
            raise ValueError(f"provider 不合法：{provider}（openai / anthropic）")
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("API 地址必须以 http(s):// 开头")
        if not model:
            raise ValueError("model 不能为空")
        try:
            r = test_connection(provider, base_url, api_key, model, llm.timeout_seconds)
        except LLMError as e:
            return {"ok": False, "message": str(e)}
        reply = r["reply"]
        message = f"连接成功（{r['elapsed_seconds']}s）"
        if reply:
            message += f" · 模型回复：{reply}"
        else:
            message += " · 模型未返回正文（推理模型常见，连接本身正常）"
        log.info("Web 测试模型连通：model=%s %.1fs ok", model, r["elapsed_seconds"])
        return {"ok": True, "reply": reply,
                "elapsed_seconds": r["elapsed_seconds"], "message": message}

    def generate_commit_message(self, data: dict) -> dict:
        """人工把关提交页「AI 生成」：按项目生效模型读工作区 diff 生成提交说明。

        diff 来源与审查/台账一致（executor._workspace_diff：主仓库 + 嵌套子仓库），
        单轮无工具请求；模型取项目级 llm 覆盖（与任务执行同模型），请求失败返回
        ok:false + 原因（不打断页面）。exclude 与提交接口同格式（按仓库分组的
        排除项），传入时生成上下文跳过这些文件，避免把不提交的临时产物写进说明。
        """
        from .config import resolve_llm
        from .llm import LLMError, generate_commit_message

        name = str(data.get("name") or data.get("project") or "").strip()
        agent = self.agents.get(name)
        if agent is None:
            raise ValueError(f"未知项目：{name}")
        # 项目生效模型：项目级覆盖 > 全局（与任务执行一致）
        cfg = resolve_llm(self.config.llm, agent.project.llm, context="llm")
        exclude_raw = data.get("exclude")
        exclude = (exclude_raw if isinstance(exclude_raw, (dict, list, tuple, set))
                   else None)
        diff = (agent.executor._workspace_diff(exclude=exclude)
                if agent.executor.is_git_repo else "")
        if not diff.strip():
            return {"ok": False,
                    "message": "当前没有可分析的改动（工作区干净），无法生成提交说明"}
        try:
            gen_kwargs: dict = {
                "enable_thinking": cfg.enable_thinking,
                "max_tokens": cfg.max_tokens or 4096,
            }
            if cfg.reasoning_effort:
                gen_kwargs["reasoning_effort"] = cfg.reasoning_effort
            r = generate_commit_message(cfg.provider, cfg.base_url, cfg.api_key,
                                        cfg.model, diff, cfg.timeout_seconds,
                                        **gen_kwargs)
        except LLMError as e:
            log.warning("AI 生成提交说明失败（%s）：%s", name, e)
            return {"ok": False, "message": str(e)}
        log.info("Web AI 生成提交说明（%s）：%.1fs model=%s", name,
                 r["elapsed_seconds"], cfg.model)
        return {"ok": True, "message": r["message"],
                "elapsed_seconds": r["elapsed_seconds"]}

    def test_browser_api(self, data: dict) -> dict:
        """测试 Chrome / Edge 浏览器连通性与版本探测。"""
        engine = str(data.get("browser") or self.config.local_debug.browser or "auto").strip().lower()
        custom_path = str(data.get("browser_executable") or self.config.local_debug.browser_executable or "").strip()
        import httpx

        from .browser.discover import find_browser, launch_browser, terminate_browser
        try:
            exe_path, found_engine = find_browser(engine, custom_path)
            proc, port, ws_url, profile_dir = launch_browser(exe_path, headless=True)
            version_info = "未知版本"
            try:
                resp = httpx.get(f"http://127.0.0.1:{port}/json/version", timeout=3.0)
                if resp.status_code == 200:
                    v_data = resp.json()
                    version_info = v_data.get("Browser", v_data.get("product", "未知版本"))
            except Exception:
                pass
            finally:
                terminate_browser(proc, ws_url=ws_url, profile_dir=profile_dir)
            return {
                "ok": True,
                "engine": found_engine,
                "path": exe_path,
                "version": version_info,
                "message": f"探测成功：{found_engine} ({version_info})",
            }
        except Exception as e:
            return {"ok": False, "error": str(e), "message": f"浏览器探测失败：{e}"}

    # ---- 项目管理 ----

    @staticmethod
    def _safe_project_name(name: str) -> str:
        name = str(name).strip()
        if not _NAME_RE.fullmatch(name):
            raise ValueError(f"项目名不合法：{name!r}（字母数字/下划线/连字符，且不以符号开头）")
        return name

    def browse_dir(self, data: dict) -> dict:
        """列出指定目录的子目录与文件，供前端逐级选择本地路径/文件。

        dirs 恒返回（目录选择器用）；files 仅在选择文件模式时有意义，
        由前端按需展示。两者合计上限 300 项。
        """
        raw = str(data.get("path", "")).strip()
        p = Path(raw).resolve() if raw else None

        if p is None or not p.is_dir():
            # 根入口：跨平台清单见 _browse_root_entries
            return {"ok": True, "path": "", "parent": None,
                    "dirs": _browse_root_entries(os.name, str(Path.home())),
                    "files": []}

        dirs, files = [], []
        try:
            for child in sorted(p.iterdir(), key=lambda x: x.name.lower()):
                if child.is_dir():
                    if child.name not in _DIR_IGNORE and not child.name.startswith("$"):
                        dirs.append(str(child))
                else:
                    files.append(str(child))
                if len(dirs) + len(files) >= 300:
                    break
        except PermissionError:
            return {"ok": True, "path": str(p), "parent": None, "dirs": [],
                    "files": [], "note": "无权限读取该目录"}
        # 盘符根（pathlib 里 p.parent == p）的上一级是「盘符列表」根入口（path=""），
        # 返回 "" 而非 None——None 会让前端把「上一级」按钮禁掉，用户回不到盘符列表
        parent = "" if p.parent == p else str(p.parent)
        return {"ok": True, "path": str(p), "parent": parent, "dirs": dirs, "files": files}

    def probe_project_api(self, data: dict) -> dict:
        """静态探测目录的技术栈与常用命令（新建项目对话框自动预填用）。"""
        raw = str(data.get("path", "")).strip()
        p = Path(raw).expanduser() if raw else None
        if p is None or not p.is_dir():
            raise ValueError(f"目录不存在：{raw}")
        from .probe import probe_project
        return {"ok": True, **probe_project(p)}

    def _project_payload(self, data: dict, original_name: str | None = None) -> ProjectConfig:
        name = self._safe_project_name(data.get("name", original_name or ""))
        path = Path(str(data.get("path", "")).strip()).expanduser()
        if not path.is_absolute():
            raise ValueError("项目路径必须是绝对路径")
        if not path.is_dir():
            raise ValueError(f"目录不存在：{path}")
        tasks_dir = str(data.get("tasks_dir") or "tasks").strip().replace("\\", "/")
        guide_file = str(data.get("guide_file") or "AGENT.md").strip()
        max_tasks = int(data.get("max_tasks_per_cycle") or 1)
        # 不能用 `or 40` 兜底：0 是非法值该报错，且 -1 是合法语义不能被吞
        raw_turns = data.get("max_agent_turns")
        max_turns = 40 if raw_turns is None else int(raw_turns)
        if not (1 <= max_tasks <= 50):
            raise ValueError("每轮任务数应为 1~50")
        # -1 = 不设轮数上限（由强制停止/finish/审批兜底）
        if max_turns != -1 and not (5 <= max_turns <= 200):
            raise ValueError("工具循环轮数应为 5~200，或 -1 表示不设上限")
        cmds = data.get("allowed_commands")
        allowed = [str(c).strip() for c in cmds if str(c).strip()] if isinstance(cmds, list) else None
        branch = str(data.get("allowed_branch") or "").strip() or None
        # 编辑现有项目时取原配置：密钥类字段的「三态」合并需要它（H2 脱敏配套）
        existing = (next((p for p in self.config.projects if p.name == original_name), None)
                    if original_name else None)
        premerge_enabled = data.get("premerge_test_enabled", existing.premerge_test_enabled if existing else False)
        if not isinstance(premerge_enabled, bool):
            raise ValueError("premerge_test_enabled 必须是布尔值")
        premerge_command = data.get("premerge_test_command", existing.premerge_test_command if existing else None)
        if premerge_command is not None and (
            not isinstance(premerge_command, list) or not premerge_command
            or any(not isinstance(arg, str) or not arg.strip() or "\x00" in arg
                   for arg in premerge_command)
        ):
            raise ValueError("premerge_test_command 必须是非空字符串 argv 列表")
        if premerge_enabled and not premerge_command:
            raise ValueError("启用合入前重测必须填写测试命令")
        # 项目专属模型绑定：字典则清洗+校验（值非法立刻报错），显式 null 或全空=清除绑定。
        # api_key 三态：键缺失=保持原值（看板只拿到掩码，未输入就不带键）；带键
        # （含空串）=按新值处理，空串即清除绑定回「继承全局」
        llm_raw = data.get("llm")
        if llm_raw is not None and not isinstance(llm_raw, dict):
            raise ValueError("llm 绑定必须是键值对字典或 null")
        llm = None
        if isinstance(llm_raw, dict):
            llm_data = prepare_llm_mapping(
                dict(llm_raw), make_ref("project", name, "llm"),
                fallback=existing.llm if existing is not None else None,
                store=get_secret_store())
            llm = normalize_llm_override(llm_data) or None
            if llm:
                resolve_llm(self.config.llm, llm, context=f"项目 {name} 的 llm")
        # 远程仓库绑定（Issues 导入用）：null/空=清除；平台由 URL 识别或显式 provider。
        # token/password 同三态：键缺失=保持原值；带键（含空串）=新值/清除
        repo_raw = data.get("repo")
        if repo_raw is not None and not isinstance(repo_raw, dict):
            raise ValueError("repo 绑定必须是键值对字典或 null")
        repo = None
        if isinstance(repo_raw, dict) and repo_raw:
            repo_data = dict(repo_raw)
            if existing is not None and existing.repo:
                for key in ("token", "password"):
                    if key not in repo_data and existing.repo.get(key):
                        repo_data[key] = existing.repo[key]
                # 已迁入 SecretStore 的 token 引用：前端未回传时沿用，避免保存即丢凭据
                if "token_ref" not in repo_data and existing.repo.get("token_ref"):
                    repo_data["token_ref"] = existing.repo["token_ref"]
            try:
                repo = normalize_repo(repo_data, context=f"项目 {name} 的 repo")
            except IssueError as e:
                raise ValueError(str(e)) from e
        # 第三方任务源：凭据明文只进 SecretStore，config 留 credential_ref；
        # 前端未回传凭据/引用时沿用已保存的引用（键缺失=保持原值）
        sources_raw = data.get("task_sources")
        sources: list[dict[str, Any]] | None = None
        if sources_raw is not None:
            if not isinstance(sources_raw, list):
                raise ValueError("task_sources 必须是列表")
            existing_sources = {str(s.get("id") or ""): s for s in
                                ((existing.task_sources if existing else None) or [])}
            prepared: list[Any] = []
            for idx, item in enumerate(sources_raw, 1):
                if not isinstance(item, dict):
                    raise ValueError(f"task_sources[{idx}] 必须是键值对字典")
                src = dict(item)
                sid = str(src.get("id") or "").strip()
                credential = str(src.pop("credential", "") or "").strip()
                prev_ref = str(existing_sources.get(sid, {}).get("credential_ref") or "")
                if credential:
                    store = get_secret_store()
                    if store is None:
                        raise ValueError("凭据库未初始化，无法保存任务源凭据")
                    ref = make_ref("project", name, "task_source", sid)
                    store.set(ref, credential)
                    src["credential_ref"] = ref
                else:
                    raw_ref = str(src.get("credential_ref") or "").strip()
                    # credential_ref 只能由系统生成：调用方只能提交明文 credential 或留空
                    # 沿用已存引用；拒绝手填/指向别处秘密的 secret:// 引用（防借引用外带）
                    if raw_ref and raw_ref != prev_ref:
                        raise ValueError(
                            f"任务来源 {sid} 的 credential_ref 只能由系统生成（请改用 credential 提交明文凭据）")
                    if prev_ref:
                        src["credential_ref"] = prev_ref
                    else:
                        src.pop("credential_ref", None)
                prepared.append(src)
            try:
                sources = normalize_task_sources(prepared,
                                                context=f"项目 {name} 的 task_sources")
            except SourceError as e:
                raise ValueError(str(e)) from e
        # 项目级工具开关覆盖：字典则校验（未知工具名/禁 finish/非 bool 立刻报错），
        # 显式 null 或空字典=清除覆盖（跟随全局）
        tools_raw = data.get("tools")
        if tools_raw is not None and not isinstance(tools_raw, dict):
            raise ValueError("tools 覆盖必须是「工具名: true/false」字典或 null")
        tools = validate_tools_map(tools_raw, context=f"项目 {name} 的 tools") or None
        # 项目级访问权限模式覆盖：合法枚举或 null/缺失（跟随全局）
        perm_raw = data.get("permission_mode")
        perm = (validate_permission_mode(perm_raw,
                                         context=f"项目 {name} 的 permission_mode")
                if perm_raw else None)
        # 项目级审查配置：开关（三态 null=跟随全局）、模型绑定（部分覆盖全局
        # review.llm；api_key 三态同 llm）、返工次数（null=跟随全局，1~10）
        review_enabled_raw = data.get("review_enabled")
        if review_enabled_raw is not None and not isinstance(review_enabled_raw, bool):
            raise ValueError("review_enabled 必须是布尔值或 null（跟随全局）")
        review_llm_raw = data.get("review_llm")
        if review_llm_raw is not None and not isinstance(review_llm_raw, dict):
            raise ValueError("review_llm 绑定必须是键值对字典或 null")
        review_llm = None
        if isinstance(review_llm_raw, dict):
            review_llm_data = prepare_llm_mapping(
                dict(review_llm_raw), make_ref("project", name, "review"),
                fallback=existing.review_llm if existing is not None else None,
                store=get_secret_store())
            review_llm = normalize_review_llm(review_llm_data) or None
            if review_llm:
                # 显式 null/全空=清除绑定（回继承全局），同 llm 绑定语义
                resolve_review_llm(self.config.review, review_llm,
                                   context=f"项目 {name} 的 review_llm")
        review_rounds_raw = data.get("review_max_rounds")
        review_rounds = None
        if review_rounds_raw is not None:
            try:
                review_rounds = int(review_rounds_raw)
            except (TypeError, ValueError) as e:
                raise ValueError(f"review_max_rounds 必须是整数：{e}") from e
            if not (review_rounds == -1 or 1 <= review_rounds <= 10):
                raise ValueError(f"review_max_rounds 应为 -1（不设上限）或 1~10（当前：{review_rounds}）")
        debug_hosts_raw = data.get("debug_allowed_hosts")
        debug_hosts = (
            validate_allowed_hosts(debug_hosts_raw, context=f"项目 {name} 的 debug_allowed_hosts")
            if debug_hosts_raw is not None else None
        )
        cam_raw = data.get("commit_and_merge")
        commit_and_merge = bool(cam_raw) if cam_raw is not None else None
        # 提交身份覆盖：null/缺失 = 继承全局；非空串 = 覆盖
        git_author_name = (str(data.get("git_author_name")).strip()
                           if data.get("git_author_name") is not None else None)
        git_author_email = (str(data.get("git_author_email")).strip()
                            if data.get("git_author_email") is not None else None)

        # 项目小组编排：null / 缺失 = 沿用单兵模式；成员 llm.api_key 三态同其它密钥字段
        # （键缺失=保持原值；带键含空串=新值/清除）
        team = None
        if "team" in data and data.get("team") is not None:
            team_raw = data.get("team")
            if not isinstance(team_raw, dict):
                raise ValueError("team 配置必须是字典或 null")
            team_data = dict(team_raw)
            members_in = team_data.get("members") or []
            if not isinstance(members_in, list):
                raise ValueError("team.members 必须是列表")
            old_members = {m.id: m for m in (existing.team.members if existing and existing.team else [])}
            merged_members = []
            for m in members_in:
                if not isinstance(m, dict):
                    raise ValueError("team.members 每项必须是字典")
                m2 = dict(m)
                old = old_members.get(str(m2.get("id") or "").strip())
                # 成员级执行器：未携带该键的旧调用方保持原值（显式 ""=清除并继承项目）
                if old is not None:
                    m2.setdefault("runner", old.runner)
                    m2.setdefault("harness", old.harness)
                    if old.produces_code is not None:
                        m2.setdefault("produces_code", old.produces_code)
                m_llm = m2.get("llm")
                if isinstance(m_llm, dict):
                    mid = str(m2.get("id") or "").strip()
                    m2["llm"] = prepare_llm_mapping(
                        dict(m_llm), make_ref("project", name, "member", mid, "llm"),
                        fallback=old.llm if old is not None else None,
                        store=get_secret_store())
                merged_members.append(m2)
            team_data["members"] = merged_members
            team = validate_project_team(
                team_data, self.config.agent_profiles, self.config.llm,
                context=f"项目 {name} 的 team",
                harnesses=self.config.harnesses)
        elif existing is not None and "team" not in data:
            # 兼容未携带 team 键的旧调用方（如 toggleProject 回传遗漏）：保持原值不清空
            team = existing.team

        # 合入前 CI 门禁 / 确定性质量门：缺键=保持原值（兼容旧调用方）；显式 null=清除
        if "ci" in data:
            ci_allowed = (allowed if allowed is not None else
                          resolve_commands(self.config.commands,
                                           ProjectConfig(name=name, path=path)))
            ci = validate_project_ci(data.get("ci"), context=f"项目 {name} 的 ci",
                                     allowed_commands=ci_allowed)
        else:
            ci = existing.ci if existing is not None else None
        if "quality_gate" in data:
            quality = validate_project_quality(data.get("quality_gate"),
                                               context=f"项目 {name} 的 quality_gate")
        else:
            quality = existing.quality_gate if existing is not None else None
        if "code_graph" in data:
            code_graph = validate_code_graph_override(
                data.get("code_graph"), context=f"项目 {name} 的 code_graph")
        else:
            code_graph = existing.code_graph if existing is not None else None
        if "replan" in data:
            replan = validate_replan_override(
                data.get("replan"), context=f"项目 {name} 的 replan")
        else:
            replan = existing.replan if existing is not None else None
        # 外部知识引用：缺键=保持原值（兼容旧调用方）；显式 null/[]=清空
        if "knowledge_refs" in data:
            knowledge_refs = normalize_knowledge_refs(
                data.get("knowledge_refs"), context=f"项目 {name} 的 knowledge_refs")
        else:
            knowledge_refs = existing.knowledge_refs if existing is not None else None

        # 编码执行器：缺键=保持原值（兼容未携带 runner 的旧调用方）
        if "runner" in data:
            runner = str(data.get("runner") or "builtin").strip().lower()
        else:
            runner = existing.runner if existing is not None else "builtin"
        if runner not in ("builtin", "external"):
            raise ValueError(f"项目 {name} 的 runner 只能是 builtin / external")
        if "harness" in data:
            harness = str(data.get("harness") or "").strip()
        else:
            harness = existing.harness if existing is not None else ""
        if runner == "external":
            if not harness:
                raise ValueError(f"项目 {name} 选择 external runner 时必须配置 harness")
            if harness not in self.config.harnesses:
                raise ValueError(f"项目 {name} 的 harness 引用了不存在的注册项：{harness!r}")
        elif harness:
            raise ValueError(f"项目 {name} 的 harness 仅在 runner=external 时可用")

        draft = ProjectConfig(
            name=name, path=path, enabled=bool(data.get("enabled", True)),
            tasks_dir=tasks_dir, guide_file=guide_file,
            max_tasks_per_cycle=max_tasks, max_agent_turns=max_turns,
            allowed_commands=allowed, allowed_branch=branch, llm=llm, repo=repo,
            task_sources=sources,
            premerge_test_enabled=premerge_enabled,
            premerge_test_command=list(premerge_command) if premerge_command else None,
            ci=ci, quality_gate=quality,
            code_graph=code_graph, replan=replan,
            knowledge_refs=knowledge_refs,
            runner=runner, harness=harness,
            tools=tools, permission_mode=perm,
            review_enabled=review_enabled_raw,
            review_llm=review_llm,
            review_max_rounds=review_rounds,
            debug_allowed_hosts=debug_hosts,
            commit_and_merge=commit_and_merge,
            git_author_name=git_author_name or None,
            git_author_email=git_author_email or None,
            team=team,
        )
        if draft.premerge_test_enabled:
            from .tools_cmd import check_command_allowed
            allowed_cmd, reason = check_command_allowed(
                draft.premerge_test_command or [], resolve_commands(self.config.commands, draft))
            if not allowed_cmd:
                raise ValueError(f"合入前重测命令不允许：{reason}")
        # 审查模型互斥校验（R4）：配置了审查模型且开关生效时，与该项目生效
        # 任务模型同名即拒绝保存（400，前端红字提示同一文案）；含小组各启用
        # 成员的生效模型——成员撞名会让该成员审查在运行期被静默跳过
        conflicts = iter_project_review_conflicts(
            self.config.llm, self.config.review, self.config.agent_profiles,
            self.config.tools, draft)
        if conflicts:
            raise ValueError("\n".join(conflicts))
        return draft

    def _save_config(self, cfg: AppConfig) -> None:
        """把配置对象写回 config.yaml（序列化实现在 config.save_config，逐字不变）。"""
        save_config(cfg)

    def _apply_config(self, new_cfg: AppConfig) -> None:
        self.config = new_cfg
        from .llm import configure_runtime_timeout
        configure_runtime_timeout(new_cfg.llm.timeout_seconds)
        from .lsp import configure_lsp
        configure_lsp(new_cfg.lsp)
        # Windows 沙箱 ACL 台账目录（卸载清理跨重启依据）；windows_sandbox 依赖
        # ctypes.wintypes，仅 Windows 可导入，非 Windows 跳过
        try:
            from .windows_sandbox import configure_grants_dir
            configure_grants_dir(
                new_cfg.source_path.parent / "state" if new_cfg.source_path else None)
        except (ImportError, ValueError):
            pass
        # 镜像源运行时随配置重建（custom/disabled 可能变了；测速边车路径不变）
        self.mirror_runtime = mirror_runtime_for(new_cfg)
        # 技能库根目录随配置刷新（看板侧 agent 构建/技能列表共用）
        self.skills_dir = skills_lib.skills_base(new_cfg)
        # 任务结束提醒开关随配置刷新（看板保存后立即生效，无需重启）
        notify.configure(new_cfg.notify)
        # 外部告警规则/通道随配置刷新（发送线程按需启动）
        alerts.configure(new_cfg)
        masking.configure(new_cfg.masking)
        # 出网白名单随配置热生效（模型/Issue/镜像/更新源主机重新推导）
        init_egress(new_cfg)
        # 运行台账（V1-R1）：同目录只更新选项；改目录则后台迁移历史记录
        apply_runlog_config(new_cfg)
        # 预算硬闸：限额与单价表热生效
        configure_budget(new_cfg.budget)
        init_budget_store(new_cfg, force=True)
        # 熔断阈值热生效；状态文件位置不变
        configure_resilience(new_cfg.resilience)
        init_resilience_store(new_cfg, force=True)
        # 任务审批门：全局开关/超时策略热生效（与调度器 reload_config 同源配置）
        task_approval_mod.configure(new_cfg.task_approval)
        # agents 覆盖全部项目（含停用的，便于看板展示与编辑）；
        # 调度器只留启用的（reload_config 已按 enabled 过滤）
        self.agents = self._build_agents(new_cfg)

    def _build_agents(self, cfg: AppConfig) -> dict[str, ProjectAgent]:
        """按配置构建全部项目的 ProjectAgent 映射（__init__ 与 _apply_config 共用）。"""
        return {p.name: ProjectAgent(p, resolve_llm(cfg.llm, p.llm,
                                                    context=f"项目 {p.name} 的 llm"),
                                     skills_base=self.skills_dir,
                                     state_dir=claims_state_dir(cfg),
                                     tools=resolve_tools(cfg.tools, p.tools),
                                     permission_mode=resolve_permission_mode(cfg.permissions, p),
                                     permission_timeout_minutes=cfg.permissions.timeout_minutes,
                                     allowed_commands=resolve_commands(cfg.commands, p),
                                     extra_env=cfg.env.vars or None,
                                     mirror_runtime=self.mirror_runtime,
                                     path_autofix=cfg.env.path_autofix,
                                     review_cfg=cfg.review,
                                     local_debug=cfg.local_debug,
                                     commit_and_merge=resolve_commit_and_merge(cfg.git, p),
                                     git_author=resolve_git_author(cfg.git, p),
                                     risk_approval_cfg=cfg.risk_approval,
                                     approval_providers=cfg.approval_providers,
                                     approvers=cfg.approvers,
                                     operation_policy=cfg.operation_policy,
                                     exec_sandbox=cfg.exec_sandbox,
                                     transactional_sandbox=cfg.transactional_sandbox,
                                     code_graph=resolve_code_graph(cfg.code_graph, p),
                                     replan_cfg=resolve_replan(cfg.replan, p),
                                     harnesses=cfg.harnesses,
                                     agent_profiles=cfg.agent_profiles,
                                     global_tools=cfg.tools)
                for p in cfg.projects}

    def backup_config_now(self, data: dict) -> dict:
        """手动触发一次配置备份：创建归档并按 backup.target 推送（本地/远端）。"""
        import httpx
        from .backup import do_backup
        from .egress import EgressDenied
        from .storage import StorageError

        try:
            result = do_backup(self.config)
        except httpx.HTTPStatusError as e:
            raise ValueError(
                f"备份推送到目标失败：{_http_status_hint(e.response.status_code)}"
                f"（{e.response.url}）") from e
        except (httpx.HTTPError, StorageError, EgressDenied) as e:
            raise ValueError(f"备份推送到目标失败：{e}") from e
        return {"ok": True, **result}

    def archive_project_now(self, data: dict) -> dict:
        """手动触发一次项目归档：打包并推送。body: {project: 项目名}。"""
        import httpx
        from .archive import archive_prefix, archive_project, push_archive
        from .config import resolve_storage_target
        from .egress import EgressDenied
        from .storage import StorageError, build_provider

        name = str((data or {}).get("project") or "").strip()
        if not name:
            raise ValueError("缺少 project 参数")
        project = next((p for p in self.config.projects if p.name == name), None)
        if project is None:
            raise ValueError(f"项目未找到：{name}")
        if self.config.source_path is None:
            raise ValueError("配置来源未知，无法归档")
        base = self.config.source_path.parent
        target = resolve_storage_target(self.config.storage_targets, self.config.archive.target)
        provider = build_provider(target, base_dir=base)
        archive = archive_project(project, data_dir=base,
                                  include_runs=self.config.archive.include_runs,
                                  keep_last=self.config.archive.keep_last)
        handle = str(archive)
        if provider.kind != "local":
            try:
                handle = push_archive(archive, provider,
                                      keep_last=self.config.archive.keep_last,
                                      prefix=archive_prefix(project.name))
            except httpx.HTTPStatusError as e:
                raise ValueError(
                    f"归档推送到 {provider.kind} 目标失败："
                    f"{_http_status_hint(e.response.status_code)}（{e.response.url}）") from e
            except (httpx.HTTPError, StorageError, EgressDenied) as e:
                raise ValueError(f"归档推送到 {provider.kind} 目标失败：{e}") from e
        return {"ok": True, "path": str(archive), "handle": handle, "kind": provider.kind}

    def storage_probe(self, data: dict) -> dict:
        """测试一个存储目标（WebDAV 会列子目录）。body 为目标字段（type/url/…）。"""
        from .config import _parse_storage_target
        from .storage import build_provider, probe_provider

        raw = (data or {}).get("target") or data or {}
        target = _parse_storage_target("probe", raw)
        provider = build_provider(target, base_dir=self.config.source_path.parent
                                  if self.config.source_path else None)
        return probe_provider(provider)

    @_secret_transaction
    def save_project(self, data: dict) -> dict:
        """新建或修改项目并持久化 + 热重载。original_name 用于重命名。"""
        original = data.get("original_name")
        original = str(original).strip() if original else None
        proj = self._project_payload(data, original_name=original)

        names = [p.name for p in self.config.projects]
        old_proj = None
        if original is None:
            if proj.name in names:
                raise ValueError(f"项目名已存在：{proj.name}")
            self.config.projects.append(proj)
            action = "新建"
        else:
            if original not in names:
                raise ValueError(f"项目不存在：{original}")
            idx = names.index(original)
            if proj.name != original and proj.name in names:
                raise ValueError(f"项目名已存在：{proj.name}")
            old_proj = self.config.projects[idx]
            self.config.projects[idx] = proj
            action = "修改"
            if proj.name != original:
                # 项目改名：同步重映射专属技能的 scope（悬空 scope 无害但会失效）
                for s in skills_lib.load_skills(self.skills_dir):
                    if s.scope == original and not s.error:
                        try:
                            skills_lib.set_skill_meta(s.path, scope=proj.name)
                        except OSError as e:
                            log.warning("技能 %s 的 scope 重映射失败：%s", s.name, e)

        # 新项目（含导入现有项目）：只初始化任务目录与 AGENT.md，均不覆盖已有；
        # 不再生成示例任务等其它文件，已有代码的项目根目录保持干净
        created = []
        tasks_dir = proj.path / proj.tasks_dir
        if not tasks_dir.exists():
            tasks_dir.mkdir(parents=True, exist_ok=True)
            created.append(f"{proj.tasks_dir}/")
        guide = proj.path / proj.guide_file
        if not guide.exists():
            from .templates import default_guide
            # 请求里带了 stack/run/test 键（新建项目对话框）就按用户填的来，
            # 没带（CLI init / 老调用方）才走自动探测
            if any(k in data for k in ("stack", "run", "test")):
                overrides = {k: str(data.get(k) or "").strip()
                             for k in ("stack", "run", "test")}
            else:
                overrides = None
            guide.write_text(
                default_guide(proj.name, proj.path, overrides=overrides),
                encoding="utf-8")
            created.append(proj.guide_file)

        # 新项目/导入项目：git 就绪——非仓库则 git init，是仓库则补齐 .gitignore
        # （任务目录 / AGENT.md / worktree 不入版本库）。已有条目与用户内容一律
        # 不动；git 不可用等失败只记日志，不阻断建项。
        git_notes = git_service.bootstrap_project_git(proj) if original is None else []

        # QA 回归上限调高：此前因轮次超限受阻的任务立即重新入队，避免用户
        # 看到「配置已保存但任务仍 blocked」而误以为必须重启。
        requeued: list[str] = []
        if (old_proj is not None and proj.team and old_proj.team
                and proj.team.enabled):
            old_cap = int(getattr(old_proj.team, "max_qa_rounds", 3))
            new_cap = int(getattr(proj.team, "max_qa_rounds", 3))
            # -1 = 不设上限，比较时当作无穷大
            cap_value = lambda c: float("inf") if c < 0 else c  # noqa: E731
            if cap_value(new_cap) > cap_value(old_cap):
                try:
                    requeued = _svc_requeue_qa_blocked_tasks(proj, new_cap)
                except Exception:  # noqa: BLE001 — 自动重入队是旁路
                    log.exception("调高 QA 回归上限后自动重新入队失败（忽略）")

        self.scheduler.reload_config(self.config)
        self._apply_config(self.config)
        self._save_config(self.config)
        log.info("Web %s项目 %s（%s）", action, proj.name, proj.path)
        return {"ok": True, "created": created, "git": git_notes, "requeued": requeued,
                "message":
                f"已{action}项目 {proj.name}"
                + (f"，初始化了 {'、'.join(created)}" if created else "")
                + (f"；{'；'.join(git_notes)}" if git_notes else "")
                + (f"；已自动重新入队 {len(requeued)} 个因 QA 轮次超限受阻的任务"
                   if requeued else "")}

    def sync_project_issues(self, body: dict) -> dict:
        """拉取绑定仓库的 open Issues 导入任务队列（单向；去重含 done/ 归档）。"""
        # 兼容两种键名：项目级端点惯例是 name（与 /api/project/delete 一致）
        name = str(body.get("name") or body.get("project") or "").strip()
        agent = self.agents.get(name)
        if agent is None:
            raise ValueError(f"项目不存在：{name}")
        repo = agent.project.repo
        if not repo:
            raise ValueError(f"项目 {name} 未绑定远程仓库（项目设置里先填仓库 URL）。")
        try:
            result = sync_issues(name, repo, agent.tasks_dir)
        except IssueError as e:
            raise ValueError(str(e)) from e
        imported, skipped = result["imported"], result["skipped"]
        log.info("Web 项目 %s 拉取 Issues：导入 %d，跳过 %d（共 %d）",
                 name, imported, skipped, result["total"])
        return {"ok": True, "imported": imported, "skipped": skipped,
                "message": (f"导入 {imported} 个 Issue 为任务，跳过 {skipped} 个已存在"
                            if imported or skipped else
                            f"仓库没有新的 open Issue（共 {result['total']} 条）")}

    def refresh_exchange_rate(self) -> dict:
        """看板「立即更新汇率」：自动模式下强制重新获取；手动模式原样返回当前值。"""
        from .exchange_rate import SOURCE_MANUAL, current, refresh_now, source_mode
        budget = self.config.budget
        if source_mode(budget) == SOURCE_MANUAL:
            return {"ok": True, "refreshed": False, "rate_info": current(budget),
                    "message": "当前为手动汇率，无需更新"}
        info = refresh_now(budget)
        log.info("Web 手动更新汇率：%s（来源：%s）", info["rate"], info["label"])
        return {"ok": True, "refreshed": not info["stale"], "rate_info": info}

    # ---- 第三方任务源（Task Source，design-task-sources.md §7） ----

    def _task_source_project(self, body: dict) -> tuple[str, Any]:
        name = str(body.get("project") or body.get("name") or "").strip()
        agent = self.agents.get(name)
        if agent is None:
            raise ValueError(f"项目不存在：{name}")
        return name, agent

    def _task_source_credential(self, name: str, cfg: dict, body: dict) -> str:
        """草稿凭据优先；否则解析已保存的 credential_ref（仅内存，不落日志）。

        看板外发的来源不携带 credential_ref（零明文/零内部引用），编辑已保存来源时
        按 source.id 在项目配置里回查已存引用，测试/选面板不必重新输入 PAT。
        """
        from .secret_store import SecretStoreError
        from .task_sources import resolve_credential
        credential = str(body.get("credential") or "").strip()
        cfg = cfg if isinstance(cfg, dict) else {}
        ref = str(cfg.get("credential_ref") or "").strip()
        if not credential and not ref:
            sid = str(cfg.get("id") or "").strip()
            agent = self.agents.get(name) if sid else None
            for src in (getattr(agent.project, "task_sources", None) or []) if agent else []:
                if str(src.get("id") or "") == sid and src.get("credential_ref"):
                    ref = str(src["credential_ref"])
                    break
        if not credential and ref:
            try:
                credential = resolve_credential({"credential_ref": ref}, get_secret_store())
            except SecretStoreError as e:
                raise ValueError(str(e)) from e
        return credential

    def task_sources_test(self, body: dict) -> dict:
        """用草稿配置测试连通性/版本（不保存、不写任务）。"""
        from .task_sources import SourceError, test_source
        name, _agent = self._task_source_project(body)
        try:
            credential = self._task_source_credential(name, body.get("source") or {}, body)
            info = test_source(body.get("source"), credential)
        except SourceError as e:
            raise ValueError(str(e)) from e
        return {"ok": True, **info}

    def task_sources_scopes(self, body: dict) -> dict:
        """返回草稿凭据下可选的面板/列表（不保存、不写任务）。"""
        from .task_sources import SourceError, list_scopes
        name, _agent = self._task_source_project(body)
        try:
            credential = self._task_source_credential(name, body.get("source") or {}, body)
            scopes = list_scopes(body.get("source"), credential)
        except SourceError as e:
            raise ValueError(str(e)) from e
        return {"ok": True, "scopes": scopes}

    def task_sources_sync(self, body: dict) -> dict:
        """手动同步任务源：preview 只预览不落盘；item_ids 勾选导入。审计只记数量。"""
        from .secret_store import SecretStoreError
        from .task_sources import SourceError, resolve_credential, sync_task_source
        name, agent = self._task_source_project(body)
        sid = str(body.get("source_id") or "").strip()
        src = next((s for s in (getattr(agent.project, "task_sources", None) or [])
                    if str(s.get("id") or "") == sid), None)
        if src is None:
            raise ValueError(f"项目 {name} 未配置任务源：{sid}")
        if not src.get("enabled", True):
            raise ValueError(f"任务源 {sid} 已禁用，请先在项目设置里启用")
        preview = bool(body.get("preview"))
        item_ids = body.get("item_ids") or None
        try:
            credential = resolve_credential(src, get_secret_store())
            result = sync_task_source(name, src, agent.tasks_dir, credential=credential,
                                     preview=preview, item_ids=item_ids)
        except (SourceError, SecretStoreError) as e:
            self.scheduler.task_source_status[(name, sid)] = {
                "interval": int((src.get("pull") or {}).get("interval_seconds") or 0),
                "last_error": str(e)[:300], "imported": 0, "skipped": 0, "failed": 0,
            }
            raise ValueError(str(e)) from e
        if not preview:
            self.scheduler.task_source_status[(name, sid)] = {
                "interval": int((src.get("pull") or {}).get("interval_seconds") or 0),
                "imported": result["imported"], "skipped": result["skipped"],
                "failed": result["failed"], "total": result["total"],
                "last_error": "", "last_run_at": result.get("last_run_at", ""),
            }
            try:
                get_audit_log().record(
                    "task_source.sync", actor="user", target=f"{name}/{sid}",
                    detail={"imported": result["imported"], "skipped": result["skipped"],
                            "failed": result["failed"]})
            except Exception:  # noqa: BLE001 — 审计失败不影响同步
                log.warning("审计写入失败（忽略）：task_source.sync", exc_info=True)
        log.info("Web 项目 %s 同步任务源 %s：%s", name, sid,
                 "预览 %d 条" % result["total"] if preview else
                 "导入 %d，跳过 %d，失败 %d（共 %d）" % (
                     result["imported"], result["skipped"], result["failed"], result["total"]))
        return {"ok": True, **result}

    def delete_project(self, data: dict) -> dict:
        name = str(data.get("name", "")).strip()
        names = [p.name for p in self.config.projects]
        if name not in names:
            raise ValueError(f"项目不存在：{name}")
        self.config.projects.pop(names.index(name))
        self.scheduler.reload_config(self.config)
        self._apply_config(self.config)
        self._save_config(self.config)
        log.info("Web 删除项目 %s（仅移出配置，未删磁盘文件）", name)
        return {"ok": True, "message": f"已移除项目 {name}（项目目录未删除）"}

    def open_project_folder(self, data: dict) -> dict:
        """用系统文件管理器打开项目根目录（看板「打开文件夹」按钮）。"""
        name = str(data.get("name", "")).strip()
        agent = self.agents.get(name)
        if agent is None:
            raise ValueError(f"未知项目：{name}")
        path = agent.project.path
        if not path.is_dir():
            raise ValueError(f"项目目录不存在：{path}")
        if sys.platform == "win32":
            os.startfile(path)  # noqa: S606 — 本机用户主动打开自己的项目目录
        else:
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            try:
                subprocess.Popen([opener, str(path)])
            except OSError as e:
                # 无头/容器部署：服务器上没有桌面会话，无法弹出文件夹——
                # 明确告知路径，让用户走 SFTP/云控制台文件管理器
                raise ValueError(
                    f"当前部署无法打开服务器上的文件夹（{opener} 不可用）。"
                    f"项目目录：{path}（可通过 SFTP 或云控制台文件管理器访问）") from e
        log.info("Web 打开项目文件夹 %s（%s）", name, path)
        return {"ok": True, "path": str(path)}

    def manual_commit_project(self, data: dict) -> dict:
        """人工把关确认：将主工作区已落地的未提交变更在主分支执行 git commit（可选推送）。

        exclude：本次不提交的文件名列表（如临时测试产物），这些文件保留在工作区。
        """
        return git_service.manual_commit(self.agents, data)

    def project_file_diff(self, data: dict) -> dict:
        """人工把关提交页：查看单个文件在主工作区的未提交改动 diff（实现在 git_service）。"""
        return git_service.file_diff(self.agents, data)

    def discard_project_files(self, data: dict) -> dict:
        """丢弃指定文件的未提交改动（实现在 git_service）。"""
        return git_service.discard_files(self.agents, data)

    def git_init_project(self, data: dict) -> dict:
        """为非 Git 目录一键初始化 Git 仓库并创建基础提交与忽略规则（实现在 git_service）。"""
        return git_service.git_init(self.agents, data)

    # ---- AGENT.md 编辑 ----

    # ---- 程序自更新 ----

    def _set_update_state(self, state: dict) -> None:
        """记录更新状态机快照；带时间戳供超时自愈判断。"""
        self.update_state = {**state, "ts": time.time()}

    @staticmethod
    def _strip_url_token(url: str) -> str:
        """去掉下载地址里的 access_token 查询参数（H2 同类：令牌不随状态外发）。

        私有仓库的附件下载地址带 ?access_token=...（Gitee 仅支持查询串鉴权），
        内部状态保留原值供下载，但 /api/state 只返回脱敏后的地址。
        """
        if not url:
            return url
        parts = urlsplit(url)
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                 if k.lower() != "access_token"]
        return urlunsplit(parts._replace(query=urlencode(query)))

    def _healed_update_state(self) -> dict:
        """读侧超时自愈：进行中状态超过 120 秒（如静默安装被外部打断、进程
        异常残留）时转为 error，避免看板按钮永久卡在「安装中」。
        附带安装日志尾部，静默失败可查；下载地址里的令牌脱敏后再外发。"""
        upd = dict(self.update_state)
        for key in ("download_url", "sha256_url"):
            if upd.get(key):
                upd[key] = self._strip_url_token(str(upd[key]))
        if upd.get("phase") in ("downloading", "applying", "restarting") \
                and time.time() - upd.get("ts", 0) > 120:
            tail = updater.read_install_log(self.install_log)[-800:]
            upd = {"phase": "error",
                   "message": "更新流程超时未完成——请重试，或使用设置页的手动导入安装包",
                   "install_log_tail": tail}
        return upd

    def _pop_update_result(self) -> dict | None:
        res, self.update_result = self.update_result, None
        return res

    def _consume_update_result(self) -> None:
        """启动时消费上次升级的结果标记（仅 Windows 安装版）。

        成功静默（不打开日志、不打扰）；失败如实弹出并自动打开安装日志文档。
        看护脚本可能在拉起新版后才补写结果，因此标记允许存在少量延迟。
        """
        if not updater.can_apply():
            return  # 源码/Docker 运行不参与换名安装，不消费标记
        intent = updater.read_update_intent()
        res = updater.read_update_result()
        updater.clear_update_result()  # 新鲜与否都消费掉：过期残留不弹窗也不再残留
        if res is None:
            if intent is not None:
                updater.clear_update_intent()  # 安装前中断/无结果：不猜测、不弹窗
            return
        if not updater.result_matches_intent(
                res, intent, Path(sys.executable).parent):
            # 没有本次 install intent、ID/安装目录不匹配的标记一律视为孤立文件
            #（测试残留、其它实例、手工粘贴），只清理不弹窗。
            updater.clear_update_intent()
            updater.append_install_log(
                self.install_log,
                "忽略孤立的升级结果标记（缺少匹配的 install intent）")
            return
        updater.clear_update_intent()
        if res.get("ok"):
            updater.append_install_log(self.install_log, "上次升级成功，新版本已启动")
            return
        reason = str(res.get("reason") or "unknown")
        msg = updater.result_message(reason)
        updater.append_install_log(self.install_log, f"上次升级未完成：{msg}")
        updater.open_install_log(self.install_log)  # 出错才自动打开日志文档
        self.update_result = {"ok": False, "message": msg}
        self._set_update_state({"phase": "error", "message": msg,
                                "install_log_tail":
                                    updater.read_install_log(self.install_log)})

    def update_check(self, data: dict) -> dict:
        """检查 Gitee / GitHub Release 是否有新版本；结果写入 update_state 供头部展示。"""
        self._set_update_state({"phase": "checking"})
        try:
            info = updater.check_update(
                {"repo": self.config.update.repo, "token": self.config.update.token,
                 "channel": self.config.update.channel},
                current_version=__version__)
        except updater.UpdateError as e:
            self._set_update_state({"phase": "error", "message": str(e)})
            raise ValueError(str(e)) from e
        phase = "available" if info["has_update"] else "latest"
        # 下载鉴权头随 token 现算（GitHub 私有仓库附件需 Bearer 头；Gitee 走
        # 查询串）不落 update_state：token 只留在本进程，不随 /api/state 外发
        self._download_auth = updater.download_auth_headers(
            info, self.config.update.token)
        self._set_update_state({"phase": phase, **info})
        log.info("检查更新（%s 通道）：当前 %s，最新 %s%s",
                 info.get("channel", self.config.update.channel), __version__,
                 info["latest"], "（可更新）" if info["has_update"] else "（已是最新）")
        return {"ok": True, "phase": phase, **info}

    def _reject_if_update_running(self) -> None:
        """防重入：更新周期进行中（下载/安装/重启，120 秒内）拒绝再次触发，
        避免重复点击反复重置状态时间戳、导致看板永久卡「安装中」。"""
        st = self.update_state
        if st.get("phase") in ("downloading", "applying", "restarting") \
                and time.time() - st.get("ts", 0) < 120:
            raise ValueError("已有一次更新正在进行（正在静默安装），请稍候再试；"
                             "若长时间未完成请刷新页面后重试")

    def _start_install_thread(self, package: Path) -> dict:
        """校验通过后启动后台安装线程并立即返回（可写目录零 UAC；系统目录提权兜底）。

        响应送达后线程开始安装：目录可写走换名落位；不可写（如 Program Files）
        走提权兜底——安装中会弹一次 UAC 授权窗口，message 里提前告知。
        成功则旧进程退出、看护拉起新版，前端遮罩等待 /api/state 回归后自动
        刷新。失败在线程里写日志、弹窗并自动打开安装日志（成功不打开）。
        """
        self._set_update_state({"phase": "applying", "asset_name": package.name,
                                "target_version":
                                    updater.detect_installer_version(package.name)})
        # 提前探测可写性只为提示语准确；实际分流在 run_local_install 里做
        elevated = not updater.is_writable(Path(sys.executable).parent)
        threading.Thread(target=self._install_worker, args=(package,),
                         daemon=True, name="update-install").start()
        log.info("Web 触发静默升级：更新包 %s（后台线程%s）", package.name,
                 "提权安装，将弹一次 UAC" if elevated else "换名落位，零 UAC")
        message = ("已开始安装：安装目录需要管理员权限，稍后将弹出一次 UAC 授权窗口，"
                   "请点「是」继续（取消则不更新，程序照常运行）" if elevated else
                   "已开始静默升级，应用将短暂离线并自动重启")
        return {"ok": True, "phase": "applying", "elevated": elevated,
                "target": updater.detect_installer_version(package.name),
                "message": message}

    def _install_worker(self, package: Path) -> None:
        """后台安装线程：换名落位 → 成功退出进程由看护重启；失败弹窗+开日志。"""
        try:
            updater.run_local_install(package, Path(sys.executable).parent,
                                      self.install_log)
        except updater.UpdateError as e:
            # 要求：错误绝不静默吞掉——写安装日志 + 自动打开日志 + 前端弹窗
            updater.append_install_log(self.install_log, f"静默升级失败：{e}")
            updater.open_install_log(self.install_log)  # 仅出错时打开
            self._cleanup_download_dir(package)  # 失败重试会重新下载，不留残包
            self._set_update_state({
                "phase": "error", "message": str(e),
                "install_log_tail": updater.read_install_log(self.install_log)})
            return
        except Exception as e:  # noqa: BLE001 — 非预期异常（如 NameError/编程错误）
            # 安装线程只捕获 UpdateError 时，任何其它异常都会无声杀死线程：
            # 无结果标记、无错误提示、主进程照常运行，前端挂单版本永不回归 →
            # 遮罩永久卡死。非预期异常一律如实落日志、写失败标记、翻 error 态。
            updater.append_install_log(
                self.install_log,
                f"静默升级出现非预期异常：{e}\n{traceback.format_exc()}")
            updater.write_update_result({"ok": False,
                                         "reason": "install-unexpected-error",
                                         "install_id": updater.active_install_id()})
            self._cleanup_download_dir(package)
            self._set_update_state({
                "phase": "error",
                "message": f"升级出现非预期异常：{e}（详情见配置目录 logs/install.log）",
                "install_log_tail": updater.read_install_log(self.install_log)})
            return
        self._set_update_state({"phase": "restarting", "asset_name": package.name})
        # 换名落位已完成：收尾后退出本进程，看护脚本等端口释放即拉起新版。
        # 不走 atexit：os._exit 前手动停调度/收子进程；托盘图标随进程消失。
        self._exit_for_restart()

    def _exit_for_restart(self) -> None:
        try:
            self.scheduler.stop()
        except Exception:  # noqa: BLE001 — 退出路径不因清理失败而留下活进程
            pass
        try:
            from .tools import kill_running_children

            kill_running_children()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.3)  # 让在途 HTTP 响应发完
        os._exit(0)

    def update_apply(self, data: dict) -> dict:
        """应用更新（在线）：下载 check_update 确认的 zip 更新包后走本地安装引擎。

        成功返回 applying——下载完成即转后台安装线程，进程随后由看护重启。
        """
        self._reject_if_update_running()
        if not updater.can_apply():
            raise ValueError(updater.apply_gate_message())
        dl_url = self.update_state.get("download_url")
        if not dl_url:
            raise ValueError("请先检查更新（在线更新需要先确认可用的新版本）")
        dest: Path | None = None
        try:
            # 校验信息先取出再重置状态：_set_update_state 整体替换快照，
            # 若先置 downloading 会把 check_update 存的 sha256_url/value 清空，
            # 导致明明有校验文件却报「未提供 sha256 校验文件」（bug 修复）
            expected = str(self.update_state.get("sha256_value") or "")
            sha_url = str(self.update_state.get("sha256_url") or "")
            name = self.update_state.get("asset_name") or "orcsy-update-download.zip"
            self._set_update_state({"phase": "downloading", "percent": 0,
                                    "asset_name": name,
                                    "sha256_url": sha_url,
                                    "sha256_value": expected})
            # 下载落私有临时目录（mkdtemp 随机名 + 用户级 %TEMP% ACL）：替换
            # 共享目录固定文件名，消除可预测路径的本地 TOCTOU 窗口（M2）。
            # 成功路径进程直接退出没机会清，残留由开头的超龄清理兜底回收
            updater.prune_stale_download_dirs()
            dest = Path(tempfile.mkdtemp(prefix="orcsy-update-"))
            # 完整性校验（M2）：优先 API digest 字段给的哈希值；否则下载同名
            # .sha256 附件解析。两者皆无 = 无校验依据，拒绝在线更新——宁可这
            # 一版不能在线更新，不可无校验提权执行（手动导入不受影响）
            if not expected:
                if sha_url:
                    expected = updater.fetch_expected_sha256(sha_url, dest,
                                                             headers=self._download_auth)
            if not expected:
                raise updater.UpdateError(
                    "本次 Release 未提供 sha256 校验文件，在线更新已拒绝；"
                    "请用设置页「选择安装包」手动导入更新包，或联系发布方补齐"
                    ".sha256 校验文件。")
            path = updater.download_installer(
                dl_url, dest, progress_cb=lambda pct: self.update_state.update(
                    {"phase": "downloading", "percent": pct}),
                filename=name, expected_sha256=expected,
                headers=self._download_auth)
            return self._start_install_thread(path)
        except updater.UpdateError as e:
            if dest is not None:
                shutil.rmtree(dest, ignore_errors=True)  # 失败不残留半截包
            self._set_update_state({"phase": "error", "message": str(e)})
            raise ValueError(str(e)) from e

    @staticmethod
    def _cleanup_download_dir(package: Path) -> None:
        """清理在线更新下载的私有临时目录（orcsy-update- 前缀才动，手动导入不涉及）。"""
        try:
            parent = package.parent
            if parent.name.startswith("orcsy-update-"):
                shutil.rmtree(parent, ignore_errors=True)
        except OSError:
            pass

    def update_install(self, data: dict) -> dict:
        """手动导入本地 zip 更新包：校验后后台线程静默安装（零 UAC）。

        同版本覆盖、升/降级均允许（确认弹窗已展示版本对照）；装回当前程序
        所在目录。成功自动重启并刷新页面；出错写安装日志并自动打开日志文档。
        """
        self._reject_if_update_running()
        if not updater.can_apply():
            raise ValueError(updater.apply_gate_message())
        raw = str(data.get("path") or "").strip()
        if not raw:
            raise ValueError("请先选择更新包文件（orcsy-update-*.zip）")
        package = Path(raw)
        try:
            info = updater.validate_package(package)
        except updater.UpdateError as e:
            raise ValueError(str(e)) from e
        log.info("Web 手动导入更新包：%s（版本 %s，同/异版本均允许）",
                 package.name, info["version"] or "未知")
        return self._start_install_thread(package)

    def app_autostart_status(self) -> dict:
        from .autostart import is_enabled, is_supported

        return {"ok": True, "enabled": is_enabled(),
                "supported": is_supported()}

    def set_app_autostart(self, data: dict) -> dict:
        from .autostart import disable, enable, is_enabled, is_supported

        if not is_supported():
            raise ValueError("当前系统不支持开机自启动（仅 Windows 安装版支持）")
        want = bool(data.get("enabled"))
        changed = enable() if want else disable()
        log.info("Web 开机自启动 -> %s", "开" if want else "关")
        return {"ok": True, "enabled": is_enabled(), "supported": True,
                "message": "开机自启动已" + ("开启" if want else "关闭")
                if changed else "设置未变化"}

    def restart_app(self) -> dict:
        """手动重启程序（看板按钮/托盘菜单）：看护脚本等本进程退出后拉起新进程。

        仅 Windows 安装版支持（源码/Docker 由 updater.plan_restart 给出指引）。
        先置更新状态 restarting（让前端遮罩与「重启等待」探测复用自更新同一套
        UI 流程），再后台线程启动看护并退出本进程——启动看护必须在本进程退出前
        完成，而退出会打断 HTTP 响应，所以响应先行、线程收尾。
        """
        try:
            bat, _exe = updater.plan_restart()
        except updater.UpdateError as e:
            raise ValueError(str(e)) from e
        self._reject_if_update_running()
        log.info("Web 请求重启程序（看护脚本 %s）", bat.name)
        self._set_update_state({"phase": "restarting"})
        threading.Thread(target=self._restart_worker, args=(bat,),
                         daemon=True, name="app-restart").start()
        return {"ok": True, "phase": "restarting",
                "message": "正在重启，应用将短暂离线并在数秒后自动回来"}

    def _restart_worker(self, bat: Path) -> None:
        """后台重启线程：启动看护 → 收尾 → 立即退出本进程（看护拉起新进程）。"""
        try:
            updater.start_watchdog(bat)
        except Exception:  # noqa: BLE001 — 启动失败时如实报错，程序继续运行
            log.exception("重启看护脚本启动失败")
            self._set_update_state({"phase": "error",
                                    "message": "重启失败：看护脚本启动出错，程序未重启"})
            return
        self._exit_for_restart()

    def get_guide(self, data: dict) -> dict:
        project = str(data.get("project", "")).strip()
        agent = self.agents.get(project)
        if agent is None:
            raise ValueError(f"未知项目：{project}")
        guide_path = agent.project.path / agent.project.guide_file
        content = ""
        if guide_path.exists():
            try:
                content = guide_path.read_text(encoding="utf-8")
            except OSError as e:
                raise ValueError(f"读取指引失败：{e}")  # noqa: B904 — 消息直出，链路无需保留
        return {"ok": True, "project": project,
                "file": str(guide_path), "content": content}

    def save_guide(self, data: dict) -> dict:
        project = str(data.get("project", "")).strip()
        content = str(data.get("content", ""))
        agent = self.agents.get(project)
        if agent is None:
            raise ValueError(f"未知项目：{project}")
        if not content.strip():
            raise ValueError("指引内容不能为空")
        guide_path = agent.project.path / agent.project.guide_file
        try:
            guide_path.parent.mkdir(parents=True, exist_ok=True)  # 项目目录可能刚建
            guide_path.write_text(content, encoding="utf-8")
        except OSError as e:
            raise ValueError(f"保存指引失败：{e}")  # noqa: B904 — 消息直出，链路无需保留
        log.info("Web 更新 AGENT.md %s（%d 字符）", project, len(content))
        return {"ok": True, "file": str(guide_path)}

    # ---- 技能库（存于配置目录 skills/，不落项目目录） ----

    @staticmethod
    def _skill_dict(s: Skill) -> dict:
        return {"name": s.name, "description": s.description, "scope": s.scope,
                "enabled": s.enabled, "path": str(s.path), "origin": s.origin,
                "error": s.error}

    def get_skill(self, params: dict) -> dict:
        """读取单个技能（编辑弹窗用：解析字段 + 正文全文）。"""
        name = str(params.get("name", "")).strip()
        d = skills_lib.skill_dir(self.skills_dir, name)
        s = skills_lib.parse_skill_dir(d)
        body = "" if s.error else skills_lib.read_skill_body(s.path)
        return {"ok": True, **self._skill_dict(s), "body": body}

    def save_skill(self, data: dict) -> dict:
        """新建或更新技能。original_name 存在表示更新（支持改名 = 目录改名）。"""
        name = str(data.get("name", "")).strip()
        original = str(data.get("original_name", "")).strip() or None
        description = str(data.get("description", "")).strip()
        scope = str(data.get("scope", "")).strip() or "global"
        enabled = bool(data.get("enabled", True))
        body = str(data.get("body", ""))

        if original is None:
            d = skills_lib.skill_dir(self.skills_dir, name)
            if d.exists():
                raise ValueError(f"技能名已存在：{name}")
            path = skills_lib.write_skill(self.skills_dir, name,
                                          description, scope, enabled, body)
            log.info("Web 新建技能 %s（%s）", name, path)
            return {"ok": True, "message": f"已新建技能 {name}"}

        d = skills_lib.skill_dir(self.skills_dir, original)
        if not d.is_dir():
            raise ValueError(f"技能不存在：{original}")
        if name != original:
            d = skills_lib.rename_skill_dir(self.skills_dir, original, name)
        skills_lib.update_skill(d, description, scope, enabled, body)
        log.info("Web 更新技能 %s", name)
        return {"ok": True, "message": f"已保存技能 {name}"}

    def remove_skills_api(self, data: dict) -> dict:
        """删除技能（支持批量）：清掉技能库中的副本。

        外部导入的技能原样本仍在各 AI 工具目录里，重新扫描即可找回；本程序
        新建的技能没有别处副本，删除后不可恢复（确认文案由前端按 origin 区分）。
        """
        names = data.get("names")
        if isinstance(names, str):
            names = [names]
        if not isinstance(names, list) or not [n for n in names if str(n).strip()]:
            raise ValueError("未选择要删除的技能")
        removed: list[str] = []
        skipped: list[dict] = []
        for raw in names[:100]:
            name = str(raw).strip()
            try:
                skills_lib.delete_skill(self.skills_dir, name)
                removed.append(name)
            except ValueError as e:
                skipped.append({"name": name, "reason": str(e)})
        if not removed and not skipped:
            raise ValueError("未选择要删除的技能")
        msg = f"已删除 {len(removed)} 个技能"
        if skipped:
            msg += f"，跳过 {len(skipped)} 个"
        log.info("Web 删除技能：%s", removed)
        return {"ok": True, "removed": removed, "skipped": skipped, "message": msg}

    def set_skill_enabled(self, data: dict) -> dict:
        name = str(data.get("name", "")).strip()
        enabled = bool(data.get("enabled", True))
        d = skills_lib.skill_dir(self.skills_dir, name)
        s = skills_lib.parse_skill_dir(d)
        if s.error:
            raise ValueError(f"技能文件解析失败：{s.error}")
        skills_lib.set_skill_meta(s.path, enabled=enabled)
        log.info("Web 技能 %s 启用 -> %s", name, enabled)
        return {"ok": True, "enabled": enabled}

    def import_skill_api(self, data: dict) -> dict:
        """从本地目录导入技能（目录选择器选定路径，整目录复制进技能库）。"""
        raw = str(data.get("path", "")).strip().strip('"')
        if not raw:
            raise ValueError("路径不能为空")
        s = skills_lib.import_skill(Path(raw).expanduser(), self.skills_dir)
        return {"ok": True, "skill": self._skill_dict(s),
                "message": f"已导入技能 {s.name}"}

    def scan_skill_sources(self) -> dict:
        """扫描常见 AI 工具的用户级技能目录（看板「扫描 AI 工具」弹窗）。

        同名技能跨来源只显示一次（共享去重集合）。
        """
        return {"ok": True, "sources": skills_lib.scan_sources(self.skills_dir)}

    def import_skills_batch(self, data: dict) -> dict:
        """批量导入扫描到的技能；同名已存在/无效的跳过并记录，不中断整批。"""
        paths = data.get("paths")
        if not isinstance(paths, list) or not [p for p in paths if str(p).strip()]:
            raise ValueError("未选择要导入的技能")
        imported: list[str] = []
        skipped: list[dict] = []
        for raw in paths[:50]:  # 单批上限保护
            src = Path(str(raw).strip().strip('"')).expanduser()
            try:
                s = skills_lib.import_skill(src, self.skills_dir)
                imported.append(s.name)
            except ValueError as e:
                skipped.append({"path": str(src), "reason": str(e)})
        if not imported and not skipped:
            raise ValueError("未选择要导入的技能")
        msg = f"已导入 {len(imported)} 个技能"
        if skipped:
            msg += f"，跳过 {len(skipped)} 个（已存在或无效）"
        log.info("Web 批量导入技能：导入 %s，跳过 %d 个", imported, len(skipped))
        return {"ok": True, "imported": imported, "skipped": skipped, "message": msg}

    def open_skill_folder(self, data: dict) -> dict:
        """用系统文件管理器打开技能目录（管理附属脚本/参考文件）。"""
        name = str(data.get("name", "")).strip()
        d = skills_lib.skill_dir(self.skills_dir, name)
        if not d.is_dir():
            raise ValueError(f"技能不存在：{name}")
        if sys.platform == "win32":
            os.startfile(d)  # noqa: S606 — 本机用户主动打开自己的技能目录
        else:
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            try:
                subprocess.Popen([opener, str(d)])
            except OSError as e:
                raise ValueError(
                    f"当前部署无法打开服务器上的文件夹（{opener} 不可用）。"
                    f"技能目录：{d}（可通过 SFTP 或云控制台文件管理器访问）") from e
        return {"ok": True, "path": str(d)}

    # ---- 模型/调度/看板配置 ----

    @_secret_transaction
    def save_settings(self, data: dict) -> dict:
        """分块保存全局设置（业务实现在 settings_service，校验顺序与消息逐字不变）。"""
        return settings_service.save_settings(self, data)


class WebHandler(BaseHTTPRequestHandler):
    state: AppState  # 由 make_server 注入
    # HTTP/1.1：启用 keep-alive（看板 5s 轮询少建连），前提是所有响应都带
    # Content-Length —— _json/_html 均已设置
    protocol_version = "HTTP/1.1"
    # 空闲 keep-alive 连接 75s 自动断（http.server 默认无超时，客户端不复用
    # 连接时服务端线程会无限堆积：e2e 连发压测下线程耗尽 → 新连接被 reset）
    timeout = 75

    # ---- 基础设施 ----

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
        from .providers import ProviderError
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

    def do_GET(self) -> None:  # noqa: N802
        self._timed_dispatch(self._do_get)

    def _do_get(self) -> None:
        path = urlparse(self.path).path
        # 鉴权守卫：SPA 壳（/、/index.html）、PWA 资源、连接向导与 /api/auth 放行，
        # 登录界面由页内接管
        if path not in ("/", "/index.html", "/api/auth", "/api/system/endpoints",
                        "/manifest.webmanifest", "/appicon.png", "/sw.js",
                        "/offline.html") and not self._authorized():
            return self._deny()
        if path == "/" or path == "/index.html":
            self._html()
        elif path == "/api/auth":
            auth_token = self._bearer_token() or self._cookie_token()
            self._json(self.state.auth_status(auth_token, api_key=self._api_key()))
        elif path == "/api/system/endpoints":
            # 免登录连接向导：只回可达地址与鉴权开关，无任何凭据
            self._json(self.state.system_endpoints())
        elif path == "/api/system/qr":
            # 连接二维码（需登录）：把 URL 编成 SVG，前端 <img> 直嵌
            url = self._query_params().get("url", "").strip()
            svg = qr_svg(url)
            if not svg:
                return self._json({"ok": False, "message": "二维码生成失败"}, 500)
            body = svg.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for name, value in self._cors_headers():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)
        elif path == "/manifest.webmanifest":
            self._serve_manifest()
        elif path == "/sw.js":
            body = _SW_JS.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Service-Worker-Allowed", "/")
            self.end_headers()
            self.wfile.write(body)
        elif path == "/offline.html":
            body = _OFFLINE_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)
        elif path == "/appicon.png":
            self._serve_app_icon()
        elif path == "/api/state":
            self._json(self.state.full_state(
                summary=self._query_params().get("summary") in ("1", "true")))
        elif path == "/api/activity":
            # 实时 Agent 行动轨迹（OBS-04）：纯内存快照，无磁盘 I/O
            try:
                q = self._query_params()
                include_recent = str(q.get("include_recent") or "").lower() in (
                    "1", "true", "yes", "on")
                raw_steps = q.get("max_steps")
                if raw_steps in (None, ""):
                    max_steps = 20
                else:
                    try:
                        max_steps = int(raw_steps)
                    except (TypeError, ValueError) as exc:
                        raise ValueError("max_steps 必须是整数") from exc
                from .activity import get_activity_registry
                self._json(get_activity_registry().snapshot(
                    project=str(q.get("project") or "").strip(),
                    include_recent=include_recent,
                    max_steps=max_steps))
            except ValueError as e:
                self._json({"ok": False, "message": str(e)}, 400)
            except Exception as e:  # noqa: BLE001 — 新端点异常转 JSON 不崩连接
                log.exception("读取 Agent 活动轨迹失败")
                self._json({"ok": False, "message": f"读取活动轨迹失败：{e}"}, 500)
        elif path == "/api/harness/presets":
            self._json(self.state.harness_presets())
        elif path == "/api/lsp/matrix":
            self._json(self.state.lsp_matrix())
        elif path == "/api/logs":
            # 轻量日志尾部：移动端摘要轮询省略 log_tail（省流量），日志区展开期间
            # 用本端点单独拉取（只回 60KB 日志，不带全量 state），实时性不打折
            self._json({"ok": True, "log_tail": read_log_tail(
                self.state.log_path or self.state.config.logging.file)})
        elif path == "/api/metrics":
            try:
                self._json(self.state.metrics(self._query_params()))
            except ValueError as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/replan":
            try:
                self._json(self.state.replan_history(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/eval/template":
            try:
                from .templates import load_text
                self._json({"ok": True, "template": load_text("eval.yaml")})
            except (ValueError, OSError, RuntimeError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/eval/preview":
            try:
                self._json(self.state.eval_preview(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/eval/job":
            try:
                self._json(self.state.eval_job(self._query_params()))
            except ValueError as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/eval/export":
            try:
                self._serve_eval_export(self._query_params())
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/guide":
            try:
                self._json(self.state.get_guide(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/task":
            try:
                self._json(self.state.get_task(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/task/transaction":
            try:
                self._json(self.state.task_transaction(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/task/comments":
            try:
                self._json(self.state.task_comments(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/project/chat":
            try:
                self._json(self.state.project_chat(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/skill":
            try:
                self._json(self.state.get_skill(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/skill/scan":
            try:
                self._json(self.state.scan_skill_sources())
            except Exception as e:  # noqa: BLE001 — 探针失败也要回 JSON，不能掐断连接
                log.exception("扫描 AI 工具技能目录失败")
                self._json({"ok": False, "message": f"扫描失败：{e}"}, 500)
        elif path == "/api/app-autostart":
            self._json(self.state.app_autostart_status())
        elif path == "/api/artifact":
            try:
                self._serve_artifact(self._query_params())
            except Exception as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/runs":
            try:
                self._json(self.state.list_runs(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/usage/role":
            try:
                self._json(self.state.usage_role_entries(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/runs/detail":
            try:
                self._json(self.state.get_run(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/runs/artifact":
            try:
                self._serve_run_artifact(self._query_params())
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/runlog/migration":
            self._json(self.state.runlog_migration_status())
        elif path == "/api/egress":
            self._json(self.state.egress_status())
        elif path == "/api/audit":
            self._json(self.state.audit_list(self._query_params()))
        else:
            self._json({"error": "not found"}, 404)

    def _serve_artifact(self, query: dict) -> None:
        p_raw = str(query.get("path") or "").strip()
        if not p_raw:
            return self._json({"error": "缺少 path 参数"}, 400)
        p = Path(p_raw).resolve()
        if not p.is_file():
            return self._json({"error": "工件文件不存在"}, 404)
        if p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
            return self._json({"error": "仅支持预览图片工件"}, 400)
        data = p.read_bytes()
        mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        for name, value in self._cors_headers():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _serve_eval_export(self, query: dict) -> None:
        """评测工件包下载：zip，附件名由 job id 生成。"""
        data, mime, filename = self.state.eval_export(query)
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Cache-Control", "no-store")
        for name, value in self._cors_headers():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _serve_run_artifact(self, query: dict) -> None:
        """运行台账工件（V1-R1）：名字走白名单，只读，不落缓存。"""
        data, mime = self.state.run_artifact(query)
        self.send_response(200)
        self.send_header("Content-Type", f"{mime}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        for name, value in self._cors_headers():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _query_params(self) -> dict:
        from urllib.parse import parse_qs
        qs = parse_qs(urlparse(self.path).query)
        return {k: v[0] for k, v in qs.items()}

    # ---- PWA 支持（移动端「添加到主屏幕」）----

    def _serve_manifest(self) -> None:
        """PWA manifest：手机浏览器据它提供「添加到主屏幕」与独立窗口体验。"""
        manifest = {
            "name": "Orcsy 任务编排中心",
            "short_name": "Orcsy",
            "description": "Agent 任务编排系统：远程查看、编辑与新建任意项目的任务",
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "orientation": "portrait-primary",
            "background_color": "#0b0f17",
            "theme_color": "#0b0f17",
            "icons": [
                {"src": "/appicon.png?size=192", "sizes": "192x192", "type": "image/png"},
                {"src": "/appicon.png?size=512", "sizes": "512x512", "type": "image/png"},
                {"src": "/appicon.png", "sizes": "1024x1024", "type": "image/png",
                 "purpose": "any maskable"},
            ],
        }
        self._json(manifest)

    def _serve_app_icon(self) -> None:
        """应用图标（PWA manifest 引用）：内置 base64 解码，size 查询参数可缩放。"""
        try:
            data = base64.b64decode(_APP_ICON_B64)
        except Exception:  # noqa: BLE001 — 图标损坏按 404 处理，不影响主流程
            return self._json({"error": "icon unavailable"}, 404)
        size = self._query_params().get("size", "").strip()
        if size.isdigit() and int(size) in (192, 512) and int(size) != 1024:
            try:
                from io import BytesIO

                from PIL import Image

                im = Image.open(BytesIO(data)).convert("RGBA")
                im = im.resize((int(size), int(size)), Image.LANCZOS)
                buf = BytesIO()
                im.save(buf, format="PNG")
                data = buf.getvalue()
            except Exception:  # noqa: BLE001 — 缩放失败回退原图
                pass
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=86400")
        for name, value in self._cors_headers():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:  # noqa: N802
        self._timed_dispatch(self._do_post)

    def _do_post(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        body: dict = {}
        self._last_json_status = 200
        # BaseHTTPRequestHandler 会在同一 keep-alive 连接上复用实例；raw body
        # 缓存必须按请求重置，否则第二个 POST 会读到上一个请求的 body，
        # 剩余字节被当成下一请求行（501 Unsupported method）。
        self._raw_body_bytes = None
        try:
            # 先读净请求体再鉴权：401 拒掉时若留下未读的 body，keep-alive
            # 连接上的下一个请求会把残留字节当请求行解析（协议失步 → 连接重置）
            body = self._read_body()
            self._audit_actor = self._actor_identity()
            # 风险审批回调：免看板登录，但 handler 必须按 Provider 的 HMAC 验签
            risk_callback = path.startswith("/api/risk-approval/callback/")
            # 鉴权守卫：仅登录接口与风险回调放行（401 走 _json，keep-alive 的
            # Content-Length 不缺）
            if path != "/api/login" and not risk_callback and not self._authorized():
                return self._deny()
            if risk_callback:
                self._handle_risk_callback(path.rsplit("/", 1)[-1])
            elif path == "/api/login":
                self._handle_login(body)
            elif path == "/api/logout":
                clear = f"{AUTH_COOKIE}=; HttpOnly; Path=/; Max-Age=0; SameSite=Lax"
                self._json(self.state.logout(self._cookie_token()),
                           extra_headers=[("Set-Cookie", clear)])
            elif path == "/api/scan":
                self._json(self.state.trigger_scan())
            elif path == "/api/eval/run":
                self._json(self.state.eval_run(body))
            elif path == "/api/task":
                self._json(self.state.create_or_update_task(body))
            elif path == "/api/task/batch-create":
                self._json(self.state.batch_create_tasks(body))
            elif path == "/api/task/import-markdown":
                self._json(self.state.import_markdown_tasks(body))
            elif path == "/api/task/status":
                self._json(self.state.set_task_status(body))
            elif path == "/api/task/reorder":
                self._json(self.state.reorder_tasks(body))
            elif path == "/api/task/stop":
                self._json(self.state.stop_task(body))
            elif path == "/api/task/rollback":
                self._json(self.state.rollback_task_transaction(
                    body, actor=getattr(self, "_audit_actor", "")))
            elif path == "/api/exec-sandbox/cleanup":
                self._json(self.state.cleanup_windows_sandbox(
                    body, actor=getattr(self, "_audit_actor", "")))
            elif path == "/api/task/review/disposition":
                self._json(self.state.review_issue_disposition(
                    body, actor=getattr(self, "_audit_actor", "")))
            elif path == "/api/task/delete-batch":
                self._json(self.state.delete_tasks_batch(body))
            elif path == "/api/task/clear":
                self._json(self.state.clear_tasks(body))
            elif path == "/api/task/delete":
                self._json(self.state.delete_task(body))
            elif path == "/api/task/comments":
                self._json(self.state.add_task_comment(
                    body, actor=getattr(self, "_audit_actor", "")))
            elif path == "/api/task/approval/request":
                self._json(self.state.task_approval_request(
                    body, actor=getattr(self, "_audit_actor", "")))
            elif path == "/api/task/approval":
                self._json(self.state.task_approval_respond(
                    body, actor=getattr(self, "_audit_actor", "")))
            elif path == "/api/task/adopt-comments":
                self._json(self.state.adopt_comments(body))
            elif path == "/api/project/chat":
                self._json(self.state.project_chat_send(
                    body, actor=getattr(self, "_audit_actor", "")))
            elif path == "/api/models":
                try:
                    self._json(self.state.fetch_models(body))
                except (ValueError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/llm/test":
                try:
                    self._json(self.state.test_model(body))
                except (ValueError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/commit-message":
                try:
                    self._json(self.state.generate_commit_message(body))
                except (ValueError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/debug/browser-test":
                try:
                    self._json(self.state.test_browser_api(body))
                except (ValueError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/browse":
                self._json(self.state.browse_dir(body))
            elif path == "/api/probe":
                self._json(self.state.probe_project_api(body))
            elif path == "/api/mkdir":
                try:
                    self._json(self.state.make_dir(body))
                except (ValueError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/project":
                self._json(self.state.save_project(body))
            elif path == "/api/project/delete":
                self._json(self.state.delete_project(body))
            elif path == "/api/project/open-folder":
                self._json(self.state.open_project_folder(body))
            elif path == "/api/project/commit":
                try:
                    self._json(self.state.manual_commit_project(body))
                except (ValueError, GitError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/project/resume":
                try:
                    self._json(self.state.resume_project(body))
                except (ValueError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/project/diff":
                try:
                    self._json(self.state.project_file_diff(body))
                except (ValueError, GitError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/project/discard":
                try:
                    self._json(self.state.discard_project_files(body))
                except (ValueError, GitError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/project/git-init":
                try:
                    self._json(self.state.git_init_project(body))
                except (ValueError, GitError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/project/issues-sync":
                self._json(self.state.sync_project_issues(body))
            elif path == "/api/project/task-sources/test":
                self._json(self.state.task_sources_test(body))
            elif path == "/api/project/task-sources/scopes":
                self._json(self.state.task_sources_scopes(body))
            elif path == "/api/project/task-sources/sync":
                self._json(self.state.task_sources_sync(body))
            elif path == "/api/budget/exchange-rate/refresh":
                self._json(self.state.refresh_exchange_rate())
            elif path == "/api/guide":
                self._json(self.state.save_guide(body))
            elif path == "/api/skill":
                self._json(self.state.save_skill(body))
            elif path == "/api/skill/remove":
                self._json(self.state.remove_skills_api(body))
            elif path == "/api/skill/enabled":
                self._json(self.state.set_skill_enabled(body))
            elif path == "/api/skill/import":
                self._json(self.state.import_skill_api(body))
            elif path == "/api/skill/import-batch":
                self._json(self.state.import_skills_batch(body))
            elif path == "/api/skill/open-folder":
                self._json(self.state.open_skill_folder(body))
            elif path == "/api/app-autostart":
                self._json(self.state.set_app_autostart(body))
            elif path == "/api/app-restart":
                self._json(self.state.restart_app())
            elif path == "/api/approval":
                self._json(self.state.approval_respond(body))
            elif path == "/api/risk-approval":
                self._json(self.state.risk_approval_respond(
                    body, actor=getattr(self, "_audit_actor", ""),
                    ip=self._client_ip()))
            elif path == "/api/mirror/test":
                self._json(self.state.mirror_test(body))
            elif path == "/api/mirror/apply":
                self._json(self.state.mirror_apply(body))
            elif path == "/api/update/check":
                self._json(self.state.update_check(body))
            elif path == "/api/update/apply":
                self._json(self.state.update_apply(body))
            elif path == "/api/update/install":
                self._json(self.state.update_install(body))
            elif path == "/api/backup":
                self._json(self.state.backup_config_now(body))
            elif path == "/api/archive":
                self._json(self.state.archive_project_now(body))
            elif path == "/api/storage/probe":
                self._json(self.state.storage_probe(body))
            elif path == "/api/config":
                self._json(self.state.save_settings(body))
            elif path == "/api/alerts/test":
                self._json(alerts.test_channel(
                    self.state.config, str(body.get("channel") or "")))
            elif path == "/api/runlog/migration/retry":
                self._json(self.state.retry_runlog_migration())
            else:
                self._json({"error": "not found"}, 404)
        except TaskConflictError as e:
            # 乐观锁命中（移动端远程编辑防脏写）：409 Conflict + 最新任务内容，
            # 前端弹「保留我的修改 / 采用最新状态」冲突解决交互
            self._json({"ok": False, "conflict": True, "message": str(e),
                        "latest_task": e.latest_task}, 409)
        except (ValueError, OSError) as e:
            self._json({"ok": False, "message": str(e)}, 400)
        finally:
            self._audit_post(path, body)

    def _html(self) -> None:
        body = _load_page().encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


class OrcsyHTTPServer(ThreadingHTTPServer):
    """带活动连接跟踪的 ThreadingHTTPServer。

    HTTP/1.1 keep-alive 下，浏览器会保留长连接；只关闭监听 socket 时，
    这些已建立的连接仍可由请求线程继续服务，表现为「托盘已退出、页面还能
    操作」。退出时主动 shutdown/close 所有活动连接，确保看板立刻不可用，
    也避免请求线程拖住进程收尾。
    """

    daemon_threads = True
    # 默认 listen backlog 只有 5：e2e/移动端弱网重试等短时并发连发会溢出
    # accept 队列，Windows 下表现为 ConnectionReset(10054)/拒连。128 是
    # http.server 高并发场景的常规取值，listen 开销可忽略。
    request_queue_size = 128

    def __init__(self, server_address, handler_cls):  # type: ignore[no-untyped-def]
        super().__init__(server_address, handler_cls)
        self._active_lock = threading.Lock()
        self._active_sockets: set[socket.socket] = set()

    def process_request(self, request, client_address):  # type: ignore[no-untyped-def]
        with self._active_lock:
            self._active_sockets.add(request)
        try:
            super().process_request(request, client_address)
        except Exception:
            # 线程创建失败等资源性异常（长任务后期线程/句柄紧张时高发）：
            # 放任上抛会让基类 serve_forever 的 accept 循环整个死亡——监听
            # socket 还开着、TCP 握手照常完成，但永远没人取连接处理，浏览器
            # 表现为 ERR_CONNECTION_TIMED_OUT（进程与托盘看着都"活着"）。
            # 这里丢弃该连接、留证据、继续监听；BaseException 仍照常穿透。
            with self._active_lock:
                self._active_sockets.discard(request)
            log.exception("为 %s 创建处理线程失败（资源紧张），已丢弃该连接",
                          client_address)
            self.shutdown_request(request)

    def shutdown_request(self, request):  # type: ignore[no-untyped-def]
        try:
            super().shutdown_request(request)
        finally:
            with self._active_lock:
                self._active_sockets.discard(request)

    def close_active_connections(self) -> int:
        """强制断开所有已建立的连接（含 keep-alive 空闲连接），返回数量。"""
        with self._active_lock:
            sockets = list(self._active_sockets)
            self._active_sockets.clear()
        for sock in sockets:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        return len(sockets)

    def serve_forever(self, poll_interval: float = 0.5) -> None:  # type: ignore[override]
        """带自愈的 accept 循环。

        基类 serve_forever 循环里任何一处异常（线程创建失败、selector 瞬时
        抖动、service_actions 抛错）都会让 accept 循环整体退出：监听 socket
        仍在，TCP 握手照常完成，但永远没人取连接——浏览器全部表现为
        ERR_CONNECTION_TIMED_OUT，进程/托盘看着都"活着"，极难排查。长任务
        跑几十上百轮命令后线程/句柄资源紧张，正是这类异常的高发期。
        这里逐次吞掉 Exception 并短歇重试，让监听循环不因单条连接的意外
        而死亡；shutdown()（托盘退出/收尾）仍正常返回，Ctrl+C 照常穿透。
        """
        while True:
            try:
                super().serve_forever(poll_interval)
                return  # shutdown() 被调用 → 正常退出
            except KeyboardInterrupt:
                raise
            except Exception:
                log.exception("web accept 循环异常退出，1s 后自愈重启监听循环")
                time.sleep(1.0)

    def server_close(self) -> None:
        try:
            super().server_close()
        finally:
            self.close_active_connections()


def make_server(state: AppState, host: str, port: int) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (WebHandler,), {"state": state})
    server = OrcsyHTTPServer((host, port), handler)
    # 绑定成功写回实际监听地址：连接向导按它（而非可能已被看板保存热更的
    # config.web.host）报告可达性
    state.bound_host = host
    return server


def _load_page() -> str:
    """看板页面：编译进包的模块常量（windowed 冻结环境下 _MEI 数据文件
    可能 PermissionError，因此完全不依赖磁盘文件）。"""
    global _PAGE_CACHE
    if _PAGE_CACHE is None:
        from .dashboard_html import PAGE

        _PAGE_CACHE = PAGE
    return _PAGE_CACHE


_PAGE_CACHE: str | None = None

# 应用图标（build/icon.png 的 base64）：PWA manifest 的 /appicon.png 端点用。
# 编译进模块常量——冻结 exe 环境不依赖磁盘文件（同 dashboard_html.PAGE 策略）

# ---- PWA Service Worker 与离线回退页（Dockerfile/移动端标准：可安装性需 fetch handler）----
_SW_JS = """// Orcsy PWA service worker：网络优先；导航失败回退离线页
// （看板服务重启/部署窗口期间，手机端优雅降级而不是报错）
const OFFLINE_URL = "/offline.html";
const CACHE = "orcsy-shell-v1";

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll([OFFLINE_URL])));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  if (event.request.mode === "navigate") {
    // 导航请求网络优先；看板不可达时回退离线提示页
    event.respondWith(fetch(event.request).catch(() => caches.match(OFFLINE_URL)));
  }
});
"""

_OFFLINE_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Orcsy · 暂时离线</title>
<style>
  body { margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
         background: #0b0f17; color: #e5eaf6; font: 15px/1.7 system-ui, sans-serif; text-align: center; }
  .box { padding: 32px 24px; max-width: 420px; }
  h1 { font-size: 18px; margin: 0 0 10px; }
  p { color: #94a2be; margin: 6px 0; }
  button { margin-top: 18px; padding: 10px 28px; border: 0; border-radius: 8px;
           background: #5b8cff; color: #fff; font-size: 14px; cursor: pointer; }
</style>
</head>
<body>
<div class="box">
  <h1>Orcsy 暂时无法连接</h1>
  <p>看板服务正在重启或部署更新，通常几秒内恢复。</p>
  <p>本页恢复联网后会自动可用，也可点击下方按钮重试。</p>
  <button onclick="location.reload()">重试连接</button>
</div>
<script>setTimeout(() => location.reload(), 5000);</script>
</body>
</html>
"""

_APP_ICON_B64 = ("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")


# 看板单页：无外部依赖，5 秒自动刷新 + 手动操作
