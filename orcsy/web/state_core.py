"""core 领域 AppState mixin（从 web_state.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import orcsy.alerts as alerts
import orcsy.git.service as git_service
import orcsy.integrations.notify as notify
import orcsy.runtime.skills as skills_lib
import orcsy.security.masking as masking
import orcsy.tasks.approval as task_approval_mod
import orcsy.updater as updater
from orcsy import __version__
from orcsy.config import (
    BUILT_IN_ROLES,
    ROLE_PROMPT_TEMPLATES,
    AppConfig,
    ci_to_yaml,
    quality_to_yaml,
    resolve_commit_and_merge,
    resolve_permission_mode,
    resolve_worktree_isolation,
)
from orcsy.integrations.exchange_rate import current as exchange_rate_current
from orcsy.integrations.mirrors import CATEGORIES, mirror_runtime_for
from orcsy.runlog import get_run_store, init_run_store
from orcsy.runtime.audit import init_audit_log
from orcsy.runtime.budget import configure as configure_budget
from orcsy.runtime.budget import get_budget_store, init_budget_store
from orcsy.runtime.claims import claims_state_dir
from orcsy.runtime.concurrency import snapshot_pools
from orcsy.runtime.resilience import configure as configure_resilience
from orcsy.runtime.resilience import get_resilience_store, init_resilience_store
from orcsy.runtime.runner import runner_health
from orcsy.runtime.scheduler import Scheduler
from orcsy.runtime.usage import get_usage_store, init_usage_store
from orcsy.security.approvals import MUTATING_TOOLS, RISKY_TOOLS, get_manager
from orcsy.security.egress import init_egress
from orcsy.security.egress import snapshot as egress_snapshot
from orcsy.security.quorum_approval import get_manager as get_quorum_manager
from orcsy.security.risk_approval import get_manager as get_risk_approval_manager
from orcsy.security.secret_store import get_secret_store
from orcsy.task_sources import provider_types
from orcsy.tasks.chat import chat_summary
from orcsy.tasks.comments import comment_summary
from orcsy.tasks.model import collect_task_statuses, evaluate_task_dependencies, parse_task_file, scan_tasks
from orcsy.tools import (
    COMMAND_CATEGORIES,
    DEFAULT_ALLOWED_COMMANDS,
    DEFAULT_OFF_TOOLS,
    TOOL_CATEGORIES,
    TOOL_GROUPS,
    TOOLS,
)
from orcsy.web.common import lan_ipv4_addresses, log, mask_secret, read_log_tail


class WebStateCoreMixin:
    """AppState 的 core 领域方法集；由 web_state.AppState 继承组合。"""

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

    def harness_presets(self) -> dict:
        """本机外部 CLI 预设：只读探测可执行文件/版本，不读取或返回凭据。"""
        try:
            from orcsy.integrations.harness_presets import detect_harness_presets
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
            from orcsy.runtime.lsp import format_runtime_matrix, lsp_runtime_matrix
            rows = lsp_runtime_matrix()
        except Exception as e:  # noqa: BLE001 — 探测失败不能拖垮看板
            log.warning("LSP 运行时矩阵探测失败", exc_info=True)
            return {"ok": False, "rows": [], "text": "",
                    "runner_configured": False, "context": "app",
                    "message": f"探测失败：{e}"}
        runner_configured = False
        try:
            from orcsy.runtime.runner import get_runner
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


