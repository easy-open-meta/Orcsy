"""ProjectAgent 核心 mixin：初始化、项目/团队配置读取、成员调度与扫描主循环（从 orcsy/agent.py 拆出）。"""

from __future__ import annotations

import datetime as _dt
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import orcsy.tasks.approval as task_approval_mod
from orcsy.agent.common import parse_task_fresh
from orcsy.config import (
    AgentProfileConfig,
    LocalDebugConfig,
    ProjectConfig,
    ReviewConfig,
    RiskApprovalConfig,
    ToolsConfig,
    resolve_project_team_members,
    resolve_review_llm,
)
from orcsy.executor import TaskExecutor, TaskResult
from orcsy.runtime.budget import get_budget_config, project_budget_exhausted
from orcsy.runtime.claims import ProjectClaims, claims_state_dir
from orcsy.runtime.logging_setup import get_logger
from orcsy.runtime.prompts import build_role_prompt_extra
from orcsy.runtime.resilience import project_pause_status, record_task_result
from orcsy.runtime.skills import Skill
from orcsy.tasks.model import (
    Task,
    append_progress,
    collect_task_statuses,
    evaluate_task_dependencies,
    scan_tasks,
    set_task_file_resume,
)


class AgentCoreMixin:
    """ProjectAgent 的 core 领域方法集；由 agent.ProjectAgent 继承组合。"""

    def __init__(self, project: ProjectConfig, llm,
                 skills_base=None,
                 state_dir=None,
                 tools: dict[str, bool] | None = None,
                 permission_mode: str = "full_access",
                 permission_timeout_minutes: int = 30,
                 allowed_commands: list[str] | None = None,
                 extra_env: dict[str, str] | None = None,
                 mirror_runtime=None,
                 path_autofix: bool = False,
                 review_cfg: ReviewConfig | None = None,
                 local_debug: LocalDebugConfig | None = None,
                 commit_and_merge: bool = False,
                 git_author: tuple[str, str] | None = None,
                 risk_approval_cfg: RiskApprovalConfig | None = None,
                 approval_providers: dict | None = None,
                 approvers: dict | None = None,
                 operation_policy=None,
                 exec_sandbox=None,
                 transactional_sandbox=None,
                 code_graph=None,
                 replan_cfg=None,
                 harnesses: dict | None = None,
                 *,
                 agent_profiles: dict[str, AgentProfileConfig] | None = None,
                 global_tools: ToolsConfig | None = None,
                 config_generation: int = 0,
                 generation_provider=None,
                 config_provider=None) -> None:
        self.project = project
        # 热重载：调度器注入当前配置代际与读取器。任务收尾判定（QA 轮数/
        # 审查轮数）据此读最新配置；任务边界用代际判断是否让出给重建。
        self._config_generation = int(config_generation or 0)
        self._generation_provider = generation_provider
        self._config_provider = config_provider
        self.skills_base = skills_base  # 技能库根目录（配置目录/skills）；None 表示无技能
        self.state_dir = Path(state_dir) if state_dir else claims_state_dir()
        self.approval_providers = dict(approval_providers or {})
        self.approvers = dict(approvers or {})
        self.operation_policy = operation_policy
        self.exec_sandbox = exec_sandbox
        self.transactional_sandbox = transactional_sandbox
        self.code_graph_cfg = code_graph
        self.replan_cfg = replan_cfg
        self.harnesses = dict(harnesses or {})
        # 任务指纹/租约（V1-R2）：默认与 config.yaml 同级 state/，测试可传临时目录
        self.claims = ProjectClaims(project, self.state_dir)
        try:
            self.claims.cleanup_expired()
        except Exception:  # noqa: BLE001 — 清理失败不阻断启动（TTL 仍会拦截）
            get_logger(f"agent.{project.name}").warning(
                "清理过期租约失败（忽略）", exc_info=True)
        try:  # Phase 1：进程被杀残留的批次共享剪贴板按 TTL 兜底回收
            from orcsy.runtime.session_bus import prune_expired
            prune_expired(self.claims.state_dir)
        except Exception:  # noqa: BLE001 — 清理旁路
            get_logger(f"agent.{project.name}").warning(
                "清理过期批次共享剪贴板失败（忽略）", exc_info=True)
        # 预算软停状态：项目当日预算用尽时置位，供看板/日志解释
        self.budget_paused = False
        self.budget_day: dict = {}
        # 熔断暂停（V1-R4）：项目级连续失败/失败率触发的停机原因
        self.pause_reason = ""
        self.review_cfg = review_cfg or ReviewConfig()
        self.local_debug = local_debug or LocalDebugConfig()
        self.commit_and_merge = bool(commit_and_merge)
        self.git_author = git_author or None
        self.risk_approval_cfg = risk_approval_cfg
        self.review_llm = resolve_review_llm(self.review_cfg, project.review_llm,
                                             context=f"项目 {project.name} 的 review_llm")
        if self.review_llm is not None:
            # 运行时守卫的第一道：构造时即比对（互斥校验与执行器一致）
            from orcsy.config import assert_review_model_distinct
            try:
                assert_review_model_distinct(llm, self.review_llm,
                                             context=f"项目 {project.name} 的 review")
            except ValueError as e:
                get_logger(f"agent.{project.name}").warning(
                    "审查模型互斥守卫：%s（审查将跳过）", e)
                self.review_llm = None

        tx_enabled = bool(self.transactional_sandbox
                          and getattr(self.transactional_sandbox, "enabled", False))
        # ORC-02：所有共享分支写入共用同一把合并锁与单写协调器
        from orcsy.runtime.candidates import MergeCoordinator
        self.merge_lock = threading.Lock()
        self.merge_coordinator = MergeCoordinator(
            self.project.path / self.project.tasks_dir, lock=self.merge_lock)
        self.executor = TaskExecutor(project, llm, tools=tools,
                                     permission_mode=permission_mode,
                                     permission_timeout_minutes=permission_timeout_minutes,
                                     allowed_commands=allowed_commands,
                                     extra_env=extra_env,
                                     mirror_runtime=mirror_runtime,
                                     path_autofix=path_autofix,
                                     review_cfg=self.review_cfg,
                                     review_llm=self.review_llm,
                                     local_debug=self.local_debug,
                                     commit_and_merge=commit_and_merge,
                                     git_author=git_author,
                                     risk_approval_cfg=self.risk_approval_cfg,
                                     approval_providers=self.approval_providers,
                                     approvers=self.approvers,
                                     risk_approval_state_dir=self.state_dir,
                                     operation_policy=self.operation_policy,
                                     exec_sandbox=self.exec_sandbox,
                                     transactional_sandbox=self.transactional_sandbox,
                                     code_graph=self.code_graph_cfg,
                                     runner=project.runner,
                                     harness_spec=(self.harnesses.get(project.harness)
                                                   if project.runner == "external" else None),
                                     harness_id=(project.harness
                                                 if project.runner == "external" else ""),
                                     # external / 事务沙盒必须隔离：自动开每任务
                                     # worktree；无 Git 时运行期会明确跳过/拒绝
                                     worktree_isolation=(
                                         True if (project.runner == "external"
                                                  or tx_enabled) else None),
                                     per_task_worktree=(
                                         project.runner == "external" or tx_enabled),
                                     merge_lock=self.merge_lock,
                                     merge_coordinator=self.merge_coordinator,
                                     skills_base=skills_base,
                                     claims=self.claims)
        self.log = get_logger(f"agent.{project.name}")

        # 项目小组（多模型协同模式）初始化
        self.team_cfg = project.team
        self.team_enabled = bool(self.team_cfg and self.team_cfg.enabled)
        self._active_lock = threading.Lock()
        # 任务审批门串行锁：调度线程「领取→标 in_progress」与 Web 线程「发起/响应
        # 审批」共用（按任务目录共享，看板的 Agent 实例拿到的是同一把），避免
        # 人工挂起与调度器刚领走互相覆盖状态
        self._gate_lock = task_approval_mod.gate_lock(self.tasks_dir)
        self.active_roles: dict[str, str] = {}  # task_id -> member_id
        self.members: dict[str, dict] = {}
        self.team_roles_meta: dict[str, dict] = {}
        self.member_executors: dict[str, TaskExecutor] = {}

        if self.team_enabled and self.team_cfg is not None:
            gt = global_tools if global_tools is not None else ToolsConfig(enabled=dict(tools or {}))
            self.members = resolve_project_team_members(project, agent_profiles or {}, llm, gt)
            self.team_roles_meta = {
                mid: {
                    "name": m["name"],
                    "role": m["role"],
                    "icon": m["icon"],
                    "description": m["description"],
                    "produces_code": m["produces_code"],
                }
                for mid, m in self.members.items()
            }
            from orcsy.config import assert_review_model_distinct
            for mid, m in self.members.items():
                mem_review_llm = resolve_review_llm(
                    self.review_cfg, project.review_llm,
                    context=f"项目 {project.name} 成员 {mid} 的 review_llm",
                )
                if mem_review_llm is not None:
                    try:
                        assert_review_model_distinct(
                            m["llm"], mem_review_llm,
                            context=f"项目 {project.name} 成员 {mid} 的 review",
                        )
                    except ValueError as e:
                        self.log.warning("成员 %s 审查模型互斥守卫：%s（该成员跳过审查）", mid, e)
                        mem_review_llm = None

                extra_sys = build_role_prompt_extra(
                    m["role"],
                    m["name"],
                    self.team_roles_meta,
                    allow_test_scripts=m["allow_test_scripts"],
                    extra_prompt=m["extra_prompt"],
                )
                self.member_executors[mid] = TaskExecutor(
                    project,
                    m["llm"],
                    tools=m["tools"],
                    permission_mode=permission_mode,
                    permission_timeout_minutes=permission_timeout_minutes,
                    allowed_commands=allowed_commands,
                    extra_env=extra_env,
                    mirror_runtime=mirror_runtime,
                    path_autofix=path_autofix,
                    review_cfg=self.review_cfg,
                    review_llm=mem_review_llm,
                    local_debug=self.local_debug,
                    commit_and_merge=commit_and_merge,
                    git_author=git_author,
                    risk_approval_cfg=self.risk_approval_cfg,
                    approval_providers=self.approval_providers,
                    approvers=self.approvers,
                    risk_approval_state_dir=self.state_dir,
                    operation_policy=self.operation_policy,
                    exec_sandbox=self.exec_sandbox,
                    transactional_sandbox=self.transactional_sandbox,
                    code_graph=self.code_graph_cfg,
                    runner=m.get("runner") or "builtin",
                    harness_spec=(self.harnesses.get(m.get("harness") or "")
                                  if (m.get("runner") or "builtin") == "external" else None),
                    harness_id=(m.get("harness") or ""
                                if (m.get("runner") or "builtin") == "external" else ""),
                    worktree_isolation=True,
                    per_task_worktree=True,
                    produces_code=m["produces_code"],
                    team_role=m["role"],
                    agent_name=m["name"],
                    team_roles=self.team_roles_meta,
                    max_split_depth=self.team_cfg.max_split_depth,
                    max_agent_turns=m["max_turns"],
                    extra_system_prompt=extra_sys,
                    merge_lock=self.merge_lock,
                    merge_coordinator=self.merge_coordinator,
                    skills_base=skills_base,
                    claims=self.claims,
                )

    @property
    def tasks_dir(self) -> Path:
        return self.project.path / self.project.tasks_dir

    def _select_member_for_task(self, task: Task) -> tuple[str, TaskExecutor] | None:
        """为任务匹配执行者（单兵模式返回 ('', self.executor)；小组模式按角色路由）。"""
        if not self.team_enabled:
            if task.assignee and task.assignee != self.project.name:
                self.log.debug("任务 %s 指派给 %s，跳过", task.id, task.assignee)
                return None
            return "", self.executor

        assignee = (task.assignee or "").strip()
        if assignee and assignee != self.project.name:
            ex = self.member_executors.get(assignee)
            if ex is None:
                self.log.debug("任务 %s 指派的角色 %s 未启用或不在小组内，跳过", task.id, assignee)
                return None
            return assignee, ex

        # 未指派（或指派为项目名）的原始需求：优先派给 PM 拆解
        pm_id = next((mid for mid, m in self.members.items() if m["role"] == "pm"), None)
        if pm_id and task.split_depth == 0:
            return pm_id, self.member_executors[pm_id]

        # 无 PM 或已是子任务：按 fallback_role → 标签匹配 → 单一非 PM 成员兜底
        fb = (self.team_cfg.fallback_role or "").strip() if self.team_cfg else ""
        if fb and fb in self.member_executors:
            return fb, self.member_executors[fb]
        for lbl in task.labels:
            if lbl in self.member_executors:
                return lbl, self.member_executors[lbl]
        non_pm = [mid for mid, m in self.members.items() if m["role"] != "pm"]
        if len(non_pm) == 1:
            mid = non_pm[0]
            return mid, self.member_executors[mid]
        self.log.debug("任务 %s 缺少 assignee 且无 PM/兜底角色可认领，等待指派", task.id)
        return None

    def _live_project_cfg(self) -> ProjectConfig:
        """从调度器当前配置取本项目（保存后立即是新值），失败退回构造时快照。"""
        provider = self._config_provider
        if provider is not None:
            try:
                cfg = provider()
            except Exception:  # noqa: BLE001 — 读取失败不拖垮任务
                cfg = None
            for p in getattr(cfg, "projects", []) or []:
                if p.name == self.project.name:
                    return p
        return self.project

    def _live_team_cfg(self):
        """当前生效的小组配置；未启用小组时返回 None。"""
        team = getattr(self._live_project_cfg(), "team", None)
        if team is not None and getattr(team, "enabled", False):
            return team
        return None

    def _max_qa_rounds(self) -> int:
        """QA 最大回归轮数：任务收尾判定时读取，改配置无需重启/等下一轮。"""
        team = self._live_team_cfg()
        return int(team.max_qa_rounds) if team is not None else 3

    def _config_changed(self) -> bool:
        """配置代际是否已变化：用于任务边界让出，触发调度器重建 Agent。"""
        provider = self._generation_provider
        if provider is None:
            return False
        try:
            return int(provider()) != self._config_generation
        except Exception:  # noqa: BLE001
            return False

    def _run_member_task(self, task: Task, member_id: str, executor: TaskExecutor,
                         guide: str, skills: list[Skill]) -> tuple[Task, str, TaskResult]:
        if member_id:
            with self._active_lock:
                self.active_roles[task.id] = member_id
        hb = None
        claim_id = getattr(task, "claim_id", None)
        if claim_id:
            try:
                hb = self.claims.start_heartbeat(task.id, claim_id)
            except Exception:  # noqa: BLE001 — 心跳失败由 TTL 兜底
                self.log.warning("任务 %s 租约心跳启动失败（忽略）", task.id, exc_info=True)
        try:
            res = executor.run_task(task, guide, skills)
            return task, member_id, res
        finally:
            self.claims.stop_heartbeat(hb)
            if member_id:
                with self._active_lock:
                    self.active_roles.pop(task.id, None)

    def _cleanup_session_bus(self, task: Task) -> None:
        """任务终态回写后检查批次：整批无未完成任务则物理删除共享剪贴板。"""
        try:
            from orcsy.runtime.session_bus import cleanup_if_finished
            cleanup_if_finished(self.project, self.claims.state_dir, task,
                                tasks_dir=self.tasks_dir)
        except Exception:  # noqa: BLE001 — 清理旁路
            self.log.warning("清理批次共享剪贴板失败（忽略）", exc_info=True)

    def _release_claim(self, task: Task) -> None:
        """任务已回写完毕：清续跑标记并释放租约（两步都失败不阻断调度）。"""
        try:
            set_task_file_resume(task.path, False)
        except Exception:  # noqa: BLE001 — 已归档时文件可能已移走
            pass
        try:
            self.claims.clear_resume(task.id)
        except Exception:  # noqa: BLE001
            self.log.warning("清理任务 %s 续跑标记失败（忽略）", task.id, exc_info=True)
        try:
            self.claims.release(task.id, getattr(task, "claim_id", None))
        except Exception:  # noqa: BLE001 — 过期租约由 TTL 回收
            self.log.warning("释放任务 %s 租约失败（忽略）", task.id, exc_info=True)

    def _record_health(self, task: Task, result: TaskResult) -> None:
        """把任务结果计入项目健康事件（V1-R4 熔断依据）。"""
        try:
            st = record_task_result(self.project.name, task.id, result)
            if st.get("paused") and str(st.get("paused_by") or "") == "auto":
                self.log.warning("项目触发熔断：%s", st.get("pause_reason"))
        except Exception:  # noqa: BLE001 — 健康统计是旁路
            self.log.warning("熔断健康事件记录失败（忽略）", exc_info=True)

    def scan_and_work(self) -> list[TaskResult]:
        """执行一轮扫描与任务处理（支持依赖就绪门控、小组波次并行与周期内链式推进）。"""
        log = self.log
        if not self.project.path.is_dir():
            log.error("项目目录不存在：%s，跳过", self.project.path)
            return []

        # 任务审批超时：独立于预算/熔断（项目暂停时超时也要照常处理）
        try:
            timed_out = task_approval_mod.apply_timeouts(self)
        except Exception:  # noqa: BLE001 — 审批超时处理失败不阻断调度
            log.warning("处理审批超时失败（忽略）", exc_info=True)
            timed_out = []
        if timed_out:
            log.info("%d 个任务的审批超时已处理：%s", len(timed_out), ", ".join(timed_out))

        # 预算软停：项目当日 token 用尽 → 本轮不领取新任务；
        # 正在执行的任务不受影响（由各自的任务级硬闸负责）
        try:
            exhausted, day = project_budget_exhausted(self.project.name)
            self.budget_paused = bool(exhausted)
            self.budget_day = day or {}
            if exhausted:
                log.warning("项目今日 token 预算已用尽（%s/%s），本轮不领取新任务",
                            day.get("total_tokens"),
                            get_budget_config().max_tokens_per_project_per_day)
                return []
        except Exception:  # noqa: BLE001 — 预算判断失败不阻断调度
            log.warning("预算软停判断失败（忽略）", exc_info=True)
            self.budget_paused = False

        # 熔断停机（V1-R4）：项目处于暂停态时不领取新任务
        try:
            paused = project_pause_status(self.project.name)
            self.pause_reason = str(paused.get("pause_reason") or "")
            if paused.get("paused"):
                log.warning("项目处于熔断暂停：%s（看板可人工恢复）",
                            self.pause_reason or "未知原因")
                return []
        except Exception:  # noqa: BLE001 — 状态读取失败不阻塞调度
            log.warning("熔断状态判断失败（忽略）", exc_info=True)
            self.pause_reason = ""

        # 补审扫描前置：先把进程中断/审查 error 的 review_pending 任务收尾，
        # 再领取新任务。这类任务 WIP 已落、只差审查，不应被一个长任务堵住，
        # 也不应长期以 in_progress 出现在看板上。
        results: list[TaskResult] = []
        try:
            results.extend(self._rescan_pending_reviews())
        except Exception:  # noqa: BLE001 — 补审失败不阻断新任务派发
            log.warning("补审扫描失败（忽略）", exc_info=True)

        guide = self._load_guide()
        skills = self._load_skills()
        total_claimed = 0

        if self.team_enabled and self.team_cfg is not None:
            step_limit = (
                max(1, max(self.project.max_tasks_per_cycle, self.team_cfg.max_chain_steps_per_cycle))
                if self.team_cfg.chain_within_cycle
                else max(1, self.project.max_tasks_per_cycle)
            )
        else:
            step_limit = max(1, self.project.max_tasks_per_cycle)

        errors_written = False
        while total_claimed < step_limit:
            # 配置在任务执行期间被保存：当前任务已收尾，不再用旧 Agent 领下一个，
            # 立即让出给调度器重建（run_cycle 会在同一周期内续跑新配置）。
            if self._config_changed():
                self.log.info("检测到配置变更，结束本轮剩余派发，等待重建 Agent 后续跑")
                break
            # 本轮中途触发熔断（刚回写的失败）→ 立即停止领取后续任务
            try:
                paused = project_pause_status(self.project.name)
                self.pause_reason = str(paused.get("pause_reason") or "")
                if paused.get("paused"):
                    log.warning("项目已熔断暂停，停止本轮后续派发：%s",
                                self.pause_reason or "未知原因")
                    break
            except Exception:  # noqa: BLE001
                log.warning("熔断状态复查失败（忽略）", exc_info=True)
            tasks, errors = scan_tasks(self.tasks_dir)
            if errors and not errors_written:
                for t in errors:
                    log.warning("任务文件解析失败 %s：%s", t.id, t.error)
                self._write_back_errors(errors)
                errors_written = True

            if not tasks:
                if total_claimed == 0:
                    log.info("没有可执行的 open 任务")
                break

            all_statuses, done_ids = collect_task_statuses(self.tasks_dir)
            ready_candidates: list[tuple[Task, str, TaskExecutor]] = []
            gated: list[str] = []
            for task in tasks:
                if bool(getattr(task, "review_pending", False)):
                    # 待补审任务只差审查（WIP 已落），绝不能当普通 open 任务重跑
                    # 执行 Agent；补审扫描（本函数开头/结尾）负责收尾。
                    log.debug("任务 %s 待补审（review_pending），跳过执行", task.id)
                    continue
                dep_info = evaluate_task_dependencies(task, all_statuses, done_ids)
                if dep_info["dep_state"] != "ready":
                    blockers = "、".join(
                        f"{d['id']}({d['status']})"
                        for d in dep_info["blocking_deps"]) or "无"
                    log.debug("任务 %s 依赖未就绪（%s），跳过（未满足：%s）",
                              task.id, dep_info["dep_state"], blockers)
                    continue
                # 任务级人类审批门（roadmap #12）：需要审批的任务在此挂起，
                # 本轮不领取、不建 worktree、不调用模型
                try:
                    if task_approval_mod.gate_if_needed(self, task):
                        gated.append(task.id)
                        continue
                except Exception:  # noqa: BLE001 — 闸门异常按不拦截处理
                    log.warning("任务 %s 审批闸门检查失败（忽略）", task.id, exc_info=True)
                picked = self._select_member_for_task(task)
                if picked is None:
                    continue
                mid, ex = picked
                ready_candidates.append((task, mid, ex))

            if gated:
                log.info("发现需要人工审批的任务，已挂起等待看板处理：%s", ", ".join(gated))
            if not ready_candidates:
                if total_claimed == 0:
                    log.info("发现 %d 个 open 任务，但当前无依赖就绪且匹配角色的待领任务", len(tasks))
                break

            remaining = step_limit - total_claimed
            can_parallel = (
                self.team_enabled
                and self.team_cfg is not None
                and self.team_cfg.execution_mode == "parallel_worktree"
                and self.executor.probe_git_repo()
                # 含 gitlink/嵌套仓库的项目已回退主工作区模式，必须串行
                and not getattr(self.executor, "gitlinks", None)
            )
            wave: list[tuple[Task, str, TaskExecutor]] = []
            if not can_parallel:
                wave = [ready_candidates[0]]
            else:
                first_t, first_mid, first_ex = ready_candidates[0]
                if not first_ex.produces_code:
                    # 只读/联调角色在主工作区运行，独占当前波次以保证工作区代码视图一致
                    wave = [(first_t, first_mid, first_ex)]
                else:
                    for item in ready_candidates:
                        if len(wave) >= remaining:
                            break
                        if item[2].produces_code:
                            wave.append(item)

            if total_claimed == 0:
                log.info("发现 %d 个 open 任务，本波次领取 %d 个：%s",
                         len(tasks), len(wave),
                         ", ".join(f"{t.id}->{mid or 'default'}" for t, mid, _ in wave))

            # 上次已完成合并但状态未回写（合并后崩溃）：直接归档，不重跑
            pending_wave: list[tuple[Task, str, TaskExecutor]] = []
            for t, mid, ex in wave:
                try:
                    info = self.claims.resume_info(t.id)
                except Exception:  # noqa: BLE001 — 读状态失败按普通任务处理
                    info = {}
                if (str(info.get("stage") or "") != "merged"
                        or not getattr(t, "resume_run", False)):
                    pending_wave.append((t, mid, ex))
                    continue
                expected = str(info.get("fingerprint") or "")
                if expected:
                    try:
                        actual = self.claims.fingerprint(
                            t, model=getattr(ex.llm, "model", ""),
                            agent_key=getattr(ex, "team_role", "") or "",
                            runner=getattr(ex, "runner_key", lambda: "")())
                    except Exception:  # noqa: BLE001 — 读取失败按可归档处理
                        actual = expected
                    if actual != expected:
                        bad = TaskResult(task_id=t.id, outcome="blocked",
                                         role=ex.team_role, agent_name=ex.agent_name)
                        bad.notes = ("stale_lease：任务在合并后、状态回写前被修改，"
                                     "不再自动归档，请人工确认")
                        bad.block_reason = "stale_lease"
                        append_progress(t.path, f"⛔ {bad.notes}")
                        self._write_back_result(t, bad)
                        self._cleanup_session_bus(t)
                        self._release_claim(t)
                        results.append(bad)
                        total_claimed += 1
                        continue
                res = TaskResult(task_id=t.id, outcome="done",
                                 role=ex.team_role, agent_name=ex.agent_name)
                res.summary = "上次执行已完成合并（崩溃恢复），直接归档"
                res.review = ex._skipped_review("崩溃恢复：合并已完成")
                set_task_file_resume(t.path, False)
                self._write_back_result(t, res)
                self._cleanup_session_bus(t)
                self._release_claim(t)
                results.append(res)
                total_claimed += 1
                log.info("任务 %s 上次已完成合并，恢复时直接归档（不重复提交）", t.id)
            wave = pending_wave
            if not wave:
                if total_claimed:
                    continue
                break

            # V1-R2：认领前先拿租约（指纹绑定任务内容/依赖/模型），
            # 已有活跃租约的任务跳过本轮，防止重复派发与重复提交
            claimed_wave: list[tuple[Task, str, TaskExecutor]] = []
            for t, mid, ex in wave:
                try:
                    fp = self.claims.fingerprint(
                        t, model=getattr(ex.llm, "model", ""),
                        agent_key=getattr(ex, "team_role", "") or "",
                        runner=getattr(ex, "runner_key", lambda: "")())
                    claim_id = self.claims.acquire(t.id, fp)
                except Exception:  # noqa: BLE001 — 租约异常按未认领处理（宁可不跑）
                    log.warning("任务 %s 租约获取失败，跳过本轮", t.id, exc_info=True)
                    claim_id = None
                if not claim_id:
                    log.info("任务 %s 已被活跃租约持有或指纹获取失败，跳过本轮", t.id)
                    continue
                t.claim_id = claim_id
                claimed_wave.append((t, mid, ex))
            wave = claimed_wave
            if not wave:
                log.info("本轮候选任务均被活跃租约持有，等待下一轮")
                break

            # 领取到标 in_progress 整段持有审批门锁：期间看板无法把任务挂起；
            # 拿锁后再核一次状态——扫描快照之后被人工挂起（awaiting_approval）/
            # 改状态的任务不再执行，释放租约
            runnable: list[tuple[Task, str, TaskExecutor]] = []
            with self._gate_lock:
                for t, mid, ex in wave:
                    fresh = parse_task_fresh(t.path)
                    if fresh.error or fresh.status != "open":
                        log.info("任务 %s 在领取前状态已变为 %s，本轮不执行",
                                 t.id, fresh.status or "解析失败")
                        self._release_claim(t)
                        continue
                    self._mark_in_progress(t)
                    # 消费审批批准凭证：人类的同意只放行紧接的这一次执行，
                    # 下次再入队（返工/受阻重开）仍会重新触发审批
                    task_approval_mod.consume_grant(t.path)
                    runnable.append((t, mid, ex))
            wave = runnable
            if not wave:
                if total_claimed:
                    continue
                break
            # ORC-02：同一波次并行任务共享 parallel_group，写入候选补丁元数据
            if len(wave) > 1:
                wg = "wave-" + _dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
                for t, _mid, _ex in wave:
                    try:
                        t._parallel_group = wg  # type: ignore[attr-defined]
                    except Exception:  # noqa: BLE001
                        pass

            def _finalize_wave_item(t: Task, res: TaskResult) -> None:
                """单个并行任务一结束就回写，不等待同波其他任务。"""
                nonlocal total_claimed
                self._write_back_result(t, res)
                self._cleanup_session_bus(t)
                self._release_claim(t)
                self._record_health(t, res)
                results.append(res)
                total_claimed += 1

            if len(wave) == 1:
                t, mid, ex = wave[0]
                _t, _mid, res = self._run_member_task(t, mid, ex, guide, skills)
                _finalize_wave_item(t, res)
            else:
                with ThreadPoolExecutor(max_workers=len(wave)) as pool:
                    futs = {
                        pool.submit(self._run_member_task, t, mid, ex, guide, skills):
                            (t, mid, ex)
                        for t, mid, ex in wave
                    }
                    for fut in as_completed(futs):
                        t, mid, ex = futs[fut]
                        try:
                            _t, _mid, res = fut.result()
                        except Exception as e:  # noqa: BLE001 — 单任务异常不能拖垮同波其他任务
                            self.log.exception("任务 %s 并行执行出现未预期异常", t.id)
                            res = TaskResult(
                                task_id=t.id, outcome="blocked",
                                role=getattr(ex, "team_role", ""),
                                agent_name=getattr(ex, "agent_name", ""))
                            res.llm_error = str(e)
                            res.notes = f"并行执行异常：{e}"
                        # 完成即回写：某任务长时间运行时，已完成的兄弟任务
                        # 不应继续显示 in_progress，也不应阻塞下游依赖。
                        _finalize_wave_item(t, res)

            # 单兵模式若未启用小组链式流转：正常按 max_tasks_per_cycle 循环即可；
            # 小组模式关闭 chain_within_cycle 时只推进 1 波次
            if self.team_enabled and self.team_cfg is not None and not self.team_cfg.chain_within_cycle:
                break

        # 补审扫描：审查 error 待重试 / 审查中被强杀的 review_pending 残留，
        # 只重跑审查不重跑任务（审查默认关闭时 pending 标记不会产生，天然空转）
        results.extend(self._rescan_pending_reviews())
        return results


__all__ = [
    "AgentCoreMixin",
]
