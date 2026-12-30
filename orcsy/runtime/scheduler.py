"""调度器：按配置周期驱动各项目的 Agent 扫描任务。

多 Agent 支持：
- 串行模式（max_parallel_agents=1）：一轮里逐个项目执行，稳定省资源；
- 并行模式（max_parallel_agents>1）：用线程池同时驱动多个项目的 Agent，
  每个项目仍是一个独立 Agent，互不干扰（各自有独立的 worktree 与对话历史）。

线程安全：run_cycle() 由周期线程与 Web 手动触发共用，全局互斥（同一时刻只有
一轮扫描在执行）；运行状态（is_running / last_cycle 等）供 Web 看板查询。
"""

from __future__ import annotations

import datetime as _dt
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import orcsy.alerts as alerts
from orcsy.agent import ProjectAgent, recover_interrupted_tasks
from orcsy.config import (
    AppConfig,
    resolve_code_graph,
    resolve_commands,
    resolve_commit_and_merge,
    resolve_git_author,
    resolve_llm,
    resolve_permission_mode,
    resolve_replan,
    resolve_tools,
)
from orcsy.integrations.exchange_rate import start_background_refresh
from orcsy.integrations.issues import sync_issues
from orcsy.integrations.mirrors import mirror_runtime_for
from orcsy.runlog import init_run_store
from orcsy.runtime.audit import init_audit_log
from orcsy.runtime.budget import configure as configure_budget
from orcsy.runtime.budget import init_budget_store
from orcsy.runtime.claims import claims_state_dir
from orcsy.runtime.logging_setup import anchored_log_path, get_logger, rotate_and_cleanup
from orcsy.runtime.resilience import configure as configure_resilience
from orcsy.runtime.resilience import init_resilience_store
from orcsy.runtime.skills import ensure_builtin_skills, skills_base
from orcsy.runtime.usage import init_usage_store
from orcsy.security.egress import init_egress

log = get_logger("scheduler")


def _now_str() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Scheduler:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        from orcsy.llm import configure_runtime_timeout
        configure_runtime_timeout(config.llm.timeout_seconds)
        self.skills_dir = skills_base(config)
        # 内置技能播种/升级（幂等）：老用户拿到新内置技能，未改动副本随模板刷新
        seeded = ensure_builtin_skills(self.skills_dir)
        if seeded:
            log.info("已播种/升级内置技能：%s", ", ".join(seeded))
        # 用量台账按配置锚定路径（executor 记录、看板聚合共用同一单例）
        init_usage_store(config)
        # 运行台账（V1-R1）：按配置锚定目录/保留期；已初始化则复用（避免
        # 迁移进行中被第二次 force 重建导致重复迁移）
        init_run_store(config)
        # 写操作审计（V1-R5）：与 orcsy.log 同目录
        init_audit_log(config)
        # 统一出口白名单（V1-R6）：模型/Issue/镜像/更新源主机按配置推导
        init_egress(config)
        # 预算硬闸：模块级配置 + 当日用量存储（与租约同 state/ 目录）
        configure_budget(config.budget)
        init_budget_store(config)
        # 熔断停机（V1-R4）：配置 + 项目健康状态（与租约同 state/ 目录）
        configure_resilience(config.resilience)
        init_resilience_store(config)
        # 任务审批门 + 评论区 @Agent：配置模块级读取；@Agent 运行器解析执行侧
        # Agent 名单（热重载后 self.agents 自动指向新名单）
        import orcsy.tasks.approval as task_approval
        from orcsy.tasks.comments import configure_mention_runner
        task_approval.configure(config.task_approval)
        # 运行器按项目名取 Agent：调度器内部是列表，这里给出名字 → Agent 的映射
        configure_mention_runner(
            lambda: {a.project.name: a for a in self.agents}, lambda: self.config)
        # 镜像源运行时（测速结果边车与 config.yaml 同目录）：executor 的
        # speedtest_mirrors 工具与 env-setup 技能动态优选段共用
        self.mirror_runtime = mirror_runtime_for(config)
        self.agents = [
            ProjectAgent(p, resolve_llm(config.llm, p.llm,
                                        context=f"项目 {p.name} 的 llm"),
                         skills_base=self.skills_dir,
                         state_dir=claims_state_dir(config),
                         tools=resolve_tools(config.tools, p.tools),
                         permission_mode=resolve_permission_mode(config.permissions, p),
                         permission_timeout_minutes=config.permissions.timeout_minutes,
                         allowed_commands=resolve_commands(config.commands, p),
                         extra_env=config.env.vars or None,
                         mirror_runtime=self.mirror_runtime,
                         path_autofix=config.env.path_autofix,
                         review_cfg=config.review,
                         local_debug=config.local_debug,
                         commit_and_merge=resolve_commit_and_merge(config.git, p),
                         git_author=resolve_git_author(config.git, p),
                         risk_approval_cfg=config.risk_approval,
                         approval_providers=config.approval_providers,
                         approvers=config.approvers,
                         operation_policy=config.operation_policy,
                         exec_sandbox=config.exec_sandbox,
                         transactional_sandbox=config.transactional_sandbox,
                         code_graph=resolve_code_graph(config.code_graph, p),
                         replan_cfg=resolve_replan(config.replan, p),
                         harnesses=config.harnesses,
                         agent_profiles=config.agent_profiles,
                         global_tools=config.tools,
                         config_generation=0,
                         generation_provider=lambda: self._config_generation,
                         config_provider=lambda: self.config)
            for p in config.projects
            if p.enabled
        ]
        if not self.agents:
            log.warning("配置中没有启用的项目")
        self._cycle_lock = threading.Lock()
        # Agent 列表重建标记锁：reload_config 快速切换 config 并标记 stale，
        # 实际重建由后台线程 / run_cycle 开头消费（绝不阻塞 HTTP 保存请求）
        self._agents_lock = threading.Lock()
        self._agents_stale = False
        # 配置代际：每次 reload_config +1。重建结束时只在代际未变时清 stale，
        # 避免「重建期间又保存了一次配置」被误判为已消费（丢更新）。
        self._config_generation = 0
        self.last_reload_error = ""
        self._stop_event = threading.Event()
        # 定时拉取 Issues：独立后台线程（拉取是网络 I/O，不占用调度周期锁）。
        # _issue_timers：项目名 → 下次应拉取的 time.monotonic() 时刻；
        # issue_pull_status：项目名 → 最近一次拉取结果（供看板展示）。
        self._issue_stop_event = threading.Event()
        self._issue_timers: dict[str, float] = {}
        self.issue_pull_status: dict[str, dict] = {}
        # 第三方任务源定时拉取：与 Issues 共用同一后台循环/停止事件。
        # _source_timers：(项目名, 来源 id) → 下次应拉取时刻；
        # _source_fails：(项目名, 来源 id) → 连续失败次数（退避 1×→2×→4×…，上限 1 小时）；
        # task_source_status：(项目名, 来源 id) → 最近一次同步结果（供看板展示）。
        self._source_timers: dict[tuple[str, str], float] = {}
        self._source_fails: dict[tuple[str, str], int] = {}
        self.task_source_status: dict[tuple[str, str], dict] = {}
        self.is_running = False          # 当前是否有一轮扫描在执行
        self.last_cycle_stats: dict[str, int] = {}
        self.last_cycle_at: str = ""
        self.next_cycle_at: str = ""
        self.cycles_done: int = 0
        # 外部告警（邮件 / Webhook）：配置注入；扫描线程由
        # run_alerts_forever_background() 启动，发送线程由 configure 按需启动
        alerts.configure(config)
        self._alerts_stop_event = threading.Event()
        # 任务看门狗：执行中的任务若状态已被人工改走（或文件被删/归档），
        # 主动置停止信号，避免 LLM/工具挂起把整轮扫描永久卡住。
        self._watchdog_stop_event = threading.Event()
        self._recover_interrupted()

    def _recover_interrupted(self) -> None:
        """启动恢复：上次进程意外退出遗留的 in_progress 任务重置为待办。

        只在进程启动时执行一次（本构造函数不会被热重载走到），正在执行中
        的任务不受影响。
        """
        reset: list[str] = []
        for agent in self.agents:
            try:
                ids = recover_interrupted_tasks(agent.project, claims=agent.claims)
            except Exception:  # noqa: BLE001 — 恢复失败不能阻止启动
                agent.log.exception("中断任务恢复检查失败")
                continue
            if ids:
                agent.log.warning("检测到 %d 个被中断的任务，已重置为待办：%s",
                                  len(ids), ", ".join(ids))
                reset.append(f"{agent.project.name}[{len(ids)}]")
        if reset:
            log.warning("上次运行意外退出，重置中断任务待重跑：%s", "; ".join(reset))

    # ---- 状态查询（供 Web 看板） ----

    def status(self) -> dict:
        return {
            "running": self.is_running,
            "cycles_done": self.cycles_done,
            "last_cycle_at": self.last_cycle_at,
            "next_cycle_at": self.next_cycle_at,
            "interval_seconds": max(30, self.config.scheduler.interval_seconds),
            "last_cycle_stats": self.last_cycle_stats,
        }

    # ---- 配置热重载（Web 修改配置/项目后调用） ----

    def reload_config(self, new_config: AppConfig) -> None:
        """用新配置重建 Agent 列表。正在执行的一轮跑完前不重建（后台兜底）。

        锁语义：本方法绝不能阻塞 HTTP 保存请求——任务可能一跑数小时，若与
        run_cycle 抢同一把 _cycle_lock，看板「保存设置」会一直 loading。
        因此 config/mirror_runtime 先行原子切换（保存即时生效的新值供
        下轮读取），Agent 列表重建交给后台线程拿锁执行；拿不到锁（一轮
        执行中）也无需重试——run_cycle 每轮结束后的下一次 reload（或
        _sync_agents_if_stale 兜底）都会用 self.config 最新值重建。
        """
        with self._agents_lock:
            self.config = new_config
            from orcsy.llm import configure_runtime_timeout
            configure_runtime_timeout(new_config.llm.timeout_seconds)
            # 预算/熔断配置热生效（模块级读取）
            configure_budget(new_config.budget)
            configure_resilience(new_config.resilience)
            import orcsy.tasks.approval as task_approval
            task_approval.configure(new_config.task_approval)
            alerts.configure(new_config)
            self.skills_dir = skills_base(new_config)
            self.mirror_runtime = mirror_runtime_for(new_config)
            self._config_generation += 1
            self._agents_stale = True
        t = threading.Thread(target=self._rebuild_agents_background,
                             name="reload-agents", daemon=True)
        t.start()
        log.info("配置已接收，Agent 列表后台重建中")

    def _rebuild_agents_background(self) -> None:
        """后台重建 Agent 列表：只在空闲（无执行轮）时拿锁换名单。"""
        if not self._cycle_lock.acquire(blocking=False):
            return  # 一轮执行中：等下轮触发前由 _sync_agents_if_stale 补建
        try:
            self._rebuild_agents_locked()
        except Exception as e:  # noqa: BLE001 — 重建失败不能杀后台线程
            self.last_reload_error = f"{type(e).__name__}: {e}"
            log.exception("Agent 列表后台重建失败，保留旧 Agent（修复配置后下次保存重试）")
        finally:
            self._cycle_lock.release()

    def _rebuild_agents_locked(self) -> None:
        """持有 _cycle_lock 的实际重建逻辑（run_cycle 结束前也调用以消费最新配置）。"""
        with self._agents_lock:
            generation = self._config_generation
        cfg = self.config
        ensure_builtin_skills(self.skills_dir)
        self.agents = [
            ProjectAgent(p, resolve_llm(cfg.llm, p.llm,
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
                         global_tools=cfg.tools,
                         config_generation=generation,
                         generation_provider=lambda: self._config_generation,
                         config_provider=lambda: self.config)
            for p in cfg.projects
            if p.enabled
        ]
        with self._agents_lock:
            # 重建期间若有新的保存进来（代际变化），必须保持 stale，让下一次
            # 边界/下一轮继续用最新 config 重建，不能把新配置吞掉。
            self._agents_stale = self._config_generation != generation
        # 项目改名/拉取间隔变化后，旧的下次拉取时刻不再可信，统一重算
        self._issue_timers.clear()
        self._source_timers.clear()
        log.info("配置已热重载：%d 个启用项目", len(self.agents))

    def _sync_agents_if_stale(self) -> None:
        """run_cycle 每轮开始前调用：配置有变更且未重建时，先重建再扫描。"""
        with self._agents_lock:
            stale = self._agents_stale
        if stale and self._cycle_lock.acquire(blocking=False):
            try:
                self._rebuild_agents_locked()
            except Exception as e:  # noqa: BLE001 — 重建失败保留旧 Agent，调度继续
                self.last_reload_error = f"{type(e).__name__}: {e}"
                log.exception("配置重建失败（保留旧 Agent）：%s", e)
            finally:
                self._cycle_lock.release()

    # ---- 单轮 ----

    def run_cycle(self) -> dict[str, int]:
        """执行一轮扫描，返回 {项目名: 本轮处理任务数}。

        已有一轮在执行时直接返回空结果（不排队，避免任务重复领取）。
        """
        # 配置有变更时先在本轮开始前重建 Agent 名单（此刻必无执行轮，锁必可得）
        try:
            self._sync_agents_if_stale()
        except Exception as e:  # noqa: BLE001 — 重建失败仍用旧 Agent 跑本轮
            self.last_reload_error = f"{type(e).__name__}: {e}"
            log.exception("本轮开始前重建 Agent 失败（沿用旧 Agent）")
        if not self._cycle_lock.acquire(blocking=False):
            log.warning("上一轮扫描尚未结束，跳过本轮触发")
            return {}
        self.is_running = True
        try:
            log.info("========== 调度周期开始 ==========")
            self._rotate_logs_if_due()
            # 评论区未回复的 @ 续跑（重启后/上次名额已满时留下的）：幂等，已回复的不再跑
            try:
                from orcsy.tasks.comments import get_mention_runner
                runner = get_mention_runner()
                if runner is not None:
                    # 调度器的 Agent 名单是列表；运行器按项目名取，这里给出映射
                    runner.scan_pending({a.project.name: a for a in self.agents})
            except Exception:  # noqa: BLE001 — 旁路，不阻断调度
                log.warning("扫描待回复的 @ 失败（忽略）", exc_info=True)
            stats: dict[str, int] = {}
            # 配置在周期中途保存时：当前任务不打断，任务边界检测到代际变化
            # 就重建 Agent 并立即再跑一遍，避免长链任务把新配置拖到下一轮
            # （下一轮默认还要等最长 300s）。最多续跑 3 次，防止保存风暴。
            for attempt in range(3):
                max_parallel = max(1, self.config.scheduler.max_parallel_agents)
                if max_parallel == 1 or len(self.agents) == 1:
                    pass_stats = {agent.project.name: self._run_agent(agent)
                                  for agent in self.agents}
                else:
                    pass_stats = self._run_parallel(max_parallel)
                for name, count in pass_stats.items():
                    stats[name] = stats.get(name, 0) + count
                with self._agents_lock:
                    stale = self._agents_stale
                if not stale:
                    break
                try:
                    self._rebuild_agents_locked()
                    log.info("配置在周期中途变更，已重建 Agent 并续跑本轮（第 %d 次）",
                             attempt + 1)
                except Exception as e:  # noqa: BLE001 — 保留旧 Agent，下一轮再试
                    self.last_reload_error = f"{type(e).__name__}: {e}"
                    log.exception("周期中途重建 Agent 失败（保留旧 Agent）")
                    break

            self.last_cycle_stats = stats
            self.last_cycle_at = _now_str()
            self.cycles_done += 1
            log.info("========== 调度周期结束：%s ==========", stats or "无任务处理")
            return stats
        finally:
            self.is_running = False
            self._cycle_lock.release()

    def _rotate_logs_if_due(self) -> None:
        """每轮顺手检查日志归档/清理：内部按创建时间自判是否到期，代价一次 stat。"""
        if not self.config.source_path:  # 直接构造 AppConfig 的测试场景，跳过
            return
        try:
            msg = rotate_and_cleanup(anchored_log_path(self.config),
                                     self.config.logging.retention_days,
                                     self.config.logging.max_total_mb)
        except Exception:  # noqa: BLE001 — 日志维护失败不影响调度
            log.exception("日志归档/清理失败")
            return
        if msg:
            log.info("日志维护：%s", msg)

    def _run_agent(self, agent: ProjectAgent) -> int:
        try:
            results = agent.scan_and_work()
            return len(results)
        except Exception:  # noqa: BLE001 — 单项目异常不能拖垮整体调度
            agent.log.exception("项目 Agent 本轮执行异常")
            return 0

    def _run_parallel(self, max_parallel: int) -> dict[str, int]:
        stats: dict[str, int] = {}
        with ThreadPoolExecutor(max_workers=max_parallel) as pool:
            futures = {pool.submit(self._run_agent, agent): agent for agent in self.agents}
            for future in as_completed(futures):
                agent = futures[future]
                try:
                    stats[agent.project.name] = future.result()
                except Exception:  # noqa: BLE001
                    agent.log.exception("并行执行异常")
                    stats[agent.project.name] = 0
        return stats

    # ---- 持续循环（后台线程模式，供 Web 服务调用） ----

    def run_forever_background(self) -> threading.Thread:
        t = threading.Thread(target=self._loop, name="scheduler-loop", daemon=True)
        t.start()
        return t

    def _loop(self) -> None:
        interval = max(30, self.config.scheduler.interval_seconds)
        log.info("调度循环启动：每 %d 秒扫描 %d 个项目", interval, len(self.agents))
        while not self._stop_event.is_set():
            try:
                self.run_cycle()
            except Exception:  # noqa: BLE001 — 单轮异常不能让调度线程退出
                log.exception("调度周期异常，等待下一轮重试")
            # 分片等待，期间响应配置变更（间隔变短能提前醒来）与 stop
            waited = 0.0
            interval = max(30, self.config.scheduler.interval_seconds)
            while waited < interval and not self._stop_event.is_set():
                step = min(1.0, interval - waited)
                self._stop_event.wait(step)
                waited += step
                interval = max(30, self.config.scheduler.interval_seconds)
            if not self._stop_event.is_set():
                self.next_cycle_at = _dt.datetime.now().strftime("%H:%M:%S")
        log.info("调度循环已退出")

    def stop(self) -> None:
        self._stop_event.set()
        self._issue_stop_event.set()
        self._alerts_stop_event.set()
        self._watchdog_stop_event.set()
        alerts.stop()
        # @Agent 运行器联动停机：不再拾取新 @，并请求在途运行在工具/轮次边界
        # 协作退出。被中断的 mention 留在待回复队列，下次启动自动续跑
        from orcsy.tasks.comments import get_mention_runner
        runner = get_mention_runner()
        if runner is not None:
            runner.stop()

    # ---- 执行中任务看门狗（独立后台线程） ----

    def run_watchdog_forever_background(self) -> threading.Thread:
        t = threading.Thread(target=self._watchdog_loop, name="task-watchdog",
                             daemon=True)
        t.start()
        return t

    def _watchdog_loop(self) -> None:
        """每 10 秒核对：登记为「执行中」的任务是否仍是 in_progress。

        场景：LLM 请求不超时（timeout=-1）挂起、用户在/看板把任务状态改成 open/
        done（或直接改任务文件/删除）后，执行线程仍在等原请求，整轮扫描被占住。
        看门狗发现状态漂移就置停止信号，让执行线程按 cancelled 收尾，调度器恢复。
        """
        from orcsy.tasks.control import get_task_controls
        controls = get_task_controls()
        log.info("任务看门狗启动")
        while not self._watchdog_stop_event.is_set():
            try:
                self._reap_orphan_runs(controls)
            except Exception:  # noqa: BLE001 — 看门狗旁路，失败不拖垮调度
                log.warning("任务看门狗检查失败（忽略）", exc_info=True)
            waited = 0.0
            while waited < 10 and not self._watchdog_stop_event.is_set():
                step = min(1.0, 10 - waited)
                self._watchdog_stop_event.wait(step)
                waited += step
        log.info("任务看门狗退出")

    def _reap_orphan_runs(self, controls=None) -> None:
        from orcsy.tasks.control import get_task_controls
        from orcsy.tasks.model import parse_task_file
        controls = controls or get_task_controls()
        running = controls.running()
        if not running:
            return
        by_name = {a.project.name: a for a in list(self.agents)}
        for item in running:
            project = str(item.get("project") or "")
            task_id = str(item.get("task_id") or "")
            agent = by_name.get(project)
            if agent is None:
                controls.stop(project, task_id, source="看门狗")
                continue
            base = Path(agent.tasks_dir)
            path = base / f"{task_id}.md"
            status = ""
            missing = False
            if path.is_file():
                try:
                    parsed = parse_task_file(path)
                except OSError:
                    parsed = None
                if parsed is None or parsed.error:
                    # 执行线程会高频非原子重写任务文件（追加进度）：解析失败/
                    # 瞬时半写不能当作状态漂移或文件被移走，跳过本轮避免误杀。
                    continue
                status = str(parsed.status or "")
            else:
                done = base / "done" / f"{task_id}.md"
                if done.is_file():
                    try:
                        parsed = parse_task_file(done)
                    except OSError:
                        parsed = None
                    if parsed is None or parsed.error:
                        continue
                    status = str(parsed.status or "")
                else:
                    missing = True
            if missing:
                # 文件已删除或移走：执行已失去目标，直接停
                if controls.stop(project, task_id, source="看门狗"):
                    log.warning("任务 %s/%s 已不存在（或已归档），已请求停止执行（看门狗）",
                                project, task_id)
            elif status and status != "in_progress":
                if controls.stop(project, task_id, source="看门狗"):
                    log.warning(
                        "任务 %s/%s 当前状态为 %s 但执行线程仍在运行，已请求停止（看门狗）",
                        project, task_id, status)

    # ---- 外部告警扫描（独立后台线程） ----

    def run_alerts_forever_background(self) -> threading.Thread:
        t = threading.Thread(target=self._alerts_loop, name="alerts-loop", daemon=True)
        t.start()
        return t

    def _alerts_loop(self) -> None:
        """按 alerts.scan_seconds 扫描待审批/熔断/预算等状态事件。

        分片等待 + 每次醒来重读配置（间隔/开关热改无需重启）；单个状态
        来源失败只记日志，不阻塞其它来源。关闭告警时循环空转（零发送）。
        """
        log.info("告警扫描循环启动")
        while not self._alerts_stop_event.is_set():
            cfg = self.config.alerts
            interval = max(10, min(300, int(getattr(cfg, "scan_seconds", 30) or 30)))
            agents = {a.project.name: a for a in list(self.agents)}
            try:
                alerts.scan_tick(agents)
            except Exception:  # noqa: BLE001 — 扫描旁路，失败不影响调度
                log.warning("告警扫描失败（忽略）", exc_info=True)
            waited = 0.0
            while waited < interval and not self._alerts_stop_event.is_set():
                step = min(1.0, interval - waited)
                self._alerts_stop_event.wait(step)
                waited += step
        log.info("告警扫描循环退出")

    # ---- 定时拉取远程 Issues（独立后台线程） ----

    def run_issues_forever_background(self) -> threading.Thread:
        t = threading.Thread(target=self._issues_loop, name="issue-pull-loop", daemon=True)
        t.start()
        return t

    def _issues_loop(self) -> None:
        """按各项目 repo.auto_pull_interval 定时拉取 open Issues 入任务队列，
        同时按各任务源 pull.interval_seconds 定时同步第三方面板（同一循环、同一停止事件）。

        分片等待 + 每次唤醒遍历到期项目（首次见到立即拉一次）；单项目/单来源失败只
        记状态不中断循环。reload_config 原子替换 agents 列表，这里每次醒来
        重读，间隔变更无需重启即生效。
        """
        log.info("Issue 自动拉取循环启动")
        while not self._issue_stop_event.is_set():
            self._pull_due_issues()
            self._pull_due_task_sources()
            waited = 0.0
            while waited < 10 and not self._issue_stop_event.is_set():
                self._issue_stop_event.wait(1.0)
                waited += 1.0
        log.info("Issue 自动拉取循环已退出")

    def _pull_due_task_sources(self) -> None:
        """到期的任务源定时同步：连续失败按 1×→2×→4×… 退避（上限 1 小时），成功复位。

        禁用的来源、未配置 interval 的来源（仅手动）跳过；凭据引用解析失败按
        一次失败处理（不抛出，不拖垮循环）。
        """
        from orcsy.task_sources import resolve_credential, sync_task_source

        now = time.monotonic()
        for agent in list(self.agents):
            name = agent.project.name
            for src in (getattr(agent.project, "task_sources", None) or []):
                interval = int((src.get("pull") or {}).get("interval_seconds") or 0)
                if not src.get("enabled", True) or not interval:
                    continue
                key = (name, str(src.get("id") or ""))
                due = self._source_timers.get(key, now)  # 首次见到：立即拉取
                if now < due:
                    continue
                try:
                    credential = resolve_credential(src)
                    result = sync_task_source(name, src, agent.tasks_dir, credential=credential)
                except Exception as e:  # noqa: BLE001 — 单来源失败不拖垮循环
                    agent.log.warning("任务源 %s 自动同步失败：%s", key[1], e)
                    fails = self._source_fails.get(key, 0) + 1
                    self._source_fails[key] = fails
                    self.task_source_status[key] = {
                        "interval": interval, "last_error": str(e)[:300],
                        "imported": 0, "skipped": 0, "failed": 0, "backoff": fails,
                    }
                    # 失败退避：间隔 × 2^(连续失败-1)，上限 1 小时
                    wait = min(3600, interval * (2 ** min(fails - 1, 6)))
                else:
                    self._source_fails.pop(key, None)
                    agent.log.info("任务源 %s 自动同步：导入 %d，跳过 %d，失败 %d（共 %d）",
                                   key[1], result["imported"], result["skipped"],
                                   result["failed"], result["total"])
                    self.task_source_status[key] = {
                        "interval": interval, "imported": result["imported"],
                        "skipped": result["skipped"], "failed": result["failed"],
                        "total": result["total"], "last_error": "",
                        "last_run_at": result.get("last_run_at", ""),
                    }
                    wait = interval
                self._source_timers[key] = time.monotonic() + wait

    def _pull_due_issues(self) -> None:
        now = time.monotonic()
        for agent in list(self.agents):
            repo = agent.project.repo
            interval = (repo or {}).get("auto_pull_interval") or 0
            if not interval:
                continue
            name = agent.project.name
            due = self._issue_timers.get(name, now)  # 首次见到：立即拉取
            if now < due:
                continue
            try:
                result = sync_issues(name, repo, agent.tasks_dir)
            except Exception:  # noqa: BLE001 — 网络失败不能拖垮自动拉取循环
                agent.log.exception("自动拉取 Issues 失败")
                self.issue_pull_status[name] = {
                    "interval": interval, "last_error": "拉取失败（详见日志）",
                    "imported": 0, "skipped": 0,
                }
            else:
                agent.log.info("自动拉取 Issues：导入 %d，跳过 %d（共 %d）",
                               result["imported"], result["skipped"], result["total"])
                self.issue_pull_status[name] = {
                    "interval": interval,
                    "imported": result["imported"], "skipped": result["skipped"],
                    "total": result["total"], "last_error": "",
                }
            self._issue_timers[name] = time.monotonic() + interval

    # ---- 定时备份（独立后台线程） ----

    def run_backup_schedule_forever(self) -> threading.Thread:
        t = threading.Thread(target=self._backup_schedule_loop,
                             name="backup-schedule-loop", daemon=True)
        t.start()
        return t

    def _backup_schedule_loop(self) -> None:
        log.info("定时备份循环启动")
        while not self._stop_event.is_set():
            try:
                self._run_scheduled_backup_if_due()
            except Exception:  # noqa: BLE001
                log.exception("定时备份检查失败")
            waited = 0.0
            while waited < 30 and not self._stop_event.is_set():
                self._stop_event.wait(1.0)
                waited += 1.0
        log.info("定时备份循环已退出")

    def _run_scheduled_backup_if_due(self) -> None:
        cfg = self.config
        bk = cfg.backup
        if not bk.schedule_enabled or cfg.source_path is None:
            return
        data_dir = cfg.source_path.parent
        from orcsy.storage.backup import do_backup, load_last_backup, mark_backup_run, schedule_due
        now = time.time()
        if not schedule_due(load_last_backup(data_dir), now,
                            bk.schedule_interval, bk.schedule_unit):
            return
        try:
            do_backup(cfg)
            mark_backup_run(data_dir, now)
            log.info("定时备份完成")
        except Exception:  # noqa: BLE001 — 备份失败不中断循环
            log.exception("定时备份失败")

    # ---- 前台阻塞模式（CLI run 命令） ----

    def run_forever(self) -> None:
        log.info(
            "进入持续调度：每 %d 秒扫描 %d 个项目（Ctrl+C 退出）",
            max(30, self.config.scheduler.interval_seconds), len(self.agents),
        )
        self.run_issues_forever_background()
        self.run_backup_schedule_forever_background()
        self.run_alerts_forever_background()
        self.run_watchdog_forever_background()
        start_background_refresh(self.config)
        try:
            self._loop()
        except KeyboardInterrupt:
            log.info("收到退出信号，调度器停止")
