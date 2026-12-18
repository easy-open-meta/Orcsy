"""项目 Agent：负责一个项目的完整任务循环。

每轮 scan()：
1. 读取项目的 AGENT.md 指引（缺失时使用默认指引并告警）；
2. 扫描 tasks/ 目录，解析所有任务，按优先级排序；
3. 依次领取前 N 个 open 任务（尊重 assignee），交给 TaskExecutor 执行；
4. 依据执行结果回写任务文件状态（status / result 节）；审查门开启时任务
   完成先经独立审查 agent 合并前审查，通过才归档到 done/。
"""

from __future__ import annotations

import datetime as _dt
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .config import (
    AgentProfileConfig,
    LocalDebugConfig,
    ProjectConfig,
    ReviewConfig,
    RiskApprovalConfig,
    ToolsConfig,
    resolve_project_team_members,
    resolve_review_llm,
    resolve_review_rounds,
)
from .budget import get_budget_config, project_budget_exhausted
from .claims import ProjectClaims, claims_state_dir
from .resilience import project_pause_status, record_task_result
from .executor import TaskExecutor, TaskResult
from .logging_setup import get_logger
from .prompts import build_role_prompt_extra
from .skills import Skill, load_skills, skills_for_project
from .task_model import (
    Task,
    _parse_frontmatter,
    append_progress,
    append_task_dependencies,
    collect_task_statuses,
    evaluate_task_dependencies,
    increment_task_file_qa_round,
    increment_task_file_review_round,
    parse_task_file,
    scan_tasks,
    set_task_file_block_reason,
    set_task_file_block_notes,
    set_task_file_resume,
    set_task_file_review_pending,
    set_task_file_status,
)
from . import task_approval as task_approval_mod
from .templates import default_guide

# 回写到任务文件的结果节
_RESULT_HEADING = "## Agent 处理结果"
# 系统结果节标记：带标记的精确保留/替换，避免旧实现按「到下一个 ## 标题」
# 删除时把夹在结果节与下一个标题之间的原始任务正文一起吃掉（2026-12-09）。
_RESULT_START = "<!-- orcsy:agent-result:start -->"
_RESULT_END = "<!-- orcsy:agent-result:end -->"


def _strip_result_section(body: str) -> str:
    """移除旧结果节：带标记的精确删除；旧格式只删标题后的连续列表块。

    旧格式没有结束标记，旧实现用 ``.*?(?=\\n## |\\Z)`` 删到下一个标题，
    会把「结果节 → 下一个标题」之间的纯文本正文（PM 创建任务的标题/范围）
    一并删掉。这里对无标记的旧结果节只消费连续的列表/表格/缩进行，遇到
    正文段落立即停止，优先保住任务正文。
    """
    marked = re.compile(
        re.escape(_RESULT_START) + r".*?" + re.escape(_RESULT_END) + r"\n?",
        re.DOTALL)
    if _RESULT_START in body:
        return marked.sub("", body, count=1)
    lines = body.splitlines(keepends=True)
    out: list[str] = []
    i = 0
    while i < len(lines):
        if lines[i].strip() == _RESULT_HEADING:
            i += 1
            # 只认「结果节」的固定形态（首行 `- 时间：`）；否则仅移除标题行，
            # 避免把以列表开头的任务正文（如验收清单）误当旧结果删掉。
            j = i
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and lines[j].strip().startswith("- 时间："):
                i = j
                # 生成的结果节是连续行（空行即与正文的分界）；吃到空行/标题为止，
                # 这样以列表开头的任务正文（前面有空行分隔）不会被误删。
                while i < len(lines):
                    s = lines[i].strip()
                    if not s or s.startswith("#"):
                        break
                    i += 1
            continue
        out.append(lines[i])
        i += 1
    return "".join(out)


def _result_block(result_section: str) -> str:
    """系统结果节（带起止标记，供下一次精确替换）。"""
    return (f"{_RESULT_START}\n{_RESULT_HEADING}\n\n"
            f"{result_section.strip()}\n\n{_RESULT_END}\n")

# 审查结论节（通过/不通过共用；问题清单逐条列在其下）
_REVIEW_HEADING = "## 审查结果"
_CI_HEADING = "## CI 门禁结果"
_QUALITY_HEADING = "## 质量门结果"
_SECURITY_HEADING = "## 安全审查结果"

# 合入前风险审批节（仅实际触发审批的任务写，避免日常噪音）
_RISK_HEADING = "## 风险审批"
# 审查模型确定性错误（鉴权/配额/模型名/请求非法）：重试不会自愈，直接转人工
_PERMANENT_REVIEW_ERROR_RE = re.compile(r"HTTP\s+(?:400|401|403|404)\b")

_FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)


def _now_str() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d %H:%M")


def parse_task_fresh(path: Path) -> Task:
    """实时解析单个任务文件（补审扫描用）：扫描间隔内文件可能已被改写。"""
    return parse_task_file(path)


def recover_interrupted_tasks(project: ProjectConfig,
                              claims: ProjectClaims | None = None) -> list[str]:
    """进程启动时恢复上次意外退出遗留的 in_progress 任务。

    强杀/断电等场景下任务文件停在 in_progress，而扫描只认 open——不处理
    就永远卡死。这里把遗留任务重置为 open 重新入队，并在「执行进度」节
    写入中断说明（最后活动时间取自文件 mtime，即最后一次进度落盘时刻）。
    返回被重置的任务 ID 列表。只在进程启动时调用一次（配置热重载不触发，
    避免误伤正在执行中的任务）。

    review_pending=true 的任务跳过：那是「已完成、WIP 提交已落、审查门未出
    结论」的残留——交给补审扫描只重跑审查，不整任务重跑（否则执行 Agent 的
    token 白烧一遍）。

    V1-R2：若租约状态里有续跑标记（WIP 提交已落 / 审查阶段中断），保留
    worktree 成果，写 resume_run=true 让下次执行续跑而不是从头重放。
    """
    tasks_dir = project.path / project.tasks_dir
    if not tasks_dir.is_dir():
        return []
    reset: list[str] = []
    for path in sorted(tasks_dir.glob("*.md")):
        try:
            meta, _ = _parse_frontmatter(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        if str(meta.get("status") or "").strip().lower() != "in_progress":
            continue
        task_id = path.stem
        if bool(meta.get("review_pending", False)):
            # 审中止残留：WIP 已落，只差补审。状态回到 open（扫描会因
            # review_pending 跳过执行），由补审扫描接续；不再长期冒充
            # 「执行中」让看板误以为任务还在跑。
            if set_task_file_status(path, "open"):
                append_progress(
                    path,
                    "**进程意外退出，审查未出结论**：已重置为待办，等待补审扫描"
                    "（只重跑审查，不重跑执行 Agent）。")
                try:
                    from .task_state import update_state
                    update_state(
                        tasks_dir, task_id, status="open",
                        phase="review_interrupted",
                        summary="Process interrupted before review concluded; pending re-review",
                        resume=True)
                except Exception:  # noqa: BLE001 — 状态外化旁路
                    pass
                reset.append(task_id)
            continue
        try:
            last = _dt.datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        except OSError:
            last = "未知时间"
        resumed = False
        if claims is not None:
            try:
                resumed = claims.has_resume(task_id)
            except Exception:  # noqa: BLE001 — 租约状态读失败按普通中断处理
                get_logger(f"agent.{project.name}").warning(
                    "读取续跑标记失败（按普通中断处理）", exc_info=True)
        if resumed:
            set_task_file_resume(path, True)
            append_progress(
                path,
                f"**进程意外退出，任务被中断**（最后活动 {last}）。"
                "检测到中断前已产生 WIP 提交/审查成果：worktree 已保留，"
                "重新入队后从现有成果继续，不从头重放。")
        else:
            set_task_file_resume(path, False)
            append_progress(
                path,
                f"**进程意外退出，任务被中断**（最后活动 {last}）。"
                "已重置为待办重新执行；git 项目 worktree 里未提交的改动会在下次执行时重置丢弃。")
        if claims is not None:
            try:
                claims.release(task_id)
            except Exception:  # noqa: BLE001 — 过期租约由 TTL 自然回收
                get_logger(f"agent.{project.name}").warning(
                    "释放中断任务租约失败（忽略）", exc_info=True)
        if set_task_file_status(path, "open"):
            try:
                from .task_state import update_state
                update_state(
                    tasks_dir, task_id, status="open", phase="interrupted",
                    summary=(
                        f"Run interrupted (last activity {last}); "
                        + ("resume preserved artifacts" if resumed else "queued for fresh execution")),
                    resume=resumed)
            except Exception:  # noqa: BLE001 — 状态外化旁路
                pass
            reset.append(task_id)
    return reset


class ProjectAgent:
    """一个项目一个实例；scan() 由调度器周期性调用。"""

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
            from .session_bus import prune_expired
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
            from .config import assert_review_model_distinct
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
        from .candidates import MergeCoordinator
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
            from .config import assert_review_model_distinct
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

    # ---- 对外 ----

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

    # ---- 热重载：判定时读取最新配置 ---------------------------------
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
            from .session_bus import cleanup_if_finished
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

    # ---- 审查补扫 ----

    def _rescan_pending_reviews(self) -> list[TaskResult]:
        """重审 tasks/ 内 review_pending=true 的任务（不重跑执行 Agent）。

        覆盖：审查调用失败待重试、进程在「WIP 提交后、审查结论前」被杀的
        残留。审查未启用时按 skipped 出结论并归档（理论上不该有 pending，
        兜底清队）。本轮任务额度不含补审——审查是收尾动作，不挤占新任务。
        """
        if not self.tasks_dir.is_dir():
            return []
        pending: list[Task] = []
        for path in sorted(self.tasks_dir.glob("*.md")):
            try:
                t = parse_task_fresh(path)
            except OSError:
                continue
            if t.error or not t.review_pending:
                continue
            pending.append(t)
        if not pending:
            return []
        results: list[TaskResult] = []
        for task in pending:
            self.log.info("补审任务 %s（review_pending，重跑审查不重跑任务）", task.id)
            result = self._review_pending_task(task)
            if result is not None:
                self._write_back_result(task, result)
                self._cleanup_session_bus(task)
                self._release_claim(task)
                self._record_health(task, result)
                results.append(result)
        return results

    def _review_pending_task(self, task: Task) -> TaskResult | None:
        """对 pending 任务只执行审查门并落结果；返回合成 TaskResult 或 None。"""
        ex = self.executor
        if self.team_enabled and task.assignee and task.assignee in self.member_executors:
            ex = self.member_executors[task.assignee]

        # V1-R2：补审前校验指纹——WIP 提交后任务正文被改过，旧成果不能直接合并
        if ex.claims is not None:
            try:
                info = ex.claims.resume_info(task.id)
                expected = str(info.get("fingerprint") or "")
                if expected:
                    actual = ex.claims.fingerprint(
                        task, model=getattr(ex.llm, "model", ""),
                        agent_key=ex.team_role or "",
                        runner=getattr(ex, "runner_key", lambda: "")())
                    if actual != expected:
                        set_task_file_review_pending(task.path, False)
                        msg = ("stale_lease：任务在等待审查期间被修改，"
                               "旧 WIP 成果不再与当前任务一致，已阻断合并")
                        append_progress(task.path, f"⛔ {msg}")
                        bad = TaskResult(task_id=task.id, outcome="blocked",
                                         role=ex.team_role, agent_name=ex.agent_name)
                        bad.notes = msg
                        bad.block_reason = "stale_lease"
                        return bad
            except Exception:  # noqa: BLE001 — 校验失败不阻断补审（保守放行）
                self.log.warning("补审指纹校验失败（忽略）", exc_info=True)

        # 审查根必须与任务实际执行模式一致：含嵌套仓库（gitlink）的项目会
        # 回退主工作区、只读角色也不走 worktree，此时 `.worktree-arranger`
        # 可能从未创建。若仍用它当审查根，工具会全体报「目录不存在」，
        # 把环境故障误判成审查不通过（实测空转 23 轮后把任务卡成 blocked）。
        if not ex.uses_isolated_worktree():
            return self._review_pending_workspace(task, ex)

        if ex.review_llm is None:
            self.log.info("审查未启用，任务 %s 进入补审合入门禁", task.id)
            set_task_file_review_pending(task.path, False)
            if ex.project.premerge_test_enabled:
                wt_path = ex._task_worktree(task)
                branch = ex._task_branch(task)
                result = TaskResult(task_id=task.id, outcome="blocked",
                                    role=ex.team_role, agent_name=ex.agent_name)
                merged = ex._merge_with_premerge(task, result, branch, wt_path)
                if merged is True:
                    result.outcome = "done"
                    ex.remove_worktree(wt_path=wt_path, branch=branch if ex.per_task_worktree else None)
                return result
            self._archive_task(task, review_note="审查未执行（审查已停用，兜底放行）")
            done_result = TaskResult(task_id=task.id, outcome="done",
                                     role=ex.team_role, agent_name=ex.agent_name)
            self._alert_event(
                "task_done", task, done_result,
                headline=f"任务已完成（审查未执行，兜底放行）：{task.title}")
            return None

        wt_path = ex._task_worktree(task)
        branch = ex._task_branch(task)
        base_branch = ex._base_branch()
        result = TaskResult(task_id=task.id, outcome="blocked",
                            role=ex.team_role, agent_name=ex.agent_name)
        # 补审重跑前先过 CI 门禁与确定性质量门：失败直接复用返工闭环
        repo = None
        if ex.is_git_repo:
            from .git_ops import Git
            repo = Git(wt_path)
        ci_review = ex._run_ci_gate(task, wt_path, repo, result)
        if ci_review is not None:
            result.review = ci_review
            set_task_file_review_pending(task.path, False)
            return result
        quality_review = ex._run_quality_gate(task, wt_path, repo, result, base_branch)
        if quality_review is not None:
            result.review = quality_review
            set_task_file_review_pending(task.path, False)
            return result
        review = ex._run_review(task, task.path, wt_path=wt_path,
                                base_branch=base_branch, work_branch=branch,
                                ci_summary=ex._gate_summary_text(result, "ci"),
                                quality_summary=ex._gate_summary_text(result, "quality"))
        result.review = review
        set_task_file_review_pending(task.path, False)
        self._record_review_usage(task, review,
                                  role=ex.team_role, agent_name=ex.agent_name)
        ex._record_review_artifact(review)
        if review.verdict == "pass":
            result.outcome = "done"
            merged = ex._merge_with_premerge(task, result, branch, wt_path)
            if merged is not True:
                result.outcome = "blocked"
                if merged is False:
                    result.notes = (result.notes or "") + "审查通过但合并失败，需人工介入"
            else:
                ex.remove_worktree(wt_path=wt_path, branch=branch if ex.per_task_worktree else None)
        # fail/error：outcome=blocked，交 _write_back_result 按 verdict 分派
        return result

    def _review_pending_workspace(self, task: Task,
                                  ex: TaskExecutor) -> TaskResult | None:
        """工作区模式的补审：审查根=项目主目录，通过即归档（无可合并分支）。

        对应嵌套仓库（gitlink）回退主工作区、或执行器未开启 worktree 隔离的
        任务。与 `_review_non_git` 同语义：不提交、不合并，改动留在主工作区；
        因此审查根必须是 project.path，而不是不存在的 `.worktree-arranger`。
        """
        root = Path(ex.project.path)
        result = TaskResult(task_id=task.id, outcome="blocked",
                            role=ex.team_role, agent_name=ex.agent_name)
        ci_review = ex._run_ci_gate(task, root, None, result)
        if ci_review is not None:
            result.review = ci_review
            set_task_file_review_pending(task.path, False)
            return result
        quality_review = ex._run_quality_gate(task, root, None, result)
        if quality_review is not None:
            result.review = quality_review
            set_task_file_review_pending(task.path, False)
            return result
        if ex.review_llm is None:
            self.log.info("审查未启用，工作区任务 %s 补审直接归档", task.id)
            set_task_file_review_pending(task.path, False)
            self._archive_task(task, review_note="审查未执行（审查已停用，兜底放行）")
            done_result = TaskResult(task_id=task.id, outcome="done",
                                     role=ex.team_role, agent_name=ex.agent_name)
            self._alert_event(
                "task_done", task, done_result,
                headline=f"任务已完成（审查未执行，兜底放行）：{task.title}")
            return None
        append_progress(task.path, "🔍 独立审查开始（合并前，工作区模式补审）")
        review = ex._run_review_non_git(
            task, ci_summary=ex._gate_summary_text(result, "ci"),
            quality_summary=ex._gate_summary_text(result, "quality"))
        result.review = review
        set_task_file_review_pending(task.path, False)
        self._record_review_usage(task, review,
                                  role=ex.team_role, agent_name=ex.agent_name)
        ex._record_review_artifact(review)
        if review.verdict == "pass":
            ok, reason = ex._verify_claim(task)
            if not ok:
                result.block_reason = "stale_lease"
                msg = (f"stale_lease：{reason}（任务内容或占用者已变化），"
                       "本次审查通过但不归档；改动保留在主工作区供人工处理")
                result.notes = (result.notes + "\n" if result.notes else "") + msg
                append_progress(task.path, f"⛔ {msg}")
                return result
            result.outcome = "done"
            ex._record_workspace_diff()
            ex._note_nested_repo_commit(task)
        # fail/error：outcome=blocked，交 _write_back_result 按 verdict 分派
        return result

    # ---- 内部 ----

    def _load_guide(self) -> str:
        guide_path = self.project.path / self.project.guide_file
        try:
            content = guide_path.read_text(encoding="utf-8")
            if content.strip():
                return content
            self.log.warning("指引文件为空：%s，使用内置模板生成", guide_path)
        except OSError:
            self.log.warning("未找到指引文件 %s，使用内置模板生成", guide_path)
        # 与看板新建项目落盘的初始内容同源（templates.default_guide），不留第二份文案
        return default_guide(self.project.name, self.project.path)

    def _load_skills(self) -> list[Skill]:
        """加载对本项目生效的技能（每轮新鲜读取，看板的增删改即时生效）。"""
        if self.skills_base is None:
            return []
        try:
            skills = skills_for_project(load_skills(self.skills_base), self.project.name)
        except OSError as e:
            self.log.warning("技能库读取失败：%s", e)
            return []
        if skills:
            self.log.debug("适用技能：%s", ", ".join(s.name for s in skills))
        return skills

    def _set_status(self, path: Path, status: str, result_section: str | None = None,
                    extra_section: tuple[str, str] | None = None) -> None:
        """改写任务文件 frontmatter 的 status，可选追加结果节/自定义节。

        extra_section = (标题, 内容)：插在结果节之前（如「## 审查结果」需
        排在「## Agent 处理结果」上方，让审查结论先于执行自述被看到）。
        """
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            self.log.error("回写任务状态失败（无法读取 %s）：%s", path, e)
            return

        m = _FRONTMATTER_RE.match(text)
        if not m:
            # 没有 frontmatter（不太可能，解析阶段已过滤），直接加结果节
            text = f"---\nstatus: {status}\n---\n\n{text}"
        else:
            front, rest = m.group(1), text[m.end():]
            front_lines = [
                re.sub(r"^status:\s*\S+.*$", f"status: {status}", line, flags=re.MULTILINE)
                for line in [front]
            ][0]
            if "status:" not in front_lines:
                front_lines = front_lines.rstrip() + f"\nstatus: {status}"
            # OBS-01 终态时间戳：done/blocked/cancelled 写 finished_at；重新入队
            # open 时清除，避免等待时间/端到端口径把上一轮结束时间算进新轮。
            if status in ("done", "blocked", "cancelled"):
                finished = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                if re.search(r"^finished_at:", front_lines, flags=re.MULTILINE):
                    front_lines = re.sub(r"^finished_at:.*$", f"finished_at: {finished}",
                                         front_lines, flags=re.MULTILINE)
                else:
                    front_lines = front_lines.rstrip() + f"\nfinished_at: {finished}"
            elif status == "open":
                front_lines = re.sub(r"^finished_at:.*\n?", "", front_lines,
                                     flags=re.MULTILINE).rstrip()
            text = f"---\n{front_lines}\n---\n{rest}"

        if result_section or extra_section:
            body = text
            marker = ""
            if result_section:
                # 新结果节固定插正文最前：旧结果节按标记/安全边界移除，绝不吃正文
                body = _strip_result_section(body)
                marker += "\n" + _result_block(result_section)
            if extra_section:
                heading, content = extra_section
                # 旧同名节先删掉再插新的；排在结果节之前（审查结论先于执行自述被看到）
                body = re.sub(rf"{re.escape(heading)}.*?(?=\n## |\Z)", "", body,
                              flags=re.DOTALL)
                marker = f"\n{heading}\n\n{content.strip()}\n" + marker
            # 插到 frontmatter 之后
            m2 = _FRONTMATTER_RE.match(body)
            if m2:
                body = body[:m2.end()] + marker.lstrip("\n") + "\n" + body[m2.end():]
            else:
                body = marker + body
            text = body

        try:
            path.write_text(text, encoding="utf-8")
        except OSError as e:
            self.log.error("回写任务状态失败（无法写入 %s）：%s", path, e)

        # 受阻戳：标 blocked 保留（等人工重入队）；离开 blocked/done/cancelled
        # 的写入由 set_task_file_status 统一处理
        if status == "blocked":
            from .task_model import _set_frontmatter_field
            _set_frontmatter_field(path, None, "requeue_seq", None)

    def _mark_in_progress(self, task: Task) -> None:
        # 标 in_progress 也清除受阻戳：任务已重新开工，不再享受插队优先
        from .task_model import _set_frontmatter_field
        self._set_status(task.path, "in_progress")
        _set_frontmatter_field(task.path, None, "requeue_seq", None)
        # 清掉上次的受阻原因（预算/stale_lease），避免本轮成功后仍显示旧原因
        set_task_file_block_reason(task.path, "")
        # 同步清掉上次的受阻原因全文，避免本轮成功后卡片仍显示旧受阻说明
        set_task_file_block_notes(task.path, "")

    # ---- 外部告警事件（旁路，失败不影响任务） ----

    def _alert_event(self, kind: str, task: Task, result: TaskResult, *,
                     headline: str = "", level: str = "", status: str = "",
                     review: object | None = None, reason: str = "",
                     extra: dict | None = None) -> None:
        """任务完成/受阻/审查事件 → 外部告警（默认关闭时零开销）。"""
        try:
            from .alerts import notify_task_event
            review = review if review is not None else getattr(result, "review", None)
            extra_data: dict = {
                "commit": str(getattr(result, "commit", "") or ""),
                "pushed": bool(getattr(result, "pushed", False)),
                "files_changed": len(getattr(result, "files_changed", []) or []),
                "duration_seconds": getattr(result, "duration_seconds", 0),
                "turns": getattr(result, "turns", 0),
                "block_notes": str(getattr(result, "notes", "") or ""),
            }
            verdict = str(getattr(review, "verdict", "") or "") if review is not None else ""
            if verdict:
                extra_data.update({
                    "source": str(getattr(review, "source", "") or ""),
                    "review_summary": str(getattr(review, "summary", "") or ""),
                    "review_error": str(getattr(review, "error", "") or ""),
                })
            if extra:
                extra_data.update(extra)
            notify_task_event(
                kind, project=self.project.name, task_id=task.id, title=task.title,
                headline=headline, priority=getattr(task, "priority", ""),
                status=status or str(getattr(result, "outcome", "") or ""),
                reason=reason or str(getattr(result, "block_reason", "") or ""),
                summary=str(getattr(result, "summary", "") or ""),
                level=level, extra=extra_data)
        except Exception:  # noqa: BLE001 — 告警旁路，任何异常都不能影响任务
            self.log.warning("告警事件发送失败（忽略）", exc_info=True)

    def _write_back_result(self, task: Task, result: TaskResult) -> None:
        # 受阻原因（预算超限 / stale_lease）落 frontmatter，供看板与重入队判断
        if getattr(result, "block_reason", ""):
            try:
                set_task_file_block_reason(task.path, result.block_reason)
            except Exception:  # noqa: BLE001 — 原因写入失败不阻断回写
                self.log.warning("写入 block_reason 失败（忽略）", exc_info=True)
        # 受阻原因全文（notes）落 frontmatter block_notes，供看板卡片直接展示。
        # block_reason 只是分类码（budget_exceeded/stale_lease），协议不完整、
        # LLM 错误等场景分类码为空但 notes 有完整说明——不持久化到独立字段，
        # 用户在卡片上只看到「受阻」却看不到为什么受阻（#2026-12-03 反馈）。
        # 放在所有分支之前，覆盖 llm_error 早返回等所有受阻路径。
        blocked_notes = (str(getattr(result, "notes", "") or "").strip()
                         if result.outcome == "blocked" else "")
        try:
            set_task_file_block_notes(task.path, blocked_notes)
        except Exception:  # noqa: BLE001 — 原因写入失败不阻断回写
            self.log.warning("写入 block_notes 失败（忽略）", exc_info=True)
        # 大模型基础设施错误（HTTP 429/500、网络超时等）：只标状态 + 进度留痕，
        # 不写结果节。结果节固定插在正文最前，把错误文本写进去会把任务原内容
        # 顶到下面——看板描述与文件开头看起来就像被错误信息覆盖了。
        # 模型自己给出的 blocked 结论（summary 非空）仍按正常结果节回写。
        if result.llm_error and not result.summary:
            detail = (result.llm_error if len(result.llm_error) <= 300
                      else result.llm_error[:300] + "…")
            # 不写结果节（正文原内容不被顶下去），但必须写明是谁把任务标为
            # 受阻：写在进度行里，任务内容「## 执行进度」末条即见
            who = (f"{result.agent_name}（{result.role}）"
                   if result.agent_name and result.role
                   else (result.agent_name or result.role or "Agent（单兵模式）"))
            append_progress(
                task.path,
                f"⚠ {who} 调用大模型失败：{detail}"
                f"（{result.turns} 轮，输入 {result.prompt_tokens} / "
                f"输出 {result.completion_tokens} tokens）；任务已标为受阻，可重新入队")
            self._set_status(task.path, result.outcome)
            self._alert_event(
                "task_blocked", task, result,
                headline=f"模型调用失败，任务已标为受阻：{task.title}",
                reason="llm_error",
                extra={"block_notes": detail})
            self.log.warning("任务 %s 因大模型错误标为 %s（任务正文未改动）",
                             task.id, result.outcome)
            return

        review = getattr(result, "review", None)
        verdict = getattr(review, "verdict", "") if review is not None else ""

        # 审查门 fail/error：不归档。fail → 返工（未达上限）或受阻（达上限）；
        # error → 保持 pending 由下轮补审重试（连续失败超限转受阻）
        if verdict == "fail":
            self._handle_review_fail(task, result, review)
            return
        if verdict == "error":
            self._handle_review_error(task, result, review)
            return
        # 审查门 fail/error 的 record 已在上面完成；此处通过/跳过不再补记

        # PM 调用 reassign_task 直接转交下游角色：保持 open 且不覆盖 assignee，立即交接
        if getattr(result, "reassigned_to", ""):
            set_task_file_status(task.path, "open")
            self.log.info("任务 %s 已由 PM 直接分派给 %s（保持 open 待接单）",
                          task.id, result.reassigned_to)
            return

        # QA 联调发现 Bug 触发等待回归：绑定 Bug 为前置依赖并回到 open（或超限熔断）
        if getattr(result, "wait_retest", False):
            # 判定期读取最新配置：看板改 QA 上限后无需重启/等下一轮
            max_qa = self._max_qa_rounds()
            unlimited = max_qa < 0
            new_qa_round = increment_task_file_qa_round(task.path)
            round_str = (f"第 {new_qa_round} 轮（不设上限）" if unlimited
                         else f"第 {new_qa_round}/{max_qa} 轮")
            bugs = list(getattr(result, "created_bugs", None) or [])
            if bugs:
                append_task_dependencies(task.path, bugs)
            if bugs and (unlimited or new_qa_round < max_qa):
                lines = [
                    f"- 时间：{_now_str()}",
                    f"- 负责角色：{result.agent_name or result.role or 'qa'}",
                    f"- 轮次：{round_str}联调（待前置 Bug 修复后自动回归）",
                    f"- 派发 Bug：{', '.join(bugs)}",
                ]
                if result.summary:
                    lines.append(f"- 摘要：{result.summary}")
                self._set_status(task.path, "open", result_section="\n".join(lines))
                set_task_file_status(task.path, "open")
                append_progress(
                    task.path,
                    f"🔁 QA {round_str}联调发现 {len(bugs)} 个 Bug（{', '.join(bugs)}），"
                    "已绑定为前置依赖并等待修复后自动回归",
                )
                self.log.info("任务 %s 等待 Bug 修复后回归（%s）：%s",
                              task.id, round_str, bugs)
                return

            reason = (
                f"QA 联调回归已达上限（{new_qa_round}/{max_qa} 轮），转人工裁决"
                if bugs else "QA 请求等待回归但未创建任何 Bug 任务，转人工核查"
            )
            lines = [
                f"- 时间：{_now_str()}",
                "- 结果：blocked",
                f"- 原因：{reason}",
            ]
            if bugs:
                lines.append(f"- 关联 Bug：{', '.join(bugs)}")
            # 受阻分类码/全文落 frontmatter：看板卡片能直接看到原因，且调高
            # QA 上限后系统可据此自动重新入队（历史任务用结果节文本兼容匹配）
            try:
                set_task_file_block_reason(
                    task.path, "qa_rounds_exceeded" if bugs else "qa_no_bugs")
                set_task_file_block_notes(task.path, reason)
            except Exception:  # noqa: BLE001 — 元数据写入失败不阻断受阻收尾
                self.log.warning("写入 QA 受阻原因失败（忽略）", exc_info=True)
            self._set_status(task.path, "blocked", result_section="\n".join(lines))
            append_progress(task.path, f"⛔ {reason}")
            self._alert_event(
                "task_blocked", task, result,
                headline=f"任务受阻，需要人工处理：{reason}",
                reason="qa_rounds_exceeded",
                extra={"block_notes": reason,
                       "qa_round": new_qa_round, "qa_max_rounds": max_qa})
            try:
                from .notify import notify_task_end
                notify_task_end(self.project.name, task.id, task.title, "blocked")
            except Exception:  # noqa: BLE001
                pass
            self.log.warning("任务 %s 转 blocked：%s", task.id, reason)
            return

        lines = [f"- 时间：{_now_str()}",
                 f"- 结果：{result.outcome}"]
        if result.role or result.agent_name:
            who = (f"{result.agent_name}（{result.role}）"
                   if result.agent_name and result.role
                   else (result.agent_name or result.role))
            lines.append(f"- 负责角色：{who}")
        if result.commit:
            lines.append(f"- 提交：{result.commit}{'（已推送）' if result.pushed else ''}")
        if result.turns:
            lines.append(f"- 轮数：{result.turns}（输入 {result.prompt_tokens} / "
                         f"输出 {result.completion_tokens} tokens）")
        if result.summary:
            lines.append(f"- 摘要：{result.summary}")
        if result.files_changed:
            lines.append(f"- 变更文件：{', '.join(result.files_changed)}")
        if getattr(result, "security", None) is not None:
            lines.append(f"- 安全审查：{getattr(result.security, 'verdict', '')}"
                         f"（{getattr(result.security, 'summary', '')}）")
        if result.notes:
            lines.append(f"- 备注：{result.notes.strip()}")
        if result.llm_error:
            lines.append(f"- 异常：{result.llm_error}")

        risk = getattr(result, "risk", None)
        risk_extra = None
        if risk is not None and (getattr(result, "merge_approval", None)
                                 or str(getattr(result, "block_reason", "")).startswith(
                                     "risk_approval_")):
            risk_extra = (_RISK_HEADING, self._risk_section(result, risk))
        self._set_status(task.path, result.outcome,
                         result_section=chr(10).join(lines),
                         extra_section=risk_extra)

        if result.outcome == "blocked":
            self._maybe_replan(task, result)

        # CI / 质量门通过时也落档，替换上一轮失败证据（返工后旧节不应残留）
        from .review import VERDICT_PASS, ReviewResult
        for attr, source, fallback in (
                ("ci", "ci", "CI 门禁通过"),
                ("quality", "quality", "质量门通过"),
                ("security", "security", "安全审查通过")):
            gate = getattr(result, attr, None)
            if gate is not None and getattr(gate, "verdict", "") in ("pass", "warn", "skipped"):
                self._write_review_section(task, ReviewResult(
                    verdict=VERDICT_PASS, source=source,
                    summary=getattr(gate, "summary", "") or fallback))

        # 审查门结论节（pass/skipped 随归档落档；fail/error 已在各自分支处理）
        if verdict in ("pass", "skipped"):
            self._write_review_section(task, review)

        # done 任务归档到 tasks/done/，保持清单整洁
        if result.outcome == "done":
            self._archive_task(task)
            self._alert_event("task_done", task, result)
        elif result.outcome == "blocked":
            self._alert_event("task_blocked", task, result)

    def _maybe_replan(self, task: Task, result: TaskResult) -> None:
        """最终受阻后按 ORC-01 条件触发重规划（旁路，失败不影响任务结果）。"""
        cfg = self.replan_cfg
        if cfg is None or not getattr(cfg, "enabled", False):
            return
        if not getattr(task, "parent_id", ""):
            return
        try:
            from .replanning import apply_replan, consider_replan
            tasks_dir = Path(task.path).parent
            decision = consider_replan(
                tasks_dir, task, result,
                max_replans=getattr(cfg, "max_replans", 2),
                time_multiplier=getattr(cfg, "time_multiplier", 2.0))
            if not decision:
                return
            replan_id = apply_replan(tasks_dir, decision)
        except Exception:  # noqa: BLE001 — 重规划是旁路
            self.log.warning("动态重规划触发失败（忽略）", exc_info=True)
            return
        downstream = decision.get("downstream") or []
        reason = decision.get("trigger", "")
        append_progress(
            task.path,
            f"🔁 触发动态重规划（{reason}）：暂停 {len(downstream)} 个下游任务，"
            f"已创建重规划任务 {replan_id}")
        from .runlog import get_run_store
        get_run_store().append_event(
            self.project.name, getattr(result, "run_id", ""), "replan_trigger",
            trigger=reason, failed=task.id,
            signature=decision.get("signature", ""),
            downstream=downstream, replan_task=replan_id)
        self.log.warning("任务 %s 触发动态重规划（%s），新任务 %s，下游 %d 个",
                         task.id, reason, replan_id, len(downstream))

    def _risk_section(self, result: TaskResult, risk) -> str:
        """任务正文「## 风险审批」：等级、原因、范围与人工决定。"""
        from .runlog import redact_text
        approval = getattr(result, "merge_approval", None) or {}
        reasons = getattr(risk, "reasons", []) or []
        lines = [
            f"- 等级：{getattr(risk, 'level', '')}",
            f"- 原因：{'；'.join(str(r) for r in reasons[:8]) or '-'}",
            f"- 范围：{len(getattr(risk, 'files', []) or [])} 个文件，"
            f"+{getattr(risk, 'additions', 0)}/-{getattr(risk, 'deletions', 0)}",
        ]
        digest = str(approval.get("digest") or getattr(risk, "digest", "") or "")
        commit = str(approval.get("commit") or "")
        if digest or commit:
            lines.append(f"- 内容摘要：{digest[:16]}"
                         + (f"（commit {commit}）" if commit else ""))
        decision = str(approval.get("decision") or "")
        if decision:
            label = {"approved": "已批准", "rejected": "已拒绝",
                     "timeout": "超时未响应", "stale": "内容变化作废"}.get(
                         decision, decision)
            lines.append(f"- 决定：{label}")
        if approval.get("by"):
            lines.append(f"- 审批人：{approval['by']}")
        if approval.get("at"):
            lines.append(f"- 时间：{approval['at']}")
        comment = redact_text(str(approval.get("comment") or ""), 500)
        if comment:
            lines.append(f"- 意见：{comment}")
        return chr(10).join(lines)

    def _handle_review_fail(self, task: Task, result: TaskResult, review) -> None:
        """审查/CI/质量门不通过：问题清单落档 → 返工（未达上限）或受阻（达上限）。

        返工轮静默（不触发通知）：防骚扰由 notify 层按 outcome 判定，这里
        只负责任务文件的状态机流转。
        """
        source = getattr(review, "source", "review")
        label = {"ci": "CI 门禁", "quality": "质量门",
                 "security": "安全审查"}.get(source, "独立审查")
        if source not in ("ci", "quality", "security"):
            self._record_review_usage(task, review,
                                      role=getattr(result, "role", ""),
                                      agent_name=getattr(result, "agent_name", ""))
        max_rounds = resolve_review_rounds(self.review_cfg, self._live_project_cfg())
        new_round = increment_task_file_review_round(task.path)
        self._write_review_section(task, review)
        if max_rounds == -1 or new_round < max_rounds:
            # 返工：回 open 重新入队（requeue_seq 自动插队），任务正文已含
            # 审查意见节，_build_task_prompt 会把它带给下一轮执行 Agent
            round_str = f"第 {new_round} 轮（不设上限）" if max_rounds == -1 else f"第 {new_round}/{max_rounds} 轮"
            append_progress(task.path,
                            f"⚠ {label}不通过（{round_str}）：{review.summary}")
            set_task_file_status(task.path, "open")
            self._alert_event(
                "review_rejected", task, result, review=review,
                headline=f"{label}不通过（第 {new_round} 轮），已自动返工：{task.title}",
                status="open",
                extra={"round": new_round,
                       "max_rounds": None if max_rounds == -1 else max_rounds,
                       "final": False})
            self.log.info("任务 %s %s不通过（%s），转返工：%s",
                          task.id, label, round_str, review.summary[:80])
            return
        append_progress(task.path,
                        f"⛔ 连续 {new_round} 次{label}不通过，转受阻等人工裁决；"
                        f"成果保留在 arranger/{self.project.name} 分支")
        # 写明是谁把任务标为受阻：执行 Agent 的角色/成员名（TaskResult 已带）
        who = (f"{result.agent_name}（{result.role}）"
               if result.agent_name and result.role
               else (result.agent_name or result.role or "Agent（单兵模式）"))
        self._set_status(
            task.path, "blocked",
            result_section=("\n".join([
                f"- 时间：{_now_str()}",
                "- 结果：blocked",
                f"- 负责角色：{who}",
                f"- 原因：连续 {new_round} 次{label}不通过，转人工裁决",
            ])).strip())
        self._alert_event(
            "review_rejected", task, result, review=review,
            headline=f"{label}连续 {new_round} 次不通过，转人工裁决：{task.title}",
            level="⛔ 审查转人工",
            reason="review_rounds_exceeded",
            extra={"round": new_round, "max_rounds": max_rounds, "final": True})
        self.log.warning("任务 %s 连续 %d 次%s不通过，转 blocked", task.id, new_round, label)

    def _handle_review_error(self, task: Task, result: TaskResult, review) -> None:
        """审查本身失败（LLM 错误/协议异常）：不合并不归档，保持 pending 待补审。

        连续 error 达生效返工上限 → blocked（防审查服务故障把任务挂死）。
        error 轮数与 fail 轮数共用 review_round 计数（都是「审查未放行」次数）。
        """
        source = getattr(review, "source", "review")
        label = {"ci": "CI 门禁", "quality": "质量门",
                 "security": "安全审查"}.get(source, "审查")
        if source not in ("ci", "quality", "security"):
            self._record_review_usage(task, review,
                                      role=getattr(result, "role", ""),
                                      agent_name=getattr(result, "agent_name", ""))
        max_rounds = resolve_review_rounds(self.review_cfg, self._live_project_cfg())
        new_round = increment_task_file_review_round(task.path)
        self._write_review_section(task, review)
        error_text = str(getattr(review, "error", "") or "")
        permanent_error = bool(_PERMANENT_REVIEW_ERROR_RE.search(error_text))
        # 鉴权/配额/模型名等确定性错误重试不会自愈：不再无限 pending 空转，
        # 直接转人工（否则审查模型额度耗尽会让任务永远卡在待审）。
        if not permanent_error and (max_rounds == -1 or new_round < max_rounds):
            set_task_file_review_pending(task.path, True)
            # 状态回 open：任务只差补审，不是「执行中」；正常扫描会因
            # review_pending 跳过执行，只由补审扫描收尾。
            set_task_file_status(task.path, "open")
            round_str = f"第 {new_round} 次（不设上限）" if max_rounds == -1 else f"第 {new_round}/{max_rounds} 次"
            append_progress(task.path,
                            f"⚠ {label}失败（{round_str}）：{review.error}；"
                            "任务回到待办，等待补审（不重跑执行 Agent）")
            self._alert_event(
                "review_pending", task, result, review=review,
                headline=f"{label}执行失败（第 {new_round} 次），下轮自动补审：{task.title}",
                status="open", reason="review_error",
                extra={"round": new_round,
                       "max_rounds": None if max_rounds == -1 else max_rounds,
                       "final": False})
            self.log.warning("任务 %s %s失败（%s），保持 pending：%s",
                             task.id, label, round_str, review.error[:80])
            return
        set_task_file_review_pending(task.path, False)
        # 写明是谁把任务标为受阻：执行 Agent 的角色/成员名（TaskResult 已带）
        who = (f"{result.agent_name}（{result.role}）"
               if result.agent_name and result.role
               else (result.agent_name or result.role or "Agent（单兵模式）"))
        if permanent_error:
            reason = f"{label}不可用（鉴权/配额/配置错误），转人工处理"
            note = f"- 原因：{reason}：{error_text[:300]}"
            detail = (f"⛔ {label}不可用（{error_text[:120]}）；转受阻等人工修复审查模型"
                      "（检查配额/密钥/模型名）后重新入队")
            try:
                set_task_file_block_reason(task.path, "review_model_unavailable")
            except Exception:  # noqa: BLE001 — 分类码写入失败不阻断收尾
                pass
        else:
            reason = f"{label}连续失败 {new_round} 次，转人工裁决"
            note = f"- 原因：{reason}"
            detail = (f"⛔ {label}连续失败 {new_round} 次，转受阻等人工；"
                      f"成果保留在 arranger/{self.project.name} 分支")
        self._set_status(
            task.path, "blocked",
            result_section=("\n".join([
                f"- 时间：{_now_str()}",
                "- 结果：blocked",
                f"- 负责角色：{who}",
                note,
            ])).strip())
        append_progress(task.path, detail)
        self._alert_event(
            "task_blocked", task, result, review=review,
            headline=(f"{label}不可用，转人工处理：{task.title}" if permanent_error
                      else f"{label}连续失败 {new_round} 次，转人工裁决：{task.title}"),
            reason=("review_model_unavailable" if permanent_error
                    else "review_error_exceeded"),
            extra={"round": new_round,
                   "review_round": new_round,
                   "review_max_rounds": max_rounds})
        self.log.warning(
            "任务 %s %s%s，转 blocked", task.id, label,
            ("不可用（确定性错误）" if permanent_error
             else f"连续失败 {new_round} 次"))

    def _record_review_usage(self, task: Task, review,
                             role: str = "", agent_name: str = "") -> None:
        """审查用量入台账（kind=review，与执行 Agent 的消耗单列可核算）。

        role/agent_name 归属触发审查的执行成员：pending 补审传实际跑审查的
        成员 executor 的身份；fail/error 路径传 TaskResult 里记的执行成员。
        """
        try:
            from .usage import get_usage_store
            executor = self.executor
            get_usage_store().record(
                self.project.name, task.id, review.verdict, review.turns,
                review.prompt_tokens, review.completion_tokens,
                review.model, kind="review",
                role=role or executor.team_role,
                agent_name=agent_name or executor.agent_name,
                cached_tokens=getattr(review, "cached_tokens", 0),
                cache_write_tokens=getattr(review, "cache_write_tokens", 0))
        except Exception:  # noqa: BLE001 — 台账是旁路
            self.log.warning("审查用量记录失败（可忽略）", exc_info=True)

    def _write_review_section(self, task: Task, review) -> None:
        """把审查/门禁结论写进任务正文（审查/CI/质量门各自独立节）。"""
        if review is None:
            return
        source = getattr(review, "source", "review")
        heading = {"ci": _CI_HEADING, "quality": _QUALITY_HEADING,
                   "security": _SECURITY_HEADING}.get(source, _REVIEW_HEADING)
        title = {"ci": "CI 门禁", "quality": "质量门",
                 "security": "安全审查"}.get(source, "审查")
        verdict = review.verdict
        label = {"pass": "通过", "fail": "不通过", "error": "异常",
                 "skipped": "未执行"}.get(verdict, verdict)
        lines = [f"### {title}结论：{label}", ""]
        if review.summary:
            lines += [review.summary, ""]
        if review.issues:
            lines.append("**问题清单：**")
            for i in review.issues:
                loc = f"{i.file}" + (f":{i.line}" if i.line else "")
                loc = loc or "（门禁输出）"
                pre = "（改动前已存在）" if getattr(i, "pre_existing", False) else ""
                unverified = ("" if getattr(i, "verified", True)
                              else f"（未核实：{getattr(i, 'verification', '') or '无法定位'}）")
                ident = (f" [id:{i.issue_id}]" if getattr(i, "issue_id", "") else "")
                lines.append(f"- [{i.severity}] {loc} — {i.message}{pre}{unverified}{ident}")
            lines.append("")
        elif review.issues_raw:
            lines += [review.issues_raw, ""]
        if source == "ci":
            lines.append("- 完整输出见运行台账 `ci.json`；修复后重新完成会再次执行门禁。")
        elif source == "quality":
            lines.append("- 完整问题与证据见运行台账 `quality.json`；修复后重新完成会再次执行质量门。")
        if review.model:
            lines.append(f"- 审查模型：{review.model}")
        if review.turns:
            lines.append(f"- 审查轮数：{review.turns}（输入 {review.prompt_tokens} / "
                         f"输出 {review.completion_tokens} tokens）")
        if verdict == "error" and review.error:
            lines.append(f"- 失败原因：{review.error}")
        if verdict == "skipped" and review.summary:
            lines.append(f"- 原因：{review.summary}")
        self._set_status(task.path, self._current_status(task.path),
                         result_section=None, extra_section=(heading, "\n".join(lines)))

    @staticmethod
    def _current_status(path: Path) -> str:
        try:
            meta, _ = _parse_frontmatter(path.read_text(encoding="utf-8"))
            return str(meta.get("status") or "open").strip().lower()
        except OSError:
            return "open"

    def _archive_task(self, task: Task, review_note: str = "") -> None:
        """归档任务文件到 tasks/done/（review_note 可选附加说明）。"""
        if review_note:
            append_progress(task.path, review_note)
        done_dir = self.tasks_dir / "done"
        done_dir.mkdir(parents=True, exist_ok=True)
        target = done_dir / task.path.name
        try:
            task.path.replace(target)
            # 评论 sidecar 随任务归档（.comments/ → .comments/done/）
            from .task_comments import move_comments
            move_comments(self.tasks_dir, task.id, archived=True)
            self.log.info("任务 %s 已归档到 %s", task.id, target)
        except OSError as e:
            self.log.warning("归档任务 %s 失败：%s", task.id, e)

    def _write_back_errors(self, errors: list[Task]) -> None:
        """解析失败的任务：把失败原因写回文件头部的 HTML 注释，等人工修复。"""
        for task in errors:
            try:
                text = task.path.read_text(encoding="utf-8")
            except OSError:
                continue
            comment = f"<!-- orcsy: 任务文件解析失败：{task.error} -->\n"
            if "orcsy: 任务文件解析失败" not in text and "task-arranger: 任务文件解析失败" not in text:
                try:
                    task.path.write_text(comment + text, encoding="utf-8")
                except OSError as e:
                    self.log.error("回写解析失败信息到 %s 失败：%s", task.path, e)
