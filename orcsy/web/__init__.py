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

from orcsy.web.common import _DIR_IGNORE as _DIR_IGNORE
from orcsy.web.common import _NAME_RE as _NAME_RE
from orcsy.web.common import _POST_AUDIT_ACTIONS as _POST_AUDIT_ACTIONS
from orcsy.web.common import AUTH_COOKIE as AUTH_COOKIE
from orcsy.web.common import SESSION_TTL as SESSION_TTL
from orcsy.web.common import SESSION_TTL_REMEMBER as SESSION_TTL_REMEMBER
from orcsy.web.common import _browse_root_entries as _browse_root_entries
from orcsy.web.common import _http_status_hint as _http_status_hint
from orcsy.web.common import _is_https_request as _is_https_request
from orcsy.web.common import _is_ip_trusted as _is_ip_trusted
from orcsy.web.common import _mask_alert_url as _mask_alert_url
from orcsy.web.common import _secret_transaction as _secret_transaction
from orcsy.web.common import get_client_ip as get_client_ip
from orcsy.web.common import lan_ipv4_addresses as lan_ipv4_addresses
from orcsy.web.common import log as log
from orcsy.web.common import mask_secret as mask_secret
from orcsy.web.common import qr_svg as qr_svg
from orcsy.web.common import read_log_tail as read_log_tail
from orcsy.web.handler import _APP_ICON_B64 as _APP_ICON_B64
from orcsy.web.handler import _OFFLINE_HTML as _OFFLINE_HTML
from orcsy.web.handler import _PAGE_CACHE as _PAGE_CACHE
from orcsy.web.handler import _SW_JS as _SW_JS
from orcsy.web.handler import OrcsyHTTPServer as OrcsyHTTPServer
from orcsy.web.handler import WebHandler as WebHandler
from orcsy.web.handler import _load_page as _load_page
from orcsy.web.handler import make_server as make_server
from orcsy.web.state import AppState as AppState

__all__ = [
    "AUTH_COOKIE",
    "AppState",
    "OrcsyHTTPServer",
    "SESSION_TTL",
    "SESSION_TTL_REMEMBER",
    "WebHandler",
    "_APP_ICON_B64",
    "_DIR_IGNORE",
    "_NAME_RE",
    "_OFFLINE_HTML",
    "_PAGE_CACHE",
    "_POST_AUDIT_ACTIONS",
    "_SW_JS",
    "_browse_root_entries",
    "_http_status_hint",
    "_is_https_request",
    "_is_ip_trusted",
    "_load_page",
    "_mask_alert_url",
    "_secret_transaction",
    "get_client_ip",
    "lan_ipv4_addresses",
    "log",
    "make_server",
    "mask_secret",
    "qr_svg",
    "read_log_tail",
]
