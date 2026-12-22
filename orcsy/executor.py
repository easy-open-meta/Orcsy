"""单任务执行器：准备环境 → Agent 工具循环改代码 → 依据结论提交/回写状态。

git 项目的执行流程：
1. 在 <项目根>/.worktree-arranger 创建/复用独立 worktree（隔离 Agent 的改动）；
2. Agent 通过工具（list_dir/read_file/write_file/edit_file/grep/run_command）
   在 worktree 里探索与修改代码，最后调用 finish 给出结论；
3. action=completed 时：worktree 先 commit 到 arranger/<name> 工作分支 →
   （审查门开启时）独立审查 agent 合并前审查，通过才 merge → push（如有远端）；
   审查不通过不合并且不清 worktree（返工从分支尖续作）；
   blocked/cannot_do 时：丢弃 worktree 变更，主仓库任务状态置为 blocked。
非 git 项目：Agent 直接在项目目录工作，只回写任务状态，不提交。
"""

from __future__ import annotations

import contextlib
import json
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .approvals import args_preview, get_manager, requires_approval
from .budget import BudgetExceeded, BudgetTracker, get_budget_config
from .config import (
    ApprovalProviderConfig,
    LLMConfig,
    LocalDebugConfig,
    ProjectConfig,
    ProjectQualityConfig,
    ReviewConfig,
    RiskApprovalConfig,
    TaskStatus,
    assert_review_model_distinct,
    review_enabled_for,
)
from .git_ops import Git, GitError
from .llm import AgentResponse, LLMClient, LLMError, finish_response
from .transaction import TaskTransaction
from .logging_setup import get_logger
from .mirrors import decorate_skill_body
from .prompts import ARCHITECTURE_FILE, NOTES_FILE, build_system_prompt, prompt_cache_info
from .tools_memory import LONG_TERM_FILE
from .skills import Skill, skill_bodies
from .task_control import get_task_controls
from .task_model import Task, append_progress
from .tools import (
    TOGGLEABLE_TOOLS,
    FinishSignal,
    TaskStopped,
    ToolContext,
    _tool_path_dirs,
    persist_path_dirs,
    scan_tool_env,
)
from .worktree import WORKTREE_DIR, WorktreeManager, safe_wt_name  # noqa: F401

# 只读验证型角色：报 Bug 后必须等待回归（completed 不直接归档），且无文件改动时
# 报 completed 属正常验收而非空转（与 QA 同语义）。Phase 2 新增 ui_critic / security。
READONLY_VERIFY_ROLES = ("qa", "ui_critic", "security")
# 会阻断本轮验收、必须等修复后回归的 Bug 级别；minor 只登记不阻塞。
BLOCKING_BUG_SEVERITIES = ("blocker", "major")


class _RouteRejected(Exception):
    """OBS-02：路由前能力检查拒绝执行（不进入 Agent 循环）。"""


def _bug_gate(role: str, action: str, bug_count: int,
              blocking: bool) -> str:
    """只读验证角色的收尾策略：返回 wait / done / ""（走常规分支）。

    - 有 Bug 但全部是 minor：登记后直接完成，不进入无限回归循环；
    - 有 blocker/major（或模型显式 wait_retest）：等待修复后回归；
    - 无 Bug 的 wait_retest 仍走 wait（由后续写回逻辑提示「未创建 Bug」）。
    """
    verify = role in READONLY_VERIFY_ROLES
    if bug_count and verify and not blocking and action in ("completed", "wait_retest"):
        return "done"
    if action == "wait_retest" or (verify and bug_count and action == "completed"):
        return "wait"
    return ""


@dataclass
class TaskResult:
    task_id: str
    outcome: TaskStatus            # done / blocked / cancelled
    summary: str = ""
    notes: str = ""
    commit: str = ""               # 生成的 commit 短哈希
    pushed: bool = False
    duration_seconds: float = 0.0
    llm_error: str = ""            # LLM/网络层面的错误（区别于业务 blocked）
    # 受阻原因：budget_exceeded / stale_lease；空 = 普通业务受阻
    block_reason: str = ""
    files_changed: list[str] = field(default_factory=list)
    turns: int = 0                 # Agent 工具循环轮数
    prompt_tokens: int = 0         # 输入 token 累计（各轮之和，含历史重发）
    completion_tokens: int = 0     # 输出 token 累计
    cached_tokens: int = 0         # 输入中命中 Provider 前缀缓存的 token
    cache_write_tokens: int = 0    # 写入 Provider 缓存的 token（Anthropic 等）
    # 审查门结论（合并前审查开启时非 None）；skipped = 未启用审查
    review: object | None = None
    # 合入前 CI 门禁 / 确定性质量门 / 独立安全审查结论（未配置/未执行为 None）
    ci: object | None = None
    quality: object | None = None
    security: object | None = None
    # 合入前风险评估（risk_approval 开启时非 None）与人工审批决定
    risk: object | None = None
    merge_approval: dict | None = None
    # 事务沙盒收口结果（SEC-01；未启用/无 worktree 时为空）
    transaction: dict = field(default_factory=dict)
    # 完成证据（P1）：变更文件、验证命令结果、截图、CI/质量门/审查结论汇总
    evidence: dict = field(default_factory=dict)
    # 审查阶段落下的 WIP 提交短哈希（审计可溯；未审查/无提交时为空）
    wip_commit: str = ""
    # 本次运行台账 run_id（允许 agent 在 run 结束后补写 replan_trigger 等事件）
    run_id: str = ""
    # 项目小组扩展结果字段
    role: str = ""
    agent_name: str = ""
    created_bugs: list[str] = field(default_factory=list)
    # 本轮是否登记了 blocker/major Bug（决定只读验证角色是否继续等待回归）
    blocking_bugs: bool = False
    wait_retest: bool = False
    reassigned_to: str = ""
    # 执行 Agent 对上一轮审查意见的申诉（finish.review_disputes；返工轮）
    review_disputes: list[dict] = field(default_factory=list)


class TaskExecutor:
    def __init__(self, project: ProjectConfig, llm: LLMConfig,
                 tools: dict[str, bool] | None = None,
                 permission_mode: str = "full_access",
                 permission_timeout_minutes: int = 30,
                 allowed_commands: list[str] | None = None,
                 extra_env: dict[str, str] | None = None,
                 mirror_runtime=None,
                 path_autofix: bool = False,
                 review_cfg: ReviewConfig | None = None,
                 review_llm: LLMConfig | None = None,
                 local_debug: LocalDebugConfig | None = None,
                 commit_and_merge: bool = False,
                 git_author: tuple[str, str] | None = None,
                 risk_approval_cfg: RiskApprovalConfig | None = None,
                 approval_providers: dict[str, ApprovalProviderConfig] | None = None,
                 approvers: dict[str, dict[str, str]] | None = None,
                 risk_approval_state_dir: Path | None = None,
                 operation_policy=None,
                 exec_sandbox=None,
                 transactional_sandbox=None,
                 code_graph=None,
                 runner: str = "builtin",
                 harness_spec=None,
                 harness_id: str = "",
                 *,
                 worktree_isolation: bool | None = None,
                 per_task_worktree: bool = False,
                 produces_code: bool = True,
                 team_role: str = "",
                 agent_name: str = "",
                 team_roles: dict[str, dict] | None = None,
                 max_split_depth: int = 1,
                 max_agent_turns: int | None = None,
                 extra_system_prompt: str = "",
                 merge_lock: object | None = None,
                 merge_coordinator: object | None = None,
                 skills_base: Path | None = None,
                 claims: object | None = None) -> None:
        self.project = project
        self.llm = llm
        # 任务指纹/租约（V1-R2）；None = 未启用（单元测试直构/兼容旧调用）
        self.claims = claims
        self.commit_and_merge = bool(commit_and_merge)
        self.git_author = git_author or None
        self.risk_approval_cfg = risk_approval_cfg
        self.operation_policy = operation_policy
        self.exec_sandbox = exec_sandbox
        self.transaction_cfg = transactional_sandbox
        self.code_graph_cfg = code_graph
        self._code_graph_cache_dir = (
            Path(self.claims.state_dir) / "code_graph" if self.claims is not None else None)
        self.runner = str(runner or "builtin").strip().lower()
        self.harness_spec = harness_spec
        self.harness_id = str(harness_id or "").strip()
        self.approval_providers = dict(approval_providers or {})
        self.approvers = dict(approvers or {})
        self.risk_approval_state_dir = (
            Path(risk_approval_state_dir) if risk_approval_state_dir is not None
            else Path(tempfile.mkdtemp(prefix="orcsy-risk-approval-")))
        # 冲突自愈（§3.3）：合入主工作区冲突时的续跑自愈尝试计数（按任务）
        self._merge_heal: dict[str, int] = {}
        # worktree_isolation：默认跟随 commit_and_merge（单兵模式保持历史语义）；
        # 项目小组模式下可强制开启 True，在独立 worktree 中开发并仅落地主分支工作区（不默认 commit）
        self.worktree_isolation = (self.commit_and_merge if worktree_isolation is None
                                   else bool(worktree_isolation))
        self.per_task_worktree = bool(per_task_worktree)
        self.produces_code = bool(produces_code)
        self.team_role = str(team_role or "").strip()
        self.agent_name = str(agent_name or "").strip()
        self.team_roles = team_roles
        self.max_split_depth = max(1, int(max_split_depth or 1))
        self.max_agent_turns = max_agent_turns
        self.extra_system_prompt = str(extra_system_prompt or "").strip()
        # ORC-02：共享分支单写协调器（由 ProjectAgent 注入共享实例与锁；
        # 独立构造 TaskExecutor 时自建，保证旧的 merge_lock 语义不破坏）
        from .candidates import MergeCoordinator
        if merge_coordinator is not None:
            self.merge_coordinator = merge_coordinator
            self.merge_lock = (getattr(merge_coordinator, "lock", None)
                               or merge_lock)
        else:
            self.merge_coordinator = MergeCoordinator(
                Path(self.project.path) / self.project.tasks_dir,
                lock=merge_lock)
            self.merge_lock = self.merge_coordinator.lock
        try:
            self.merge_coordinator._target_head = (
                lambda branch: self.git.rev_parse(branch))
        except Exception:  # noqa: BLE001 — 审计元数据旁路
            pass
        self.skills_base = skills_base
        # 生效的工具开关 map（resolve_tools 的产物，支持组名展开）；未列出的工具默认启用
        from .config import _expand_tools_map
        self.tools_map: dict[str, bool] = _expand_tools_map(tools)
        # 生效的访问权限模式（resolve_permission_mode 的产物）与审批超时
        self.permission_mode = permission_mode
        self.permission_timeout_minutes = permission_timeout_minutes
        # 生效的命令白名单（resolve_commands 的产物）；None = 工具层回退默认表
        self.allowed_commands = list(allowed_commands) if allowed_commands else None
        # 注入子进程的自定义环境变量（config env.vars，代理/国内镜像等）
        self.extra_env = dict(extra_env or {})
        # 任务启动时把扫描到的缺失工具目录持久写入用户 PATH（config
        # env.path_autofix，看板开关；默认关——系统级修改须用户显式开启）
        self.path_autofix = bool(path_autofix)
        # 审查门配置：cfg 为 None 时取默认（未配置模型 = 不审查，兼容旧调用）；
        # review_llm 为调用方按配置解析出的生效审查模型（None = 审查未启用）
        self.review_cfg = review_cfg or ReviewConfig()
        self.review_llm = review_llm
        # 本地调试配置（Chrome/Edge 与后台服务）
        self.local_debug = local_debug or LocalDebugConfig()
        # 镜像源运行时（mirrors.MirrorRuntime）：speedtest_mirrors 工具 + env-setup
        # 技能正文动态追加「测速优选」段用；None = 未接线（技能保持静态默认序）
        self.mirror_runtime = mirror_runtime
        self.worktree_mgr = WorktreeManager(
            project.path,
            project.name,
            allowed_branch=project.allowed_branch,
            per_task_worktree=self.per_task_worktree,
            worktree_isolation=self.worktree_isolation,
            commit_and_merge=self.commit_and_merge,
            merge_lock=self.merge_lock,
        )
        self.git = self.worktree_mgr.git
        self.is_git_repo = self.worktree_mgr.is_git_repo()
        # 嵌套 Git 仓库 / 未注册子模块（gitlink，mode 160000）：父仓库 worktree
        # 检出后这些目录是空的，Agent 既读不到源码，改动也无法随父仓库合并落地。
        # 兼容策略：自动回退主工作区模式（不使用 worktree、串行执行），让改动
        # 直接落在真实的子仓库工作区；最终由人工在对应子仓库提交。
        self.gitlinks: list[str] = []
        if self.is_git_repo:
            try:
                self.gitlinks = self.git.gitlinks()
            except GitError as e:
                get_logger(f"executor.{project.name}").warning(
                    "探测 gitlink 失败（按普通仓库处理）：%s", e)
        if self.gitlinks:
            self.worktree_isolation = False
            self.per_task_worktree = False
            self.worktree_mgr.worktree_isolation = False
            self.worktree_mgr.per_task_worktree = False
        # 运行时元数据目录不进入仓库工作区状态（真实项目 tasks/ 通常已忽略；
        # 直接测试/小型仓库也保证 .state/.candidates/.routes 不会污染 git status）
        if self.is_git_repo:
            try:
                td = str(self.project.tasks_dir or "tasks").strip("/").replace("\\", "/")
                self.git.ensure_local_exclude([
                    f"{td}/.state/", f"{td}/.candidates/", f"{td}/.routes/",
                ])
            except Exception:  # noqa: BLE001 — 本地忽略配置失败不影响执行
                pass
        self.worktree = self.worktree_mgr.default_worktree
        self.worktree_git = Git(self.worktree)
        self.log = get_logger(f"executor.{project.name}")
        if self.gitlinks:
            self.log.warning(
                "检测到嵌套 Git 仓库/gitlink（%s）：该结构无法用 worktree 隔离，"
                "已回退主工作区串行模式；改动需在各子仓库内单独提交",
                ", ".join(self.gitlinks))

    def probe_git_repo(self) -> bool:
        """实时探测项目目录是否已是 git 仓库，并回写 is_git_repo 缓存。"""
        self.is_git_repo = self.worktree_mgr.is_git_repo()
        return self.is_git_repo

    def _make_approval_gate(self, task: Task):
        """按访问权限模式 + 操作风险策略构建本任务的审批门。

        full_access 且操作策略关闭时返回 None（零开销）；操作策略启用时即使
        full_access 也保留 deny/ask 判定（deny 优先于任何 allow）。
        闭包持有 always_allowed 集合：「本任务内始终允许」批准后，同一工具/风险档
        在本任务剩余轮次不再挂起（任务边界即失效，下个任务重新询问）。
        """
        policy = getattr(self, "operation_policy", None)
        policy_enabled = bool(policy and policy.enabled)
        if self.permission_mode == "full_access" and not policy_enabled:
            return None
        mode = self.permission_mode
        timeout_minutes = max(1, int(self.permission_timeout_minutes or 30))
        timeout_s = timeout_minutes * 60
        manager = get_manager()
        project_name = self.project.name
        always_allowed: set[str] = set()

        def _request(name: str, args: dict, display_mode: str,
                     always_key: str | None = None) -> str | None:
            """发起看板审批；返回 None=通过，str=拒绝/超时错误文本。"""
            brief = args_preview(args, limit=120)
            append_progress(task.path,
                            f"⏸ 等待审批：{name} {brief}"
                            f"（{timeout_minutes} 分钟未响应将自动拒绝）")
            _act = getattr(self, "_activity_handle", None)
            if _act is not None:
                try:
                    _act.set_status("waiting_approval")
                except Exception:  # noqa: BLE001 — 活动轨迹旁路
                    pass
            try:
                outcome = manager.request(project_name, task.id, name, args,
                                          display_mode, timeout_s)
            finally:
                if _act is not None:
                    try:
                        _act.set_status("running")
                    except Exception:  # noqa: BLE001 — 活动轨迹旁路
                        pass
            if outcome.approved:
                if outcome.always:
                    always_allowed.add(name)
                    if always_key:
                        always_allowed.add(always_key)
                    append_progress(task.path, f"✅ 审批通过：{name}（本任务内后续不再询问）")
                else:
                    append_progress(task.path, f"✅ 审批通过：{name}")
                return None
            if outcome.timed_out:
                append_progress(task.path,
                                f"⏱ 审批超时（{timeout_minutes} 分钟未响应），已自动拒绝：{name}")
                return ("Error: the user did not approve within the time limit; the operation was auto-rejected and not executed."
                        " Do not retry unchanged; adjust your approach or call finish(action=blocked) explaining the block")
            append_progress(task.path, f"⛔ 审批被拒绝：{name}")
            return ("Error: the user rejected this operation (not executed). Do not retry unchanged;"
                    " adjust your approach or call finish(action=blocked) explaining the block")

        def gate(name: str, args: dict) -> str | None:
            from .operation_policy import decide_operation
            decision, risk, reason = decide_operation(policy, name, args)
            self._rec_event("operation_risk", tool=name, risk=risk,
                            decision=decision, reason=reason)
            if decision == "deny":
                append_progress(task.path,
                                f"⛔ 操作风险拒绝：{name}（{risk}，{reason}）")
                return (f"Error: this operation was denied by the operation risk policy (risk {risk}: {reason})."
                        " Do not retry unchanged; use a lower-risk approach or call finish(action=blocked) explaining why")
            if decision == "ask" and f"risk:{risk}" not in always_allowed:
                denial = _request(name, args, f"operation:{risk}",
                                  always_key=f"risk:{risk}")
                if denial is not None:
                    return denial
                return None  # 操作策略已处理审批，避免权限模式重复询问
            if not requires_approval(mode, name, args) or name in always_allowed:
                return None
            return _request(name, args, mode)

        return gate

    def _enabled_tools(self) -> frozenset[str] | None:
        """把开关 map 解析成启用工具名集合；全启用时返回 None（不过滤，保持旧行为）。"""
        from .tools import DEFAULT_OFF_TOOLS

        enabled = set()
        for name in TOGGLEABLE_TOOLS:
            if name in DEFAULT_OFF_TOOLS:
                if self.tools_map.get(name, False):
                    enabled.add(name)
            else:
                if self.tools_map.get(name, True):
                    enabled.add(name)
        if len(enabled) == len(TOGGLEABLE_TOOLS):
            enabled_all = True
        else:
            enabled_all = False
        from .lsp import get_lsp_config
        lsp_on = bool(getattr(get_lsp_config(), "enabled", False))
        if not ((self.code_graph_cfg and getattr(self.code_graph_cfg, "enabled", False))
                or lsp_on):
            enabled.discard("code_map")
            enabled_all = False
        if enabled_all:
            return None
        return frozenset(enabled | {"finish"})  # finish 是协议工具，恒可用

    # ---- 对外 ----

    def _safe_wt_name(self, task_id: str) -> str:
        return safe_wt_name(task_id)

    def _task_worktree(self, task: Task | None = None) -> Path:
        """返回本任务应使用的 worktree 目录路径（兼容单兵模式与按任务隔离模式）。"""
        return self.worktree_mgr.task_worktree(task)

    def _task_branch(self, task: Task | None = None) -> str:
        """返回本任务应使用的临时沙盒分支名。"""
        return self.worktree_mgr.task_branch(task)

    def uses_isolated_worktree(self) -> bool:
        """本任务是否真的在独立 worktree 中执行。

        嵌套 Git 仓库/gitlink 会把 worktree 隔离强制关掉、只读角色也不产生
        代码，此时 `.worktree-arranger` 可能从未创建。补审/审查必须先问这个，
        否则会把不存在的目录当审查根（工具全部报「目录不存在」）。
        """
        return bool(self.is_git_repo and self.worktree_isolation and self.produces_code)

    def review_work_root(self, task: Task | None = None) -> Path:
        """审查工具的根目录：隔离模式用 worktree，工作区模式用项目主目录。"""
        if self.uses_isolated_worktree():
            return self._task_worktree(task)
        return Path(self.project.path)

    def _stage_branch(self) -> str:
        return self.worktree_mgr.stage_branch()

    def _stage_worktree(self) -> Path:
        return self.worktree_mgr.stage_worktree()

    def _base_branch(self) -> str:
        """本次任务沙盒的基准分支：自动提交开启时为主分支；否则为内部集成分支 stage。"""
        return self.worktree_mgr.base_branch()

    def _effective_max_turns(self) -> int:
        if self.max_agent_turns is not None:
            return self.max_agent_turns
        return self.project.max_agent_turns

    def runner_key(self) -> str:
        """外部 Harness 的稳定指纹片段；builtin 返回空串（保持旧指纹不变）。"""
        if self.runner != "external" or self.harness_spec is None:
            return ""
        import hashlib
        import json
        payload = json.dumps(self.harness_spec.to_dict(), sort_keys=True,
                             ensure_ascii=False)
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]
        return f"external:{self.harness_id or '?'}:{digest}"

    def run_task(self, task: Task, guide_content: str,
                 skills: list[Skill] | None = None) -> TaskResult:
        """执行一个任务（含实时行动轨迹生命周期包装）。"""
        from .activity import get_activity_registry
        activity = get_activity_registry().begin_agent(
            project=self.project.name,
            task_id=task.id,
            task_title=str(getattr(task, "title", "") or task.id),
            agent_kind="task",
            role=self.team_role,
            agent_name=self.agent_name,
            model=str(getattr(self.llm, "model", "") or ""),
        )
        self._activity_handle = activity
        try:
            result = self._run_task_impl(task, guide_content, skills)
        except BaseException:
            try:
                activity.end(status="error", summary="执行异常")
            except Exception:  # noqa: BLE001 — 活动轨迹旁路
                pass
            raise
        else:
            status = {"done": "done", "blocked": "blocked",
                      "cancelled": "stopped",
                      "open": "done"}.get(str(getattr(result, "outcome", "")), "done")
            summary = str(getattr(result, "summary", "") or
                          getattr(result, "notes", "") or "")
            try:
                activity.end(status=status, summary=summary)
            except Exception:  # noqa: BLE001 — 活动轨迹旁路
                pass
            return result
        finally:
            self._activity_handle = None
            if activity.active:
                try:
                    activity.end(status="error", summary="执行异常")
                except Exception:  # noqa: BLE001
                    pass

    def _run_task_impl(self, task: Task, guide_content: str,
                       skills: list[Skill] | None = None) -> TaskResult:
        """执行一个任务，返回结果。本方法不抛异常——所有失败都体现在结果里。"""
        started = time.monotonic()
        role_tag = f"[{self.team_role}] " if self.team_role else ""
        self.log.info("开始执行任务 %s%s [%s] %s", role_tag, task.id, task.priority, task.title)
        eff_turns = self._effective_max_turns()
        # 进度实时落盘到任务文件：进程被强杀时，已完成的轮次都留在文件里
        turns_desc = ("不限轮数" if eff_turns is not None and eff_turns <= 0
                      else f"最多 {eff_turns} 轮")
        append_progress(task.path,
                        f"开始执行（{role_tag}{task.priority}，{turns_desc}）")

        result = TaskResult(task_id=task.id, outcome="blocked",
                            role=self.team_role, agent_name=self.agent_name)
        usage: dict = {}
        evidence: dict = {}
        transaction_out: dict = {}
        created_bugs: list[str] = []
        bug_severities: list[str] = []
        wt_path = self._task_worktree(task)
        branch = self._task_branch(task)
        use_worktree = self.is_git_repo and self.worktree_isolation and self.produces_code

        # 强制停止注册：看板可随时置位，工具循环在轮次/工具边界响应
        controls = get_task_controls()
        stop_event = controls.begin(self.project.name, task.id)

        # 运行台账（V1-R1）：本任务一个 run；旁路写入，初始化失败返回 None
        recorder = None
        previous_model = ""
        try:
            from .runlog import get_run_store
            try:
                prev_runs = get_run_store().list_runs(
                    project=self.project.name, task_id=task.id, limit=1)
                if prev_runs:
                    previous_model = str(prev_runs[0].get("model") or "")
            except Exception:  # noqa: BLE001 — 历史模型读取失败不影响新 run
                previous_model = ""
            recorder = get_run_store().new_run(
                self.project.name, task.id, role=self.team_role,
                agent_name=self.agent_name, model=self.llm.model)
            self._run_recorder = recorder
            result.run_id = getattr(recorder, "run_id", "") if recorder is not None else ""
        except Exception:  # noqa: BLE001 — 台账绝不能阻断任务
            self.log.warning("运行台账初始化失败（忽略）", exc_info=True)
            self._run_recorder = None
        _act = getattr(self, "_activity_handle", None)
        if _act is not None:
            try:
                _act.set_run_id(result.run_id)
            except Exception:  # noqa: BLE001 — 活动轨迹旁路
                pass

        # OBS-02：路由前能力检查 + 模型切换留痕（禁止静默换模型）
        route: dict | None = None
        try:
            from .model_capabilities import (
                evaluate_route, reason_text, record_route_decision,
            )
            route = evaluate_route(task, self.llm, guide_content=guide_content,
                                   role=self.team_role)
            tasks_dir_for_route = Path(task.path).parent
            if tasks_dir_for_route.name == "done":
                tasks_dir_for_route = tasks_dir_for_route.parent
            changed = bool(previous_model and previous_model != route.get("model"))
            record_route_decision(
                tasks_dir_for_route, self.project.name, task.id, route,
                previous_model=previous_model, run_id=result.run_id,
                role=self.team_role, source="task")
            if recorder is not None:
                try:
                    recorder.event(
                        "model_route", action=route["action"],
                        model=route["model"], provider=route["provider"],
                        previous_model=previous_model, model_changed=changed,
                        reasons=route["reasons"], tags=route["tags"],
                        requirements=route["requirements"], role=self.team_role)
                    if changed:
                        recorder.event(
                            "model_switch", from_model=previous_model,
                            to_model=route["model"],
                            reason=reason_text(route) or "configuration",
                            route_action=route["action"], role=self.team_role)
                    recorder.update_meta(
                        route_action=route["action"],
                        previous_model=previous_model)
                except Exception:  # noqa: BLE001 — 事件旁路
                    pass
            if route["action"] == "degrade":
                self.log.warning(
                    "任务 %s 模型能力降级（%s，model=%s）",
                    task.id, reason_text(route), route["model"])
                append_progress(
                    task.path,
                    f"⚠ 模型能力检查降级：{reason_text(route)}"
                    f"（模型 {route['model']}，不静默更换）")
        except Exception:  # noqa: BLE001 — 路由检查旁路，失败不阻断任务
            self.log.warning("模型路由能力检查失败（忽略）", exc_info=True)
            route = None

        # CTX-03：把进度状态外化到结构化 sidecar（任务正文/历史之外），
        # 版本号随每次进度更新递增，断点续跑/上下文压缩后可按需读取摘要。
        try:
            from .task_state import tasks_dir_for_path, update_state
            update_state(
                tasks_dir_for_path(task.path), task.id,
                status="in_progress",
                phase="resuming" if getattr(task, "resume_run", False) else "starting",
                resume=bool(getattr(task, "resume_run", False)),
                run_id=result.run_id)
        except Exception:  # noqa: BLE001 — 状态外化旁路
            self.log.warning("任务进度状态初始化失败（忽略）", exc_info=True)

        # 预算硬闸：启用时为本次任务建计量器（子代理共享）
        budget_tracker = None
        self._budget_tracker = None
        try:
            cfg = get_budget_config()
            if cfg.enabled:
                budget_tracker = BudgetTracker(self.project.name, task.id, config=cfg)
                self._budget_tracker = budget_tracker
        except Exception:  # noqa: BLE001 — 计量器初始化失败不阻断任务
            self.log.warning("预算计量器初始化失败（忽略）", exc_info=True)

        def _on_progress(line: str) -> None:
            append_progress(task.path, line)
            try:
                from .task_state import record_progress_line
                record_progress_line(task.path, line, run_id=result.run_id)
            except Exception:  # noqa: BLE001 — 状态外化旁路
                pass
            if recorder is not None:
                try:
                    recorder.progress(line)
                except Exception:  # noqa: BLE001 — 台账旁路
                    pass

        try:
            if route is not None and route.get("action") == "reject":
                raise _RouteRejected(
                    "模型路由能力检查未通过："
                    f"{'; '.join(route.get('reasons') or [])}"
                    f"（model={route.get('model')}，"
                    f"context={route.get('tags', {}).get('context_tokens')}，"
                    f"need~{route.get('requirements', {}).get('context_tokens')}）")
            response = self._agent_loop(
                task, guide_content, skills or [], usage_out=usage,
                stop_event=stop_event,
                created_bugs_out=created_bugs,
                created_bug_severities_out=bug_severities,
                on_progress=_on_progress,
                recorder=recorder,
                budget_tracker=budget_tracker,
                evidence_out=evidence,
                transaction_out=transaction_out,
                activity=getattr(self, "_activity_handle", None))
            sub_u = usage.pop("_subagent_usage", {})
            result.turns = int(usage.get("turns", 0)) + int(sub_u.get("turns", 0))
            result.prompt_tokens = int(usage.get("prompt_tokens", 0)) + int(sub_u.get("prompt_tokens", 0))
            result.completion_tokens = int(usage.get("completion_tokens", 0)) + int(sub_u.get("completion_tokens", 0))
            result.cached_tokens = int(usage.get("cached_tokens", 0)) + int(sub_u.get("cached_tokens", 0))
            result.cache_write_tokens = int(usage.get("cache_write_tokens", 0)) + int(sub_u.get("cache_write_tokens", 0))
            result.summary = response.summary
            result.notes = response.notes
            result.files_changed = response.files_changed
            result.review_disputes = list(response.review_disputes or [])
            result.created_bugs = list(created_bugs)
            result.blocking_bugs = any(
                s in BLOCKING_BUG_SEVERITIES for s in bug_severities)
            result.reassigned_to = str(usage.pop("_reassigned_to", "") or "")
            bug_gate = _bug_gate(self.team_role, response.action,
                                 len(created_bugs), result.blocking_bugs)

            if result.reassigned_to:
                # PM 调用了 reassign_task 直接转交责任角色：保持任务 open，等待下游认领
                if use_worktree:
                    self._cleanup_worktree_changes(wt_path)
                result.outcome = "open"
            elif bug_gate == "done":
                # 只有 minor 问题：Bug 已登记，本任务直接完成，不进入等待回归循环
                if use_worktree:
                    self._cleanup_worktree_changes(wt_path)
                result.outcome = "done"
                result.review = self._skipped_review(
                    "仅登记 minor 问题，不等待回归（Bug 任务已在队列）")
            elif bug_gate == "wait":
                # 只读验证角色（QA/ui_critic/security）存在 blocker/major：
                # 等待前置 Bug 修复后再回归，不能直接归档 done
                if use_worktree:
                    self._cleanup_worktree_changes(wt_path)
                result.wait_retest = True
                result.outcome = "open"
            elif response.action == "completed":
                if not self.produces_code:
                    # 只读角色（PM / 默认只读 QA）免提交与 diff 审查，直接完成
                    result.outcome = "done"
                    result.review = self._skipped_review("只读/验证角色免代码提交与 diff 审查")
                elif self.is_git_repo and self.worktree_isolation:
                    outcome, review = self._complete_with_review(task, response, result)
                    result.outcome = outcome
                    result.review = review
                else:
                    # 未开启隔离/提交合并或非 git 项目：无自动提交/合并，改动直接保留在工作区供人工检查
                    outcome, review = self._review_non_git(task, response, result)
                    result.outcome = outcome
                    result.review = review
            elif response.action == "split":
                # 需求拆分完成：原任务已圆满拆解交接，标记为 done 并进入 tasks/done/ 归档
                if use_worktree:
                    self._cleanup_worktree_changes(wt_path)
                result.outcome = "done"
                result.review = self._skipped_review("需求拆分完成，免代码审查直接归档")
            else:
                if use_worktree:
                    self._cleanup_worktree_changes(wt_path)
                result.outcome = "blocked" if response.action == "blocked" else "cancelled"
        except _RouteRejected as e:
            self.log.warning("任务 %s %s", task.id, e)
            result.outcome = "blocked"
            result.block_reason = "capability_mismatch"
            result.summary = "模型路由能力检查未通过"
            result.notes = str(e)
            append_progress(task.path, f"⛔ {result.notes}")
        except BudgetExceeded as e:
            self.log.warning("任务 %s 触发预算硬闸（%s）：%s", task.id, e.scope, e)
            sub_u = usage.get("_subagent_usage", {}) or {}
            result.outcome = "blocked"
            result.block_reason = "budget_exceeded"
            result.notes = f"预算超限（{e.scope}）：{e}"
            result.turns = int(usage.get("turns", 0)) + int(sub_u.get("turns", 0))
            result.prompt_tokens = (int(usage.get("prompt_tokens", 0))
                                    + int(sub_u.get("prompt_tokens", 0)))
            result.completion_tokens = (int(usage.get("completion_tokens", 0))
                                        + int(sub_u.get("completion_tokens", 0)))
            append_progress(task.path, f"⛔ {result.notes}；worktree 成果保留，"
                                       "已停止本次执行")
            # 不清理 worktree：预算超限 ≠ 成果无效，保留供调高预算后续跑
        except LLMError as e:
            self.log.error("任务 %s 调用大模型失败：%s", task.id, e)
            result.llm_error = str(e)
            result.notes = f"调用大模型失败：{e}"
            result.turns = int(usage.get("turns", 0))
            result.prompt_tokens = int(usage.get("prompt_tokens", 0))
            result.completion_tokens = int(usage.get("completion_tokens", 0))
            if use_worktree and not self._transaction_rollback_reason(result):
                self._cleanup_worktree_changes(wt_path)
        except TaskStopped:
            self.log.warning("任务 %s 已被用户在看板强制停止", task.id)
            result.outcome = "cancelled"
            result.notes = "已被用户在看板强制停止"
            result.turns = int(usage.get("turns", 0))
            result.prompt_tokens = int(usage.get("prompt_tokens", 0))
            result.completion_tokens = int(usage.get("completion_tokens", 0))
            append_progress(task.path, "⏹ 已被用户在看板强制停止（可按需重新入队）")
            if use_worktree and not self._transaction_rollback_reason(result):
                self._cleanup_worktree_changes(wt_path)
        except Exception as e:  # noqa: BLE001 — 单任务失败不能拖垮调度循环
            self.log.exception("任务 %s 执行出现未预期异常", task.id)
            result.llm_error = str(e)
            result.notes = f"执行异常：{e}"
            result.turns = int(usage.get("turns", 0))
            result.prompt_tokens = int(usage.get("prompt_tokens", 0))
            result.completion_tokens = int(usage.get("completion_tokens", 0))
            if use_worktree and not self._transaction_rollback_reason(result):
                self._cleanup_worktree_changes(wt_path)

        # 事务沙盒收口（SEC-01 MVP）：成功/审查失败默认 commit；取消/执行异常
        # 按配置回滚 worktree。回滚失败保留现场并标 blocked 原因供人工处理。
        self._finalize_transaction(result, transaction_out, recorder)

        # 完成证据（P1）：汇总本次运行实际发生的验证命令/截图/门禁结论，
        # 附在完成声明旁并写入运行台账；没有证据时也明确标注，不假装已验证
        result.evidence = {
            "changed_files": list(result.files_changed or []),
            "verification": list(evidence.get("verification") or []),
            "screenshots": int(evidence.get("screenshots") or 0),
            "ci": str(getattr(result.ci, "verdict", "") or ""),
            "quality": str(getattr(result.quality, "verdict", "") or ""),
            "security": str(getattr(result.security, "verdict", "") or ""),
            "review": str(getattr(result.review, "verdict", "") or ""),
            "harness": dict(evidence.get("harness") or {}),
            "transaction": dict(result.transaction or {}),
            "injection_suspected": bool(evidence.get("injection_suspected")),
        }
        if result.outcome == "done":
            evidence_text = self._evidence_text(result.evidence)
            if evidence_text:
                result.notes = ((result.notes + "\n") if result.notes else "") \
                    + f"[完成证据] {evidence_text}"

        # 任务结束后移除 worktree：改动要么已安全合入/落地，要么已放弃，避免残留未跟踪目录。
        # 审查不通过/审查失败例外：WIP 提交保留在分支上供返工续作或人工裁决，
        # worktree 同步保留（D8/D9：审查受阻 ≠ 成果无效）。
        # 回滚失败例外：保留现场供人工检查/二次回滚（与设计文档「失败保留现场」一致）。
        review_kept = getattr(result.review, "verdict", "") in ("fail", "error")
        tx_failed = str((result.transaction or {}).get("status") or "") == "rollback_failed"
        if (use_worktree and result.outcome in ("done", "cancelled", "open")
                and not review_kept and not tx_failed):
            self.remove_worktree(wt_path=wt_path, branch=branch if self.per_task_worktree else None)

        controls.end(self.project.name, task.id)
        result.duration_seconds = round(time.monotonic() - started, 1)
        self.log.info(
            "任务 %s 结束：%s（%.1fs）%s",
            task.id, result.outcome, result.duration_seconds,
            result.commit and f"commit={result.commit}",
        )
        # 用量台账：失败的任务也记（token 已真实消耗）；记录失败绝不影响任务
        try:
            from .usage import get_usage_store
            get_usage_store().record(
                self.project.name, task.id, result.outcome, result.turns,
                result.prompt_tokens, result.completion_tokens, self.llm.model,
                role=self.team_role, agent_name=self.agent_name,
                cached_tokens=result.cached_tokens,
                cache_write_tokens=result.cache_write_tokens)
        except Exception:  # noqa: BLE001 — 台账是旁路，任何异常都吞掉
            self.log.warning("用量记录失败（可忽略）", exc_info=True)
        # 任务结束提醒：完成/受阻时提示音 + 系统通知（wait_retest / cancelled 不提醒，防骚扰）
        if not result.wait_retest:
            try:
                from .notify import notify_task_end
                notify_task_end(self.project.name, task.id, task.title, result.outcome)
            except Exception:  # noqa: BLE001 — 提醒是旁路，任何异常都吞掉
                self.log.warning("任务提醒失败（可忽略）", exc_info=True)
        # 运行台账收尾（V1-R1）：用量工件 + run_end；旁路失败不影响返回值
        if recorder is not None:
            try:
                recorder.artifact("usage.json", json.dumps({
                    "turns": result.turns,
                    "prompt_tokens": result.prompt_tokens,
                    "completion_tokens": result.completion_tokens,
                    "model": self.llm.model,
                    "role": self.team_role,
                    "agent_name": self.agent_name,
                }, ensure_ascii=False, indent=2))
                if result.evidence:
                    recorder.event("completion_evidence", **result.evidence)
                recorder.finish(
                    result.outcome, self._exit_reason(result),
                    tokens={"prompt_tokens": result.prompt_tokens,
                            "completion_tokens": result.completion_tokens},
                    commit=str(getattr(result, "commit", "") or result.wip_commit or ""),
                    review_verdict=str(getattr(result.review, "verdict", "") or ""),
                    risk_level=str(getattr(getattr(result, "risk", None), "level", "") or ""),
                    risk_approval=str((result.merge_approval or {}).get("decision", "") or ""),
                    evidence=result.evidence)
            except Exception:  # noqa: BLE001 — 台账旁路
                self.log.warning("运行台账收尾失败（可忽略）", exc_info=True)
            finally:
                self._run_recorder = None
        # CTX-03：收尾写回结构化进度状态（含最终阶段、摘要与续跑标记）
        try:
            from .task_state import tasks_dir_for_path, update_state
            phase_for_outcome = {
                "done": "done", "blocked": "blocked",
                "cancelled": "cancelled", "open": "handoff",
            }.get(str(result.outcome), str(result.outcome))
            update_state(
                tasks_dir_for_path(task.path), task.id,
                status=str(result.outcome),
                phase=phase_for_outcome,
                summary=result.summary or result.notes or "",
                resume=bool(result.outcome in ("blocked", "cancelled")),
                run_id=result.run_id)
        except Exception:  # noqa: BLE001 — 状态外化旁路
            self.log.warning("任务进度状态收尾失败（忽略）", exc_info=True)
        self._budget_tracker = None
        return result

    # ---- Agent 循环 ----

    def _agent_loop(self, task: Task, guide_content: str, skills: list[Skill],
                    on_progress=None, usage_out: dict | None = None,
                    stop_event=None,
                    created_bugs_out: list[str] | None = None,
                    created_bug_severities_out: list[str] | None = None,
                    recorder=None,
                    budget_tracker=None,
                    evidence_out: dict | None = None,
                    transaction_out: dict | None = None,
                    activity=None) -> AgentResponse:
        use_worktree = self.is_git_repo and self.worktree_isolation and self.produces_code
        work_root = self._task_worktree(task) if use_worktree else self.project.path
        branch = ""
        if use_worktree:
            branch = self._prepare_worktree(task)
            self.log.debug("worktree 就绪，工作分支：%s（路径 %s）", branch, work_root)

        tx = None
        cfg_tx = self.transaction_cfg
        if cfg_tx is not None and getattr(cfg_tx, "enabled", False):
            if use_worktree:
                from .process_guard import isolation_level

                tx = TaskTransaction.start(
                    work_root, run_id=getattr(recorder, "run_id", "") if recorder else "",
                    mode=getattr(cfg_tx, "mode", "worktree"),
                    project=self.project.name, task_id=task.id,
                    branch=branch if use_worktree else "",
                    isolation=isolation_level(self.exec_sandbox))
                if tx is not None:
                    if transaction_out is not None:
                        transaction_out["tx"] = tx
                    if recorder is not None:
                        recorder.event("transaction_start", transaction_id=tx.transaction_id,
                                       base_commit=tx.base_commit, mode=tx.mode,
                                       project=tx.project, task_id=tx.task_id,
                                       isolation=tx.isolation)
                        try:
                            # 初始 running 工件：进程崩溃/强杀后仍可人工定位与回滚
                            recorder.artifact(
                                "transaction.json",
                                json.dumps(tx.to_record("running"),
                                           ensure_ascii=False, indent=2))
                        except Exception:  # noqa: BLE001 — 台账旁路
                            pass
                else:
                    reason = "无提交历史或不是 Git 仓库，无法建立事务基线"
                    append_progress(task.path, f"ℹ 事务沙盒跳过：{reason}")
                    if recorder is not None:
                        try:
                            recorder.event("transaction_skipped", reason=reason,
                                           mode=getattr(cfg_tx, "mode", "worktree"))
                        except Exception:  # noqa: BLE001 — 台账旁路
                            pass
            else:
                reason = "未启用每任务 worktree"
                if not self.produces_code:
                    reason = "只读角色不产生代码，无需事务"
                append_progress(task.path, f"ℹ 事务沙盒跳过（{reason}）")
                if recorder is not None:
                    try:
                        recorder.event("transaction_skipped", reason=reason,
                                       mode=getattr(cfg_tx, "mode", "worktree"))
                    except Exception:  # noqa: BLE001 — 台账旁路
                        pass

        if self.runner == "external":
            return self._agent_loop_external(
                task, work_root, isolated_worktree=use_worktree,
                guide_content=guide_content,
                stop_event=stop_event, budget_tracker=budget_tracker,
                evidence_out=evidence_out, usage_out=usage_out,
                transaction=tx)

        # 技能正文按任务新鲜预载：read_skill 工具直接查内存，不碰文件系统；
        # env-setup 正文动态追加「镜像源测速优选」段（有测速结果时）——模型
        # 无需先调 speedtest_mirrors 也能按最快源下载
        enabled = self._enabled_tools()
        bodies = skill_bodies(skills)
        if self.mirror_runtime is not None and "env-setup" in bodies:
            bodies["env-setup"] = decorate_skill_body(
                "env-setup", bodies["env-setup"], self.mirror_runtime)
        # 任务启动扫描：可选先把缺失工具目录持久写入用户 PATH（env.path_autofix，
        # 只增不删、失败不阻断），再生成工具地图进系统提示词——模型不用再自己
        # 一轮轮探测命令装在哪（npm 不在 PATH 的事故教训）
        tool_map = None
        try:
            if self.path_autofix:
                persist_path_dirs(_tool_path_dirs())
            tool_map = scan_tool_env()
            if tool_map["extra_dirs"]:
                self.log.info("任务启动工具扫描：注入会话 PATH %s；发现的命令：%s",
                              "; ".join(tool_map["extra_dirs"]),
                              ", ".join(sorted(tool_map["tools"])) or "（无）")
        except Exception:  # noqa: BLE001 — 扫描是旁路增强，失败不阻断任务
            self.log.warning("任务启动工具扫描失败（忽略）", exc_info=True)
        # 构建本地调试会话（DebugSession）
        session = None
        try:
            from .config import resolve_debug_hosts
            from .debug_session import DebugSession
            effective_hosts = resolve_debug_hosts(self.local_debug, self.project.debug_allowed_hosts)
            session = DebugSession(
                root=work_root,
                allowed_commands=self.allowed_commands,
                local_debug=self.local_debug,
                effective_hosts=effective_hosts,
                extra_env=self.extra_env,
                stop_event=stop_event,
                transaction=tx,
            )
        except Exception:
            self.log.warning("初始化调试会话失败（可忽略）", exc_info=True)

        # 批次共享剪贴板（Phase 1）：同一父需求下的跨角色临时状态。
        # 无 claims（单元测试直构）或无状态目录时不注入，工具会明确报错。
        session_bus = None
        try:
            state_dir = getattr(self.claims, "state_dir", None) if self.claims is not None else None
            if state_dir is not None:
                from .session_bus import SessionBus
                session_bus = SessionBus(
                    self.project, state_dir, task,
                    tasks_dir=Path(task.path).parent,
                    actor=self.team_role or self.agent_name or "agent")
        except Exception:  # noqa: BLE001 — 共享剪贴板是旁路
            self.log.warning("初始化批次共享剪贴板失败（忽略）", exc_info=True)

        ctx = ToolContext(root=work_root,
                          allowed_commands=self.allowed_commands,
                          skills=bodies,
                          knowledge_refs=self.project.knowledge_refs or [],
                          enabled_tools=enabled,
                          approval_gate=self._make_approval_gate(task),
                          stop_event=stop_event, extra_env=self.extra_env,
                          sandbox=self.exec_sandbox,
                          code_graph_cfg=self.code_graph_cfg,
                          code_graph_cache_dir=getattr(self, "_code_graph_cache_dir", None),
                          mirror_runtime=self.mirror_runtime,
                          current_task=task,
                          session_bus=session_bus,
                          session=session,
                          team_roles=self.team_roles,
                          current_role=self.team_role,
                          project_name=self.project.name,
                          produces_code=self.produces_code,
                          max_split_depth=self.max_split_depth,
                          llm_config=self.llm,
                          run_recorder=recorder,
                          activity=activity,
                          budget_tracker=budget_tracker,
                          transaction=tx,
                          rework_verification_required=bool(
                              self.produces_code
                              and self._review_round_of(task) > 0
                              and not bool(getattr(task, "review_no_tests", False))
                              and bool(getattr(
                                  self.review_cfg,
                                  "require_rework_verification", True))))
        client = LLMClient(self.llm)
        client.budget = budget_tracker
        client.activity = activity
        if recorder is not None:
            # 台账事件出口：模型调用事件由 LLMClient 统一上报
            client.event_sink = recorder.event
        # 架构黑板报（Phase 1）：读当前工作根（worktree/项目根）的 ARCHITECTURE.md，
        # 只读注入系统提示词；文件不存在则本节为空，不占上下文。
        architecture = ""
        try:
            arch_path = Path(work_root) / ARCHITECTURE_FILE
            if arch_path.is_file():
                architecture = arch_path.read_text(encoding="utf-8")[:20000]
        except OSError as e:
            self.log.debug("读取架构黑板报失败（忽略）：%s", e)
        # 项目经验记忆（Phase 2）：PROJECT_NOTES.md 同款只读注入，文件不存在即省略。
        notes = ""
        long_term = False
        try:
            notes_path = Path(work_root) / NOTES_FILE
            if notes_path.is_file():
                notes = notes_path.read_text(encoding="utf-8")[:8000]
            long_term = (Path(work_root) / LONG_TERM_FILE).is_file()
        except OSError as e:
            self.log.debug("读取项目经验记忆失败（忽略）：%s", e)
        sys_prompt = build_system_prompt(self.project, guide_content, self.is_git_repo,
                                         skills=skills, tools=enabled,
                                         permission_mode=self.permission_mode,
                                         tool_map=tool_map,
                                         in_worktree=use_worktree,
                                         architecture=architecture,
                                         notes=notes,
                                         long_term=long_term,
                                         nested_repos=self.gitlinks,
                                         knowledge_refs=self.project.knowledge_refs or [])
        if self.extra_system_prompt:
            sys_prompt = sys_prompt.rstrip() + "\n\n" + self.extra_system_prompt
        self._rec_event("prompt_cache", **prompt_cache_info(sys_prompt))
        client.reset(sys_prompt)

        try:
            resp = client.run_task_loop(self._build_task_prompt(task, enabled), ctx,
                                        max_turns=self._effective_max_turns(),
                                        on_progress=on_progress)
        except FinishSignal as sig:
            # run_task_loop 内部会捕获并转换；这里兜底处理（替身/异常路径）
            resp = finish_response(sig.payload)
        finally:
            if evidence_out is not None:
                evidence_out.update(ctx.evidence)
            if created_bugs_out is not None and ctx.created_bugs:
                created_bugs_out.extend(ctx.created_bugs)
            if (created_bug_severities_out is not None
                    and ctx.created_bug_severities):
                created_bug_severities_out.extend(ctx.created_bug_severities)
            if usage_out is not None and ctx.reassigned_to:
                usage_out["_reassigned_to"] = ctx.reassigned_to
            if usage_out is not None and ctx.subagent_usage:
                usage_out["_subagent_usage"] = ctx.subagent_usage
            if session is not None:
                if tx is not None:
                    try:
                        tx.note_services(session.services.active_snapshot())
                    except Exception:  # noqa: BLE001 — 事务旁路
                        self.log.warning("记录事务服务快照失败（忽略）", exc_info=True)
                try:
                    session.close()
                except Exception:
                    pass
            # 任务级资源收尾（LSP server 子进程等）
            ctx.close()
            # 任何结束路径（含 LLM 异常）都回收 token 计量
            if usage_out is not None:
                usage_out.update(getattr(client, "usage", {}) or {})

        # 完成声明校验（P1）：小组模式下 PM 声称 completed 必须有证据——
        # 确实 create_tasks 拆分过，或确有文件变更。实测出现过幻觉拆分
        #（0 个工具事件 + finish(completed)）静默归档 done，比 blocked 更危险。
        if (resp.action == "completed" and getattr(self, "team_enabled", False)
                and getattr(self, "team_role", "") == "pm" and not resp.files_changed
                and "create_tasks" not in getattr(client, "dispatched_tools", [])):
            self.log.warning("任务 %s 完成声明缺证据（未拆分且无文件变更），降级 blocked", task.id)
            resp.action = "blocked"
            resp.notes = (str(resp.notes or "").strip()
                          + "\n[完成声明校验] 声称完成但未创建子任务且无文件变更，"
                            "已降级 blocked——请重新入队由 Agent 实际执行。").strip()
        return resp

    # ---- worktree 管理 ----

    def _prepare_worktree(self, task: Task | None = None) -> str:
        """创建或复用 worktree，返回其工作分支名。"""
        return self.worktree_mgr.setup(
            task,
            tasks_dir=self.project.tasks_dir,
            guide_file=self.project.guide_file,
        )

    def _branch_exists(self, branch: str) -> bool:
        return self.worktree_mgr.branch_exists(branch)

    def _cleanup_worktree_changes(self, wt_path: Path | None = None) -> None:
        """任务结束后清空 worktree 的未提交改动。"""
        self.worktree_mgr.cleanup(wt_path)

    def remove_worktree(self, wt_path: Path | None = None, branch: str | None = None) -> None:
        """整个移除 worktree（任务全部完成后调用，避免主仓库出现未跟踪目录）。"""
        self.worktree_mgr.remove(wt_path, branch)
        if branch and self.per_task_worktree:
            self.git.delete_branch(branch, force=True)

    # ---- 提交、审查门与合并 ----

    def _review_active(self) -> tuple[bool, str]:
        """审查门是否生效：返回 (active, skip_reason)。

        生效条件 = 审查开关开启（项目级覆盖全局）+ 审查模型已配置；运行时
        守卫在此兜底拦截模型互斥冲突（防手改 yaml 绕过配置层校验）。
        """
        cfg = self.review_cfg
        if not review_enabled_for(cfg, self.project):
            return False, "审查未开启"
        if self.review_llm is None:
            return False, "未配置审查模型"
        try:
            assert_review_model_distinct(self.llm, self.review_llm,
                                         context=f"项目 {self.project.name} 的 review")
        except ValueError as e:
            # 运行时守卫：冲突时跳过并告警，绝不执行同模型审查（R4 第三层）
            self.log.warning("模型互斥守卫拦截：%s（本次跳过审查）", e)
            return False, "审查模型与任务模型冲突（守卫拦截）"
        return True, ""

    def _review_diff(self, task: Task | None = None,
                     wt_path: Path | None = None,
                     base_branch: str | None = None,
                     work_branch: str | None = None) -> str:
        """待合并改动 diff：相对基准分支 merge-base 的累计改动（含返工轮 WIP 提交）。"""
        target_wt = wt_path or self._task_worktree(task)
        wt_git = Git(target_wt)
        base = base_branch or self._base_branch()
        branch = work_branch or self._task_branch(task)
        if not self.git.has_commits():
            try:
                # 零提交空仓库：直接读取 worktree 上的改动
                return wt_git.run("show", "--stat", "--patch", "HEAD")
            except GitError:
                return ""
        try:
            self.git.run("merge-base", base, branch)
        except GitError:
            try:
                return wt_git.run("diff", f"{base}...HEAD")
            except GitError:
                return ""
        return self.git.run("diff", f"{base}...{branch}")

    def _review_allow_test_commands(self, task: Task) -> bool:
        """审查是否可跑测试：全局开关且任务未声明 review_no_tests。"""
        return bool(self.review_cfg.allow_test_commands) and not bool(
            getattr(task, "review_no_tests", False))

    def _changed_files(self, wt_path: Path, base_branch: str | None) -> list[str]:
        """本次任务分支相对基线的变更文件（用于确定性质量门）。"""
        wt_git = Git(wt_path)
        base = base_branch or self._base_branch()
        try:
            out = wt_git.run("diff", "--name-only", f"{base}...HEAD")
        except GitError:
            try:
                out = wt_git.run("show", "--pretty=format:", "--name-only", "HEAD")
            except GitError:
                return []
        return [line.strip() for line in out.splitlines() if line.strip()]

    def _changed_files_workspace(self, work_root: Path) -> list[str]:
        """工作区模式下的未提交变更文件（git status，含未跟踪、不含 ignored）。"""
        try:
            out = Git(work_root).run("status", "--porcelain", "--untracked-files=all")
        except GitError:
            return []
        files: list[str] = []
        for line in out.splitlines():
            if len(line) < 4:
                continue
            path = line[3:].strip()
            if " -> " in path:
                path = path.split(" -> ", 1)[1]
            path = path.strip().strip('"')
            if path:
                files.append(path)
        return files

    def _run_ci_gate(self, task: Task, work_root: Path,
                     repo: Git | None, result: TaskResult | None = None) -> object | None:
        """执行项目级 CI 门禁；返回 None 表示通过/未启用，否则返回合成审查结论。"""
        ci = getattr(self.project, "ci", None)
        if ci is None or not ci.enabled:
            return None
        from .ci_gate import run_ci_gate
        from .review import VERDICT_ERROR, VERDICT_FAIL, ReviewIssue, ReviewResult

        append_progress(task.path, "🧪 CI 门禁开始（lint / 类型 / 构建 / 测试）")
        self._activity_stage(phase="merging", action="ci_gate",
                             target="lint / 类型 / 构建 / 测试")
        self._rec_event("ci_start", steps=[s.name for s in ci.steps])
        started = time.monotonic()

        def _on_step(step) -> None:
            from .runlog import redact_text
            self._rec_event("ci_step", name=step.name, verdict=step.verdict,
                            exit_code=step.exit_code, duration_ms=step.duration_ms,
                            error=redact_text(step.error, 500),
                            output=redact_text((step.output or "")[-800:], 800))

        ci_result = run_ci_gate(
            ci, work_root=work_root, allowed_commands=self.allowed_commands,
            stop_event=get_task_controls().event(self.project.name, task.id),
            extra_env=self.extra_env, repo=repo, on_step=_on_step)
        self._record_ci_artifact(ci_result)
        if result is not None:
            result.ci = ci_result

        if ci_result.verdict in ("pass", "warn", "skipped"):
            elapsed = time.monotonic() - started
            append_progress(task.path, f"✅ {ci_result.summary}（{elapsed:.1f}s）")
            return None

        from .runlog import redact_text
        if ci_result.verdict == "error":
            append_progress(task.path, f"⚠ CI 门禁中止：{redact_text(ci_result.error, 300)}")
            return ReviewResult(verdict=VERDICT_ERROR, source="ci",
                                summary=ci_result.summary or "CI 门禁中止",
                                error=redact_text(ci_result.error, 2000) or "CI 门禁中止")
        failed = ci_result.failed_steps()
        names = "、".join(s.name for s in failed)
        append_progress(task.path, f"⛔ CI 门禁失败：{names}（详见任务正文「## CI 门禁结果」）")
        issues = []
        for step in failed:
            detail = (step.error + "\n" + step.output).strip()
            issues.append(ReviewIssue(
                file="", severity="blocker",
                message=f"[{step.name}] {redact_text(detail[-1200:], 1200)}".strip()))
        from .review import cap_review_issues
        return cap_review_issues(
            ReviewResult(verdict=VERDICT_FAIL, source="ci",
                         summary=f"CI 门禁失败：{names}", issues=issues),
            self.review_cfg.max_issues)

    def _run_quality_gate(self, task: Task, work_root: Path, repo: Git | None,
                          result: TaskResult | None = None,
                          base_branch: str | None = None) -> object | None:
        """执行确定性质量门（VAL-01）；返回 None 表示通过/未启用。

        worktree 模式用「基线分支...HEAD」取变更；工作区模式（默认不自动提交）
        改用 `git status` 取未提交变更，并以 HEAD 作为基线读取旧内容。非 git
        项目仍跳过并记录原因。
        """
        cfg = getattr(self.project, "quality_gate", None)
        if cfg is None or not cfg.enabled:
            return None
        from .quality_gate import run_quality_gate
        from .review import VERDICT_ERROR, VERDICT_FAIL, ReviewIssue, ReviewResult

        gate_repo = repo
        base_ref = base_branch or self._base_branch()
        if gate_repo is None:
            if not self.is_git_repo:
                append_progress(task.path, "ℹ 确定性质量门跳过（非 git 项目无提交基线）")
                return None
            gate_repo = Git(work_root)
            files = self._changed_files_workspace(work_root)
            base_ref = "HEAD"
        else:
            files = self._changed_files(work_root, base_branch)
        append_progress(task.path, f"🧪 确定性质量门开始（{len(files)} 个变更文件）")
        self._activity_stage(phase="merging", action="quality_gate",
                             target=f"{len(files)} 个变更文件")
        self._rec_event("quality_start", files=len(files))
        quality_result = run_quality_gate(
            cfg, work_root=work_root, changed_files=files,
            base_ref=base_ref, repo=gate_repo,
            stop_event=get_task_controls().event(self.project.name, task.id))
        self._record_quality_artifact(quality_result)
        if result is not None:
            result.quality = quality_result

        if quality_result.verdict in ("pass", "skipped"):
            append_progress(task.path, f"✅ {quality_result.summary}")
            return None

        from .runlog import redact_text
        if quality_result.verdict == "error":
            append_progress(task.path, f"⚠ 质量门中止：{redact_text(quality_result.error, 300)}")
            return ReviewResult(verdict=VERDICT_ERROR, source="quality",
                                summary=quality_result.summary or "质量门中止",
                                error=redact_text(quality_result.error, 2000) or "质量门中止")

        blocking = quality_result.blocking_issues(cfg.fail_on)
        append_progress(task.path,
                        f"⛔ 质量门未通过：{quality_result.summary}"
                        "（详见任务正文「## 质量门结果」）")
        issues = [
            ReviewIssue(file=i.file, line=i.line, severity=i.severity,
                        message=f"[{i.rule}] {i.message}"
                                + (f"（证据：{i.evidence}）" if i.evidence else ""))
            for i in blocking
        ]
        from .review import cap_review_issues
        return cap_review_issues(
            ReviewResult(verdict=VERDICT_FAIL, source="quality",
                         summary=quality_result.summary, issues=issues),
            self.review_cfg.max_issues)

    def _run_security_audit(self, task: Task, work_root: Path, repo: Git | None,
                           result: TaskResult | None = None,
                           base_branch: str | None = None) -> object | None:
        """独立安全审查轮（确定性）：默认在 AI 审查前跑密钥 + 可选 CVE。

        不额外调用模型；失败时返回 ReviewResult(source=security) 阻断合入。
        """
        if not bool(getattr(self.review_cfg, "security_enabled", True)):
            return None
        from .quality_gate import run_security_audit
        from .review import VERDICT_ERROR, VERDICT_FAIL, ReviewIssue, ReviewResult

        cfg = self.project.quality_gate or ProjectQualityConfig(
            enabled=True, cve_mode="off")
        if repo is not None:
            files = self._changed_files(work_root, base_branch)
        elif self.is_git_repo:
            files = self._changed_files_workspace(work_root)
        else:
            files = []
        if not files:
            return None
        append_progress(task.path, f"🛡 独立安全审查开始（{len(files)} 个变更文件）")
        self._activity_stage(phase="merging", action="security_review",
                             target=f"{len(files)} 个变更文件")
        audit = run_security_audit(
            cfg, work_root=work_root, changed_files=files, repo=repo,
            stop_event=get_task_controls().event(self.project.name, task.id),
            fail_on=self.review_cfg.security_fail_on)
        self._record_security_artifact(audit)
        if result is not None:
            result.security = audit
        if audit.verdict in ("pass", "skipped"):
            append_progress(task.path, f"✅ {audit.summary}")
            return None
        from .runlog import redact_text
        if audit.verdict == "error":
            # 停止/环境故障不是代码缺陷：按 error 保持待审补跑，不误判返工
            return ReviewResult(verdict=VERDICT_ERROR, source="security",
                                summary=audit.summary or "安全审查中止",
                                error=redact_text(audit.error, 2000))
        from .review import cap_review_issues
        blocking = audit.blocking_issues(self.review_cfg.security_fail_on)
        issues = [
            ReviewIssue(file=i.file, line=i.line, severity=i.severity,
                        message=f"[{i.rule}] {i.message}"
                                + (f"（证据：{i.evidence}）" if i.evidence else ""))
            for i in blocking
        ]
        append_progress(task.path, f"⛔ {audit.summary}（详见任务正文「## 安全审查结果」）")
        return cap_review_issues(
            ReviewResult(verdict=VERDICT_FAIL, source="security",
                         summary=audit.summary, issues=issues),
            self.review_cfg.max_issues)

    @staticmethod
    def _gate_summary_text(result: TaskResult | None, attr: str) -> str:
        """门禁通过摘要（供审查提示词作为机器证据）；无则空串。"""
        gate = getattr(result, attr, None) if result is not None else None
        if gate is None or getattr(gate, "verdict", "") not in ("pass", "warn"):
            return ""
        summary = str(getattr(gate, "summary", "") or "passed")
        issues = getattr(gate, "issues", []) or []
        if issues:
            summary += f"; {len(issues)} non-blocking notices"
        if attr == "quality":
            # Security evidence must be explicit so the reviewer cannot mistake skipped checks for passes.
            checks = getattr(gate, "checks", None) or {}
            labels = {"secret_scan": "secret scan", "dependency_cve": "dependency CVE"}
            states = {"pass": "passed", "fail": "failed", "not_run": "not run",
                      "skipped": "skipped"}
            parts = []
            for key in ("secret_scan", "dependency_cve"):
                item = checks.get(key)
                if isinstance(item, dict) and item.get("status"):
                    parts.append(f"{labels.get(key, key)}: "
                                 f"{states.get(item['status'], item['status'])}")
            if parts:
                summary += "; " + ", ".join(parts)
            rules = sorted({str(getattr(i, "rule", "") or "") for i in issues
                            if getattr(i, "rule", "")})
            if rules:
                summary += ("; quality gate already covered rules: " + ", ".join(rules)
                            + " (do not repeat the same hard issues in review)")
        return summary

    def _transaction_rollback_reason(self, result: TaskResult) -> str:
        """按配置判断是否需要回滚（审查/CI/质量门失败不在默认触发集）。"""
        cfg = self.transaction_cfg
        if cfg is None or not getattr(cfg, "enabled", False):
            return ""
        rules = set(getattr(cfg, "rollback_on", []) or [])
        if result.outcome == "cancelled" and "cancelled" in rules:
            return "cancelled"
        if result.llm_error and "execution_error" in rules:
            return "execution_error"
        if (result.block_reason == "security_violation"
                and "security_violation" in rules):
            return "security_violation"
        return ""

    def _finalize_transaction(self, result: TaskResult, transaction_out: dict,
                              recorder=None) -> None:
        tx = (transaction_out or {}).get("tx")
        if tx is None:
            return
        reason = self._transaction_rollback_reason(result)
        if reason:
            tx_result = tx.rollback(reason)
        else:
            tx_result = tx.commit()
        result.transaction = tx_result.to_dict()
        if tx_result.status == "rollback_failed":
            result.block_reason = "transaction_rollback_failed"
            result.notes = ((result.notes + chr(10)) if result.notes else "") + (
                f"[事务回滚失败] {reason}：{tx_result.error}；worktree 已保留，"
                "请人工检查后处理")
            self.log.error("任务 %s 事务回滚失败：%s", result.task_id, tx_result.error)
        elif tx_result.status == "rolled_back":
            result.notes = ((result.notes + chr(10)) if result.notes else "") + (
                f"[事务回滚] {reason}：恢复 {tx_result.restored_files} 个文件、"
                f"删除 {tx_result.removed_files} 个未跟踪文件、"
                f"记录服务 {tx_result.services_stopped} 个")
            self.log.warning("任务 %s 事务已回滚（%s）", result.task_id, reason)
        if recorder is not None:
            try:
                event = ("transaction_rollback" if reason else "transaction_commit")
                recorder.event(event, **tx_result.to_dict())
                recorder.artifact("transaction.json",
                                  json.dumps(tx_result.to_dict(),
                                             ensure_ascii=False, indent=2))
            except Exception:  # noqa: BLE001 — 台账旁路
                self.log.warning("事务台账写入失败（忽略）", exc_info=True)
        if result.evidence:
            result.evidence["transaction"] = tx_result.to_dict()

    @staticmethod
    def _evidence_text(evidence: dict) -> str:
        """把完成证据收敛成一句可读摘要（不含命令参数/凭据）。"""
        parts: list[str] = []
        verification = [v for v in (evidence.get("verification") or [])
                        if isinstance(v, dict)]
        ok = sorted({str(v.get("kind") or "") for v in verification
                     if v.get("kind") and v.get("exit_code") == 0})
        failed = [v for v in verification if v.get("exit_code") != 0]
        if ok:
            parts.append("验证通过：" + "、".join(ok))
        if failed:
            parts.append(f"验证失败 {len(failed)} 次")
        shots = int(evidence.get("screenshots") or 0)
        if shots:
            parts.append(f"截图 {shots} 张")
        for key, label in (("ci", "CI"), ("quality", "质量门"), ("security", "安全审查")):
            verdict = str(evidence.get(key) or "")
            if verdict:
                states = {"pass": "通过", "fail": "未通过", "warn": "警告",
                          "skipped": "跳过", "error": "异常"}
                parts.append(f"{label} {states.get(verdict, verdict)}")
        harness = evidence.get("harness") or {}
        if isinstance(harness, dict) and harness.get("status"):
            parts.append(f"外部 Harness {harness['status']}")
        transaction = evidence.get("transaction") or {}
        if isinstance(transaction, dict) and transaction.get("status"):
            states = {"committed": "已提交", "rolled_back": "已回滚",
                      "rollback_failed": "回滚失败"}
            parts.append("事务" + states.get(transaction["status"],
                                            transaction["status"]))
        if evidence.get("injection_suspected"):
            parts.append("外部内容疑似注入，已拦截高影响操作")
        if not parts:
            parts.append("未采集到运行/截图/门禁证据")
        return "；".join(parts)

    def _run_review(self, task: Task, review_pending_path: Path | None,
                    wt_path: Path | None = None,
                    base_branch: str | None = None,
                    work_branch: str | None = None,
                    ci_summary: str = "", quality_summary: str = "",
                    security_summary: str = "",
                    disputes: list[dict] | None = None) -> object:
        """构建审查上下文并执行审查 agent（见 review.review_task）。"""
        from .review import review_task  # 局部导入避免 executor→review 循环依赖

        target_wt = wt_path or self.review_work_root(task)
        skills = self._load_skills_for_review()
        gate = self._make_approval_gate(task)
        prior = self._prior_review_issues(task)
        try:
            return review_task(
                self.project, task, target_wt,
                "", "",
                self._review_diff(task, wt_path=target_wt,
                                  base_branch=base_branch, work_branch=work_branch),
                self.review_llm,
                guide_content=self._load_guide(), skill_bodies=skills,
                knowledge_refs=self.project.knowledge_refs or [],
                allowed_commands=self.allowed_commands,
                approval_gate=gate,
                max_turns=(-1 if self.review_cfg.max_turns == -1 else max(1, self.review_cfg.max_turns)),
                allow_test_commands=self._review_allow_test_commands(task),
                extra_env=self.extra_env,
                run_recorder=self._rec(),
                budget_tracker=getattr(self, "_budget_tracker", None),
                ci_summary=ci_summary, quality_summary=quality_summary,
                security_summary=security_summary,
                max_issues=self.review_cfg.max_issues,
                prior_issues=prior, disputes=disputes,
                require_evidence=bool(getattr(
                    self.review_cfg, "require_evidence", True)),
                verify_repro=bool(getattr(
                    self.review_cfg, "verify_repro", True)),
                sandbox=self.exec_sandbox, code_graph_cfg=self.code_graph_cfg,
                code_graph_cache_dir=self._code_graph_cache_dir,
                parent_activity_id=str(getattr(getattr(self, "_activity_handle", None), "agent_id", "") or ""))
        finally:
            pass

    def _prior_review_issues(self, task: Task) -> list[dict]:
        """任务历史审查问题（含人工裁决）；台账不可用时返回空。"""
        try:
            from .runlog import get_run_store
            return get_run_store().review_issues_for_task(
                self.project.name, task.id)
        except Exception:  # noqa: BLE001 — 台账旁路
            self.log.warning("读取历史审查问题失败（忽略）", exc_info=True)
            return []

    def _load_skills_for_review(self) -> dict[str, str]:
        """审查 agent 的技能正文预载（与任务 agent 同库；read_skill 工具直接查内存）。"""
        try:
            bodies = {}
            if self.review_llm is not None:
                from .skills import load_skills, skills_for_project
                base = getattr(self, "skills_base", None)
                if base:
                    bodies = skill_bodies(skills_for_project(load_skills(base),
                                                            self.project.name))
            return bodies
        except Exception:  # noqa: BLE001 — 技能是旁路增强，失败不阻断审查
            self.log.warning("审查技能加载失败（忽略）", exc_info=True)
            return {}

    def _record_review_usage(self, task: Task, review) -> None:
        """审查用量入台账（kind=review）；旁路，任何异常吞掉。

        role/agent_name 记为触发审查的执行成员（补审路径的 executor 即该成员）：
        角色表的成员明细才能把审查消耗与执行消耗合并归到同一人。
        """
        try:
            from .usage import get_usage_store
            get_usage_store().record(
                self.project.name, task.id, review.verdict, review.turns,
                review.prompt_tokens, review.completion_tokens,
                review.model, kind="review",
                role=self.team_role, agent_name=self.agent_name,
                cached_tokens=getattr(review, "cached_tokens", 0),
                cache_write_tokens=getattr(review, "cache_write_tokens", 0))
        except Exception:  # noqa: BLE001 — 台账是旁路
            self.log.warning("审查用量记录失败（可忽略）", exc_info=True)

    # ---- 运行台账辅助（V1-R1；全部旁路，异常只告警） ----

    @staticmethod
    def _exit_reason(result: TaskResult) -> str:
        """把结果收敛成稳定的 exit_reason（看板筛选与统计按此聚合）。"""
        if getattr(result, "llm_error", ""):
            return "llm_error"
        if getattr(result, "block_reason", ""):
            return str(result.block_reason)
        outcome = str(getattr(result, "outcome", "") or "")
        verdict = str(getattr(getattr(result, "review", None), "verdict", "") or "")
        if outcome == "done":
            return "completed"
        if outcome == "cancelled":
            return "stopped"
        if outcome == "blocked":
            if "stale_lease" in str(getattr(result, "notes", "") or ""):
                return "stale_lease"
            if verdict == "fail":
                return "review_fail"
            if verdict == "error":
                return "review_error"
            return "blocked"
        if outcome == "open":
            return "reassigned" if getattr(result, "reassigned_to", "") else "wait_retest"
        return outcome or "unknown"

    def _rec(self):
        return getattr(self, "_run_recorder", None)

    # ---- 任务指纹 / 租约（V1-R2）----

    def _task_fingerprint(self, task: Task) -> str:
        return self.claims.fingerprint(
            task, model=getattr(self.llm, "model", ""),
            agent_key=self.team_role or "", runner=self.runner_key())

    def _verify_claim(self, task: Task) -> tuple[bool, str]:
        """提交/落地前二次校验：租约仍属于本次认领且任务指纹未变。

        没有 `claim_id` 表示调用方绕过了调度器认领（测试/库式直调 executor）：
        没有可校验的认领上下文，放行以保持直调路径的兼容性。生产链路
        （`ProjectAgent` 扫描）一定先 acquire 再执行，正常任务不会缺 claim_id。
        """
        if self.claims is None or not getattr(task, "claim_id", ""):
            return True, ""
        try:
            return self.claims.verify(task.id, self._task_fingerprint(task),
                                      getattr(task, "claim_id", ""))
        except Exception as e:  # noqa: BLE001 — 校验失败按失效处理（宁可停）
            return False, f"claim_check_error:{e}"

    def _mark_stale_claim(self, task: Task, result: TaskResult,
                          reason: str) -> tuple[str, object]:
        msg = (f"stale_lease：{reason}（任务内容或占用者已变化），"
               "本次不提交、不合并；worktree 成果保留供人工/重新入队处理")
        self.log.warning("任务 %s 提交前校验失败：%s", task.id, reason)
        result.outcome = "blocked"
        result.block_reason = "stale_lease"
        result.notes = (result.notes + "\n" if result.notes else "") + msg
        append_progress(task.path, f"⛔ {msg}")
        # 保留已有审查结论（若已跑完审查）：调用方会赋给 result.review，
        # 否则本次 blocked 的审查节/run_end verdict 会被 None 覆盖丢失。
        return "blocked", result.review

    def _mark_review_resume(self, task: Task, result: TaskResult) -> None:
        """WIP 提交已落，记录续跑标记（进程被杀后启动恢复可只补审查/合并）。"""
        if self.claims is None:
            return
        try:
            self.claims.mark_resume(
                task.id, "review",
                wip_commit=str(getattr(result, "wip_commit", "") or ""),
                fingerprint=self._task_fingerprint(task))
        except Exception:  # noqa: BLE001 — 续跑标记失败不阻断提交
            self.log.warning("续跑标记写入失败（忽略）", exc_info=True)

    def _clear_resume(self, task: Task) -> None:
        if self.claims is None:
            return
        try:
            self.claims.clear_resume(task.id)
        except Exception:  # noqa: BLE001
            self.log.warning("续跑标记清理失败（忽略）", exc_info=True)

    def _mark_merged(self, task: Task, result: TaskResult) -> None:
        """合并已完成：保留「merged」断点，直到状态回写成功才清除。

        否则「合并后、回写前」崩溃会让任务重跑并可能重复提交。
        """
        if self.claims is None:
            return
        try:
            self.claims.mark_resume(
                task.id, "merged",
                wip_commit=str(getattr(result, "wip_commit", "") or ""),
                fingerprint=self._task_fingerprint(task))
        except Exception:  # noqa: BLE001
            self.log.warning("合并断点写入失败（忽略）", exc_info=True)

    def _rec_event(self, kind: str, **data) -> None:
        rec = self._rec()
        if rec is None:
            return
        try:
            rec.event(kind, **data)
        except Exception:  # noqa: BLE001 — 台账旁路
            self.log.warning("运行台账事件写入失败（可忽略）：%s", kind)

    def _activity_stage(self, *, phase: str, action: str, target: str = "",
                        status: str = "running") -> None:
        act = getattr(self, "_activity_handle", None)
        if act is None:
            return
        try:
            act.stage(phase=phase, action=action, target=target, status=status)
        except Exception:  # noqa: BLE001 — 活动轨迹旁路
            pass

    def _record_commit_artifact(self, task: Task, result: TaskResult,
                                wt_git: Git, base_branch: str) -> None:
        """记录 WIP 提交与本次 diff；diff 计算失败不影响任务。"""
        rec = self._rec()
        if rec is not None:
            try:
                commit = str(getattr(result, "wip_commit", "") or "")
                rec.update_meta(commit=commit)
                rec.event("commit", hash=commit, branch=self._task_branch(task))
                diff = wt_git.run("diff", f"{base_branch}...HEAD") or ""
                if diff.strip():
                    rec.artifact("diff.patch", diff)
            except Exception:  # noqa: BLE001 — 台账旁路
                self.log.warning("提交事件/工件记录失败（可忽略）", exc_info=True)
        # ORC-02：WIP 提交落盘后立即登记候选补丁，供单写协调器核对来源与追溯
        try:
            head_sha = (wt_git.run("rev-parse", "HEAD") or "").strip()
            base_sha = ""
            try:
                base_sha = (self.git.run("rev-parse", base_branch) or "").strip()
            except GitError:
                base_sha = ""
            files_raw = wt_git.run("diff", "--name-only", f"{base_branch}...HEAD") or ""
            files = [ln.strip() for ln in files_raw.splitlines() if ln.strip()]
            from .candidates import register_candidate
            cand = register_candidate(
                Path(self.project.path) / self.project.tasks_dir, task.id,
                branch=self._task_branch(task), base_branch=base_branch,
                base_sha=base_sha, head_sha=head_sha or str(result.wip_commit or ""),
                files=files, role=self.team_role, agent_name=self.agent_name,
                run_id=str(result.run_id or ""),
                parallel_group=str(getattr(task, "_parallel_group", "") or ""),
                source="worktree")
            self._rec_event(
                "candidate_created", candidate_id=cand.get("candidate_id", task.id),
                branch=cand.get("branch", ""), head_sha=(head_sha or "")[:12],
                base_sha=base_sha[:12], file_count=len(files),
                parallel_group=cand.get("parallel_group", ""))
        except Exception:  # noqa: BLE001 — 候选登记旁路不影响合入主链路
            self.log.warning("候选补丁登记失败（忽略）", exc_info=True)

    def _record_gate_artifact(self, kind: str, gate: object) -> None:
        """CI / 质量门结果入台账（ci.json / quality.json + 事件）；旁路。"""
        rec = self._rec()
        if rec is None or gate is None:
            return
        try:
            from .runlog import redact_text
            payload = gate.to_dict()
            if kind == "ci":
                for step in payload.get("steps") or []:
                    step["output"] = redact_text((step.get("output") or "")[-4000:], 4000)
                    step["error"] = redact_text(step.get("error") or "", 1000)
                    step["command"] = redact_text(" ".join(step.get("command") or []), 300)
                artifact, meta_key, event = "ci.json", "ci_verdict", "ci_verdict"
            elif kind == "security":
                for issue in payload.get("issues") or []:
                    issue["message"] = redact_text(issue.get("message") or "", 1000)
                    issue["evidence"] = redact_text(issue.get("evidence") or "", 500)
                artifact, meta_key, event = "security.json", "security_verdict", "security_verdict"
            else:
                for issue in payload.get("issues") or []:
                    issue["message"] = redact_text(issue.get("message") or "", 1000)
                    issue["evidence"] = redact_text(issue.get("evidence") or "", 500)
                artifact, meta_key, event = "quality.json", "quality_verdict", "quality_verdict"
            rec.artifact(artifact, json.dumps(payload, ensure_ascii=False, indent=2))
            rec.update_meta(**{meta_key: payload["verdict"]})
            rec.event(event, verdict=payload["verdict"],
                      summary=redact_text(payload.get("summary") or "", 500))
        except Exception:  # noqa: BLE001 — 台账旁路
            self.log.warning("%s 工件记录失败（可忽略）", kind, exc_info=True)

    def _record_ci_artifact(self, ci: object) -> None:
        self._record_gate_artifact("ci", ci)

    def _record_quality_artifact(self, quality: object) -> None:
        self._record_gate_artifact("quality", quality)

    def _record_security_artifact(self, security: object) -> None:
        self._record_gate_artifact("security", security)

    @staticmethod
    def _review_dispute_section(disputes: list[dict]) -> str:
        lines = ["### Executor Review Disputes", ""]
        for idx, d in enumerate(disputes, start=1):
            lines.append(f"#### Dispute {idx} (issue_id: {d.get('issue_id') or '-'})")
            lines.append(f"- Reason: {str(d.get('reason') or '')[:1000]}")
            if d.get("evidence"):
                lines.append(f"- Evidence: {str(d.get('evidence') or '')[:2000]}")
            if d.get("test_command"):
                lines.append("- Counter-evidence command: `"
                             + " ".join(str(x) for x in d["test_command"])
                             + "`")
            lines.append("")
        return "\n".join(lines)

    def _record_review_artifact(self, review: object,
                                disputes: list[dict] | None = None) -> None:
        rec = self._rec()
        if rec is None or review is None:
            return
        try:
            issues = [
                {"file": i.file, "line": i.line, "severity": i.severity,
                 "message": i.message, "pre_existing": getattr(i, "pre_existing", False),
                 "verified": getattr(i, "verified", True),
                 "verification": getattr(i, "verification", ""),
                 "issue_id": getattr(i, "issue_id", ""),
                 "fingerprint": getattr(i, "fingerprint", "") or (
                     f"{i.file}|{int(i.line or 0)}|{i.severity}"),
                 "criterion": getattr(i, "criterion", ""),
                 "evidence": getattr(i, "evidence", ""),
                 "repro_command": list(getattr(i, "repro_command", []) or []),
                 "repro_verified": getattr(i, "repro_verified", None),
                 "repro_detail": getattr(i, "repro_detail", ""),
                 "rebuttal": getattr(i, "rebuttal", ""),
                 "disposition": getattr(i, "disposition", ""),
                 "disposition_reason": getattr(i, "disposition_reason", ""),
                 "disposition_actor": getattr(i, "disposition_actor", ""),
                 "disposition_at": getattr(i, "disposition_at", "")}
                for i in getattr(review, "issues", []) or []
            ]
            payload = {
                "verdict": getattr(review, "verdict", ""),
                "source": getattr(review, "source", "review"),
                "summary": getattr(review, "summary", ""),
                "model": getattr(review, "model", ""),
                "turns": getattr(review, "turns", 0),
                "prompt_tokens": getattr(review, "prompt_tokens", 0),
                "completion_tokens": getattr(review, "completion_tokens", 0),
                "error": getattr(review, "error", ""),
                "issues": issues,
                "issues_raw": getattr(review, "issues_raw", ""),
                "overrode_prior": bool(getattr(review, "overrode_prior", False)),
                "evidence_downgraded": int(getattr(review, "evidence_downgraded", 0)),
                "disputes": list(disputes or []),
            }
            rec.artifact("review.json", json.dumps(payload, ensure_ascii=False, indent=2))
            rec.update_meta(review_verdict=payload["verdict"])
            rec.event("review_verdict", verdict=payload["verdict"],
                      summary=payload["summary"], model=payload["model"],
                      issues=len(issues))
        except Exception:  # noqa: BLE001 — 台账旁路
            self.log.warning("审查工件记录失败（可忽略）", exc_info=True)

    def _record_merge_event(self, merged: bool, review: object = None) -> None:
        if not merged:
            return
        self._rec_event("merge", mode=("commit_and_merge" if self.commit_and_merge
                                       else "stage_land"),
                        review_verdict=getattr(review, "verdict", ""))

    def _workspace_diff(
            self, exclude: dict[str, list[str]] | list[str] | None = None) -> str:
        """主工作区 + 嵌套 Git 仓库的合并 diff/状态（工作区模式审查与台账用）。

        父仓库的 `git diff` 只显示 gitlink 指针，不包含子仓库文件改动；
        这里把每个嵌套仓库的 `status --short`、未跟踪新文件内容预览与
        `git diff HEAD`（含已暂存改动）一并拼上，供审查 Agent / AI 生成提交
        说明看到真实改动。子仓库已单独提交、父仓库指针待更新时，再补一段
        子仓库提交摘要（提交标题 + numstat），避免只看到两行 Subproject commit。
        未跟踪文件 `git diff` 不可见，附带内容预览（限量截断防大目录撑爆上下文）。
        异常一律降级为空片段，不影响主流程。

        exclude：可选，按仓库分组的「不纳入本次改动」路径（与 manual_commit 的
        exclude 同格式）。传入时过滤 status/diff/未跟踪预览，供「AI 生成提交说明」
        跳过人工把关页已排除的文件；审查/台账不传该参数，行为保持不变。
        """
        excludes = self._normalize_excludes(exclude)
        parts: list[str] = []
        if self.is_git_repo:
            try:
                parent_excludes = excludes.get("", set())
                if parent_excludes:
                    parent = self._diff_excluding(self.git, parent_excludes)
                else:
                    parent = self.git.run("diff", "HEAD") or ""
                # 未跟踪预览放在 diff 之前：分段解析（提交说明生成）时它属于
                # 本仓库的前导信息，不会粘在最后一个文件 diff 的尾部被截断。
                untracked = self._untracked_preview(exclude=parent_excludes)
                block = (untracked + "\n" if untracked.strip() else "") + parent
                if block.strip():
                    parts.append(block)
            except GitError:
                pass
        for rel in self.gitlinks:
            repo = Path(self.project.path) / rel
            if not (repo / ".git").exists():
                continue
            try:
                repo_git = Git(repo)
                repo_key = str(rel or "").strip().replace("\\", "/").strip("/")
                repo_excludes = excludes.get(repo_key, set())
                if repo_excludes:
                    status = self._status_excluding(repo_git, repo_excludes)
                    diff = self._diff_excluding(repo_git, repo_excludes)
                else:
                    status = repo_git.run("status", "--short") or ""
                    try:
                        # 含已暂存改动：人工/工具执行过 git add 后 git diff 为空，
                        # 只读普通 diff 会漏掉整个仓库的改动内容
                        diff = repo_git.run("diff", "HEAD") or ""
                    except GitError:
                        # 空仓库（尚无 HEAD）：退回已暂存 + 未暂存两段
                        try:
                            staged = repo_git.run("diff", "--cached") or ""
                        except GitError:
                            staged = ""
                        try:
                            unstaged = repo_git.run("diff") or ""
                        except GitError:
                            unstaged = ""
                        diff = (staged + "\n" + unstaged).strip()
                # 父仓库的 gitlink 指针项被排除时，不再描述该子仓库的已提交摘要
                pointer = ("" if repo_key in excludes.get("", set())
                           else self._gitlink_commit_summary(rel))
                untracked = self._untracked_preview(
                    repo, max_files=30, max_chars_per_file=1200,
                    exclude=repo_excludes)
                if status.strip() or diff.strip() or pointer.strip() or untracked.strip():
                    parts.append(
                        f"### nested repo: {rel}\n"
                        + (status.strip() + "\n" if status.strip() else "")
                        + pointer
                        + (untracked + "\n" if untracked.strip() else "")
                        + diff)
            except GitError as e:
                parts.append(f"### nested repo: {rel}\n(failed to read changes: {e})")
        return "\n\n".join(p for p in parts if p.strip())

    @staticmethod
    def _normalize_excludes(exclude: object) -> dict[str, set[str]]:
        """把 exclude 归一化为 {仓库: {相对路径}}；列表=仅主仓库，空值忽略。"""
        if not exclude:
            return {}
        if isinstance(exclude, (list, tuple, set)):
            raw: dict[str, object] = {"": list(exclude)}
        elif isinstance(exclude, dict):
            raw = dict(exclude)
        else:
            return {}
        out: dict[str, set[str]] = {}
        for key, vals in raw.items():
            repo = str(key or "").strip().replace("\\", "/").strip("/")
            if not isinstance(vals, (list, tuple, set)):
                continue
            items = {str(v).strip().strip('"') for v in vals if str(v).strip()}
            if items:
                out[repo] = items
        return out

    @staticmethod
    def _exclude_pathspec(excludes: set[str]) -> list[str]:
        """把排除路径转成 git pathspec（重命名条目两端都排除）。"""
        paths: list[str] = []
        for raw in excludes:
            parts = raw.split(" -> ") if " -> " in raw else [raw]
            for p in parts:
                p = p.strip().strip('"').replace("\\", "/").strip("/")
                if p:
                    paths.append(f":(exclude){p}")
        return paths

    @classmethod
    def _diff_excluding(cls, git: Git, excludes: set[str]) -> str:
        """按排除路径取 diff HEAD；空仓库回退到已暂存 + 未暂存。"""
        pathspec = cls._exclude_pathspec(excludes)
        try:
            return git.run("diff", "HEAD", "--", ".", *pathspec) or ""
        except GitError:
            try:
                staged = git.run("diff", "--cached", "--", ".", *pathspec) or ""
            except GitError:
                staged = ""
            try:
                unstaged = git.run("diff", "--", ".", *pathspec) or ""
            except GitError:
                unstaged = ""
            return (staged + "\n" + unstaged).strip()

    @staticmethod
    def _status_excluding(git: Git, excludes: set[str]) -> str:
        """status --short 的过滤版：去掉命中排除路径的条目（含目录前缀匹配）。"""
        try:
            entries = git.status_entries()
        except GitError:
            return ""
        lines = [f"{e['xy']} {e['display']}" for e in entries
                 if not Git.is_path_excluded(e["paths"], excludes)]
        return "\n".join(lines)

    def _gitlink_commit_summary(self, rel: str) -> str:
        """子仓库已单独提交、父仓库指针待更新时的改动摘要。

        人工把关页会把子仓库指针当一条待提交改动，但父仓库 `git diff HEAD`
        只显示两行 Subproject commit，看不到子仓库真实内容。这里按父仓库
        记录的旧指针..子仓库 HEAD 列出提交标题与逐文件增删行数（限量）。
        """
        try:
            line = self.git.run("ls-tree", "HEAD", "--", rel)
        except GitError:
            return ""
        fields = line.split()
        if len(fields) < 3 or fields[1] != "commit":
            return ""
        old = fields[2]
        child = Git(Path(self.project.path) / rel)
        try:
            head = (child.run("rev-parse", "--verify", "HEAD") or "").strip()
        except GitError:
            return ""
        if not head or head == old:
            return ""
        old7, head7 = old[:7], head[:7]
        header = (f"# nested repo committed (child repo committed; parent pointer pending update): "
                  f"{old7} -> {head7}")
        try:
            logs = child.run("log", "--oneline", "--no-decorate",
                             "--max-count=20", f"{old}..{head}") or ""
            numstat = child.run("diff", "--numstat", f"{old}..{head}") or ""
        except GitError:
            return header + "\n(old pointer not found in child repo; cannot expand commit details)\n"
        rows = [ln for ln in numstat.splitlines() if ln.strip()]
        if len(rows) > 80:
            rows = rows[:80] + [f"... ({len(rows) - 80} more changed files omitted)"]
        body = "\n".join(x for x in (logs.strip(), "\n".join(rows)) if x.strip())
        return header + "\n" + body + "\n"

    def _untracked_preview(self, repo: Path | None = None, max_files: int = 50,
                           max_chars_per_file: int = 2000,
                           exclude: set[str] | None = None) -> str:
        """未跟踪文件的路径 + 内容预览（git diff HEAD 看不到新文件）。

        repo 缺省为主项目；嵌套仓库传子仓库根目录，一并覆盖子仓库新增文件
        （git status 对未跟踪目录只报目录名，不给文件内容）。
        exclude：可选排除路径（相对该仓库根），命中前缀/文件名的条目直接跳过。
        只取文本文件前 N 字符；二进制/超大文件只列路径。限量防误入的
        node_modules 等大目录撑爆上下文。内容行统一缩进两格，保证按
        `diff --git` / `### nested repo:` 分段解析时不会误判结构。
        """
        root = Path(repo) if repo is not None else Path(self.project.path)
        try:
            out = Git(root).run("ls-files", "--others", "--exclude-standard")
        except GitError:
            return ""
        candidates = [p for p in out.splitlines() if p.strip()]
        if exclude:
            candidates = [p for p in candidates
                          if not Git.is_path_excluded([p], exclude)]
        paths = candidates[:max_files]
        if not paths:
            return ""
        more = f"\n... (more than {max_files} untracked files, truncated)" if len(paths) >= max_files else ""
        blocks: list[str] = []
        for rel in paths:
            path = root / rel
            try:
                if not path.is_file():
                    continue
                if path.stat().st_size > 200_000:
                    blocks.append(f"?? {rel} (large file, content not read)")
                    continue
                head = path.read_text(encoding="utf-8", errors="replace")[:max_chars_per_file]
                indented = "\n".join("  " + ln for ln in head.splitlines())
                blocks.append(f"?? {rel}\n{indented}")
            except OSError:
                continue
        return "\n".join(blocks) + more

    def _note_nested_repo_commit(self, task: Task) -> None:
        """工作区模式任务完成后提醒：嵌套仓库改动需在各自仓库内提交。"""
        if not self.gitlinks:
            return
        append_progress(
            task.path,
            "📦 嵌套 Git 仓库改动已保留在主工作区（"
            + "、".join(self.gitlinks)
            + "）；Orcsy 不自动提交子仓库，请在对应目录内分别 git add/commit")

    def _record_workspace_diff(self) -> None:
        """工作区模式（未开启 worktree/提交合并）的改动证据：父仓库 + 嵌套仓库 diff。

        该模式没有 WIP 提交与 merge，改动直接落在主工作区等待人工把关；
        run 仍然要留下 diff，否则「回放」只剩事件没有内容。
        """
        rec = self._rec()
        if rec is None or not self.is_git_repo:
            return
        try:
            diff = self._workspace_diff()
            if diff.strip():
                rec.artifact("diff.patch", diff)
            rec.event("merge", mode="workspace")
        except Exception:  # noqa: BLE001 — 台账旁路
            self.log.warning("工作区 diff 记录失败（可忽略）", exc_info=True)

    def _assess_merge_risk(self, result: TaskResult, branch: str, wt_path: Path):
        """计算任务分支相对基准的 diff、文件与增删行数，返回风险评估。"""
        from .risk import assess_risk
        base = self._base_branch()
        diff = self._review_diff(task=None, wt_path=wt_path,
                                 base_branch=base, work_branch=branch)
        files_raw = self.git.run("diff", "--name-only", f"{base}...{branch}")
        files = [line.strip() for line in files_raw.splitlines() if line.strip()]
        numstat = self.git.run("diff", "--numstat", f"{base}...{branch}")
        additions = deletions = 0
        for line in numstat.splitlines():
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            try:
                additions += int(parts[0])
                deletions += int(parts[1])
            except ValueError:
                continue  # 二进制文件用 "-"，不计行数
        branch_sha = self.git.rev_parse(result.wip_commit or branch)
        return assess_risk(
            files=files, diff=diff, branch_sha=branch_sha,
            additions=additions, deletions=deletions,
            extra_high_risk_paths=(
                self.risk_approval_cfg.extra_high_risk_paths
                if self.risk_approval_cfg else None))

    def _record_risk_artifact(self, assessment, approval: dict | None = None) -> None:
        rec = self._rec()
        if rec is None:
            return
        try:
            from .runlog import redact_text
            payload = assessment.as_dict()
            if approval is not None:
                payload["approval"] = approval
            rec.artifact("risk.json", redact_text(
                json.dumps(payload, ensure_ascii=False, indent=2), 1_500_000))
            rec.update_meta(risk_level=assessment.level)
        except Exception:  # noqa: BLE001 — 台账旁路
            self.log.warning("风险审批工件记录失败（可忽略）", exc_info=True)

    def _approve_risk_merge(self, task: Task, result: TaskResult,
                            branch: str, wt_path: Path) -> bool:
        """合入前风险审批：高风险（或配置为 single 的等级）等待看板人工决定。"""
        cfg = self.risk_approval_cfg
        if cfg is None or not cfg.enabled:
            return True
        from .risk import failed_assessment
        from .risk_approval import get_manager

        try:
            assessment = self._assess_merge_risk(result, branch, wt_path)
        except (GitError, OSError) as exc:
            assessment = failed_assessment(str(exc))
        result.risk = assessment
        policy = (cfg.policy or {}).get(assessment.level, "off")
        self._rec_event("risk_assess", level=assessment.level, policy=policy,
                        files=len(assessment.files),
                        additions=assessment.additions,
                        deletions=assessment.deletions,
                        digest=assessment.digest[:16],
                        reasons=assessment.reasons[:8])
        if policy == "quorum":
            return self._approve_risk_quorum(task, result, assessment, branch,
                                             wt_path)
        if policy != "single":
            self._record_risk_artifact(assessment)
            return True

        append_progress(
            task.path,
            f"⏸ 风险审批：{assessment.level}（{len(assessment.files)} 个文件，"
            f"+{assessment.additions}/-{assessment.deletions}）；等待看板批准")
        self._activity_stage(phase="approval", action="wait_approval",
                             target=f"风险审批（{assessment.level}）",
                             status="waiting_approval")
        self._record_risk_artifact(assessment)
        self._rec_event("risk_approval_request", level=assessment.level,
                        digest=assessment.digest[:16],
                        files=len(assessment.files),
                        timeout_minutes=int(cfg.timeout_minutes))
        outcome = get_manager().request(
            project=self.project.name, task_id=task.id, title=task.title,
            risk_level=assessment.level, reasons=assessment.reasons,
            files=assessment.files, additions=assessment.additions,
            deletions=assessment.deletions, branch=branch,
            commit=result.wip_commit or branch, digest=assessment.digest,
            timeout_seconds=max(60, int(cfg.timeout_minutes) * 60),
            requested_by=f"agent:{self.team_role or self.agent_name or 'agent'}",
            stop_event=get_task_controls().event(self.project.name, task.id))
        if outcome.cancelled:
            raise TaskStopped("任务已停止，风险审批取消")
        req = outcome.request
        decided_at = (time.strftime("%Y-%m-%d %H:%M:%S",
                                    time.localtime(req.decided_at))
                      if req.decided_at else "")
        result.merge_approval = {
            "request_id": req.id,
            "decision": req.status,
            "level": assessment.level,
            "commit": result.wip_commit or branch,
            "digest": req.digest,
            "by": req.decided_by,
            "comment": req.comment,
            "at": decided_at,
        }
        from .runlog import redact_text
        reasons_text = "；".join(assessment.reasons[:5])
        if outcome.timed_out:
            result.block_reason = "risk_approval_timeout"
            result.notes = (result.notes + chr(10) if result.notes else "") + (
                f"风险审批超时（{cfg.timeout_minutes} 分钟未响应）："
                f"{assessment.level}；原因：{reasons_text}")
            self._rec_event("risk_approval_decision", verdict="timeout",
                            level=assessment.level, digest=req.digest[:16])
            append_progress(task.path, "⛔ 风险审批超时，合入已阻断")
            self._record_risk_artifact(assessment, result.merge_approval)
            return False
        if not outcome.approved:
            result.block_reason = "risk_approval_rejected"
            comment = redact_text(req.comment, 500)
            extra = f"；审批意见：{comment}" if comment else ""
            result.notes = (result.notes + chr(10) if result.notes else "") + (
                f"风险审批被拒绝：{assessment.level}；原因：{reasons_text}{extra}")
            self._rec_event("risk_approval_decision", verdict="rejected",
                            level=assessment.level, digest=req.digest[:16],
                            by=req.decided_by)
            append_progress(task.path, f"⛔ 风险审批被拒绝（{req.decided_by or '看板'}）")
            self._record_risk_artifact(assessment, result.merge_approval)
            return False

        # 批准后再次核对内容：审批期间 worktree/branch 被改动则作废，需重新审批
        try:
            current = self._assess_merge_risk(result, branch, wt_path)
        except (GitError, OSError) as exc:
            current = failed_assessment(str(exc))
        if current.digest != assessment.digest:
            result.merge_approval["decision"] = "stale"
            result.block_reason = "risk_approval_stale"
            result.notes = (result.notes + chr(10) if result.notes else "") + (
                "审批后任务内容发生变化（digest 不一致），本次批准已作废，需重新审批")
            self._rec_event("risk_approval_decision", verdict="stale",
                            level=assessment.level, digest=req.digest[:16])
            try:
                from .audit import record as audit_record
                audit_record(
                    "risk_approval.stale", actor=req.decided_by or "system",
                    target=f"{self.project.name}/{task.id}", result="stale",
                    detail={"risk_level": assessment.level,
                            "approved_digest": assessment.digest,
                            "current_digest": current.digest})
            except Exception:  # noqa: BLE001 — 审计旁路
                pass
            append_progress(task.path, "⛔ 审批后内容变化，批准作废并阻断合入")
            self._record_risk_artifact(current, result.merge_approval)
            return False
        self._rec_event("risk_approval_decision", verdict="approved",
                        level=assessment.level, digest=req.digest[:16],
                        by=req.decided_by)
        append_progress(task.path,
                        f"✅ 风险审批通过（{req.decided_by or '看板'}），开始合入")
        self._record_risk_artifact(assessment, result.merge_approval)
        return True

    def _approve_risk_quorum(self, task: Task, result: TaskResult,
                             assessment, branch: str, wt_path: Path) -> bool:
        """Phase 2：外部 Provider 的 N 人会签（按 email 白名单计数）。"""
        cfg = self.risk_approval_cfg
        level = assessment.level
        provider_name = str(cfg.provider or "")
        provider_cfg = self.approval_providers.get(provider_name)
        required = int((cfg.quorum or {}).get(level, 0))
        allowed = list((cfg.allowed_approvers or {}).get(level, []))
        if provider_cfg is None or required < 2 or not allowed:
            msg = (f"风险审批配置不完整：provider={provider_name or '空'}，"
                   f"quorum={required}，白名单={len(allowed)} 人")
            result.block_reason = "risk_approval_provider_error"
            result.notes = (result.notes + chr(10) if result.notes else "") + msg
            self._rec_event("risk_approval_decision", verdict="config_error",
                            level=level)
            append_progress(task.path, f"⛔ {msg}")
            return False

        append_progress(
            task.path,
            f"⏸ 风险会签：{level}，{required} 人（{provider_name}）；"
            f"等待 {len(allowed)} 个白名单 email 审批")
        self._record_risk_artifact(assessment)
        self._rec_event("risk_approval_request", level=level,
                        provider=provider_name, required=required,
                        digest=assessment.digest[:16])
        from .quorum_approval import get_manager
        manager = get_manager(self.risk_approval_state_dir)
        outcome = manager.request(
            project=self.project.name, task_id=task.id, title=task.title,
            risk_level=level, reasons=assessment.reasons,
            files=assessment.files, additions=assessment.additions,
            deletions=assessment.deletions, branch=branch,
            commit=result.wip_commit or branch, digest=assessment.digest,
            provider_name=provider_name, provider_cfg=provider_cfg,
            approver_map=self.approvers, allowed_approvers=allowed,
            required=required,
            requested_by=f"agent:{self.team_role or self.agent_name or 'agent'}",
            timeout_seconds=max(60, int(cfg.timeout_minutes) * 60),
            poll_interval_seconds=max(5, int(cfg.poll_interval_seconds)),
            callback_url=cfg.callback_url,
            stop_event=get_task_controls().event(self.project.name, task.id))
        if outcome.cancelled:
            raise TaskStopped("任务已停止，风险审批取消")

        req = outcome.request
        decided_at = time.strftime("%Y-%m-%d %H:%M:%S")
        result.merge_approval = {
            "request_id": req.id,
            "decision": req.status,
            "level": level,
            "commit": result.wip_commit or branch,
            "digest": req.digest,
            "by": ", ".join(sorted(req.approvers.keys())),
            "comment": req.comment,
            "at": decided_at,
            "provider": provider_name,
            "required": required,
        }
        from .risk import failed_assessment
        from .runlog import redact_text
        if outcome.approved:
            try:
                current = self._assess_merge_risk(result, branch, wt_path)
            except (GitError, OSError) as exc:
                current = failed_assessment(str(exc))
            if current.digest != assessment.digest:
                result.merge_approval["decision"] = "stale"
                result.block_reason = "risk_approval_stale"
                result.notes = (result.notes + chr(10) if result.notes else "") + (
                    "会签通过后任务内容发生变化（digest 不一致），本次批准已作废")
                self._rec_event("risk_approval_decision", verdict="stale",
                                level=level, digest=req.digest[:16])
                append_progress(task.path, "⛔ 会签后内容变化，批准作废并阻断合入")
                self._record_risk_artifact(current, result.merge_approval)
                return False
            self._rec_event("risk_approval_decision", verdict="approved",
                            level=level, digest=req.digest[:16],
                            by=result.merge_approval["by"])
            append_progress(
                task.path,
                f"✅ 风险会签通过（{req.approved_count}/{required}，"
                f"{result.merge_approval['by'] or provider_name}），开始合入")
            self._record_risk_artifact(assessment, result.merge_approval)
            return True

        mapping = {
            "timeout": "risk_approval_timeout",
            "rejected": "risk_approval_rejected",
            "expired": "risk_approval_timeout",
            "provider_error": "risk_approval_provider_error",
        }
        result.block_reason = mapping.get(req.status, "risk_approval_invalid")
        comment = redact_text(req.comment, 500)
        detail = f"；审批意见：{comment}" if comment else ""
        result.notes = (result.notes + chr(10) if result.notes else "") + (
            f"风险会签未通过（{req.status}）：{level}；"
            f"{req.approved_count}/{required} 人批准{detail}")
        self._rec_event("risk_approval_decision", verdict=req.status,
                        level=level, digest=req.digest[:16],
                        by=result.merge_approval["by"])
        append_progress(
            task.path,
            f"⛔ 风险会签未通过（{req.status}，"
            f"{req.approved_count}/{required}），合入已阻断")
        self._record_risk_artifact(assessment, result.merge_approval)
        return False

    def _merge_with_premerge(self, task: Task, result: TaskResult, branch: str,
                             wt_path: Path) -> bool | None:
        """None 表示重测/风险审批门禁受阻；False 才表示需要冲突自愈的合并失败。

        ORC-02：所有共享分支写入都经单写协调器串行化，并在合入前核对候选
        来源（候选任务/分支/HEAD）与记录合并决策。
        """
        if not self._approve_risk_merge(task, result, branch, wt_path):
            return None

        def _apply() -> bool | None:
            return self._merge_candidate_locked(task, result, branch, wt_path)

        self._activity_stage(phase="merging", action="merge_code",
                             target=f"合入 {branch}")
        coordinator = getattr(self, "merge_coordinator", None)
        if coordinator is not None:
            target_branch = self._base_branch()
            return coordinator.execute(
                task, result, branch,
                target_branch=target_branch,
                apply_fn=_apply,
                role=self.team_role,
                agent_name=self.agent_name,
                event_sink=self._rec_event,
            )
        lock = self.merge_lock or contextlib.nullcontext()
        with lock:
            return _apply()

    def _merge_candidate_locked(self, task: Task, result: TaskResult,
                                branch: str, wt_path: Path) -> bool | None:
        """真正的候选合入体；调用方必须已持有单写合并锁。"""
        if self.project.premerge_test_enabled:
            from .premerge import PremergeConflict, PremergeError, verify_candidate
            try:
                if not self.worktree_isolation:
                    raise PremergeError("合入前重测要求独立任务 worktree")
                main_branch = self.project.allowed_branch or self.git.current_branch()
                if self.git.current_branch() != main_branch:
                    raise PremergeError("主工作区不在项目允许的主分支")
                stage_mode = not self.commit_and_merge
                base_branch = self._stage_branch() if stage_mode else main_branch
                approval = self._make_approval_gate(task)
                if approval is not None:
                    denied = approval("run_command", {
                        "command": self.project.premerge_test_command or [],
                        "timeout_seconds": 600,
                    })
                    if denied:
                        raise PremergeError(denied)
                main_sha, output = verify_candidate(
                    self.git, base_branch, result.wip_commit or branch,
                    self.project.premerge_test_command or [], self.allowed_commands,
                    stop_event=get_task_controls().event(self.project.name, task.id),
                    extra_env=self.extra_env, allow_stage_workspace=stage_mode,
                )
                from .runlog import redact_text
                self._rec_event("premerge_test", verdict="pass", base=main_sha,
                                command=redact_text(" ".join(self.project.premerge_test_command or []), 300),
                                output=redact_text(output, 4000))
                if self.git.rev_parse(base_branch) != main_sha:
                    raise PremergeError("合并前候选基线变化，拒绝使用过期测试结果")
                if stage_mode:
                    from .premerge import stage_matches_main_workspace
                    if not stage_matches_main_workspace(self.git, main_branch, base_branch):
                        raise PremergeError("合并前主工作区与 stage 不再一致，拒绝落地")
                elif self.git.is_dirty() or self.git.current_branch() != main_branch:
                    raise PremergeError("合并前主工作区发生变化，拒绝使用过期测试结果")
                ok, reason = self._verify_claim(task)
                if not ok:
                    raise PremergeError(f"重测后任务租约失效，拒绝合入：{reason}")
            except PremergeConflict as exc:
                from .runlog import redact_text
                result.notes = (result.notes + "\n" if result.notes else "") + redact_text(str(exc), 2000)
                self._rec_event("premerge_test", verdict="conflict", summary=redact_text(str(exc), 2000))
                return False
            except (PremergeError, GitError) as exc:
                from .runlog import redact_text
                result.block_reason = "premerge_test_failed"
                result.notes = (result.notes + "\n" if result.notes else "") + redact_text(str(exc), 2000)
                self._rec_event("premerge_test", verdict="fail", summary=redact_text(str(exc), 2000))
                return None
        if result.block_reason == "premerge_test_failed":
            result.block_reason = ""
        if self.commit_and_merge:
            return self._merge_and_push(task, result, branch, wt_path=wt_path)
        return self._merge_to_stage_and_land_main(task, result, branch, wt_path=wt_path)

    def _complete_with_review(self, task: Task, response: AgentResponse,
                              result: TaskResult) -> tuple[str, object]:
        """git 项目 action=completed 的完整路径：WIP 提交 → 审查门 → 安全合入/落地。

        返回 (outcome, ReviewResult)。合并前审查开启时：
        - pass → 若 commit_and_merge=True 则合并并提交推送；若 commit_and_merge=False
          （项目小组沙盒默认）则合入内部 stage 并仅增量落地主分支工作区，不自动 commit/push；
        - fail/error → 不合并、不清 worktree（成果留分支供返工/人工），outcome
          由 agent 层按 review_round 分派返工或受阻，此处一律 blocked；
        - skipped（未启用）→ 直接安全合入/落地。
        """
        wt_path = self._task_worktree(task)
        wt_git = Git(wt_path)
        branch = self._task_branch(task)
        base_branch = self._base_branch()
        message = response.commit_message or f"fix: {task.title}"

        def _finish_merge() -> bool | None:
            return self._merge_with_premerge(task, result, branch, wt_path)

        # 提交前二次校验（V1-R2）：任务内容被改 / 租约易主 / TTL 过期 → 不提交
        ok, reason = self._verify_claim(task)
        if not ok:
            return self._mark_stale_claim(task, result, reason)

        # 第一步提交（提交仅落在该任务的沙盒 worktree 分支内，绝不触碰主分支历史）
        self._activity_stage(phase="merging", action="commit_git",
                             target=str(message or "")[:100])
        committed = wt_git.commit(message, author=self.git_author)
        if not committed:
            # 无新增改动：可能是审查服务故障后的恢复性重跑——成果早已提交在
            # 沙盒分支上，只差审查/合并收尾。此时直接补走审查门，而不是误判
            # blocked 打断（审查 verdict=error 分支本身不清 worktree，WIP 提交
            # 都还在）。分支上没有领先提交的「真无改动」才按旧行为 blocked。
            is_rework = bool(task and (task.review_round > 0 or task.review_pending
                                       or getattr(task, "resume_run", False)))
            if is_rework and wt_git.branch_exists(base_branch):
                ahead = wt_git.run("rev-list", "--count", f"{base_branch}..HEAD")
                try:
                    ahead_n = int((ahead or "0").strip() or "0")
                except ValueError:
                    ahead_n = 0
                if ahead_n > 0:
                    self.log.info(
                        "任务 %s 为返工/补审恢复重跑（无新改动，但分支领先基线 %d 个提交），"
                        "直接进入审查门补审", task.id, ahead_n)
                    result.wip_commit = wt_git.run("rev-parse", "--short", "HEAD")
                    self._record_commit_artifact(task, result, wt_git, base_branch)
                    self._mark_review_resume(task, result)
                    return self._run_review_gate(task, result, branch, wt_path,
                                                 base_branch, _finish_merge)
            if self.team_role in READONLY_VERIFY_ROLES:
                # 只读验证角色（QA/ui_critic/security）当轮验证通过无需改动文件时，
                # 不应误判 blocked
                return "done", self._skipped_review("QA 联调验证通过，无代码或脚本文件改动")
            # 非只读角色也可能执行只读/验证型任务（冒烟、巡检、外部命令核对）：
            # Agent 明确报告 completed 且 files_changed 为空时，按只读任务直接完成。
            # 若它声明了改动文件、worktree 却没有任何改动，仍判 blocked——这是
            # 自相矛盾的假完成信号，应交给人工确认。
            claimed_changes = [str(p).strip() for p in (response.files_changed or [])
                               if str(p).strip()]
            if claimed_changes:
                self.log.warning(
                    "模型报告 completed 并声明改动 %s，但 worktree 无实际改动（任务 %s）",
                    claimed_changes, task.id)
                result.notes = (result.notes + "\n" if result.notes else "") + \
                    "注意：Agent 声明了文件改动但 worktree 无实际改动，任务按 blocked 处理"
                self._cleanup_worktree_changes(wt_path)
                return "blocked", None
            self.log.info("模型报告 completed 且无文件改动，按只读/验证任务直接完成（任务 %s）",
                          task.id)
            result.notes = (result.notes + "\n" if result.notes else "") + \
                "注意：Agent 报告完成但未产生文件改动，按只读/验证任务直接完成"
            self._cleanup_worktree_changes(wt_path)
            return "done", self._skipped_review(
                "Agent 报告完成且无文件改动，按只读/验证任务直接完成")
        result.wip_commit = wt_git.run("rev-parse", "--short", "HEAD")
        self._record_commit_artifact(task, result, wt_git, base_branch)
        self._mark_review_resume(task, result)

        return self._run_review_gate(task, result, branch, wt_path,
                                     base_branch, _finish_merge)

    def _run_review_gate(self, task: Task, result: TaskResult, branch: str,
                         wt_path: Path, base_branch: str, _finish_merge) -> tuple[str, object]:
        """审查门统一执行体：CI → 质量门 → 跳过判断 → 补审 → 合入/blocked。"""
        wt_git = Git(wt_path)
        ci_review = self._run_ci_gate(task, wt_path, wt_git, result)
        if ci_review is not None:
            result.review = ci_review
            return "blocked", ci_review
        quality_review = self._run_quality_gate(task, wt_path, wt_git, result, base_branch)
        if quality_review is not None:
            result.review = quality_review
            return "blocked", quality_review
        security_review = self._run_security_audit(
            task, wt_path, wt_git, result, base_branch)
        if security_review is not None:
            result.review = security_review
            return "blocked", security_review
        active, skip_reason = self._review_active()
        if not active:
            self.log.info("审查门跳过（%s），安全合入", skip_reason)
            merged = _finish_merge()
            self._rec_event("review_verdict", verdict="skipped", summary=skip_reason)
            if merged is None:
                return "blocked", self._skipped_review(skip_reason)
            self._record_merge_event(merged)
            if merged:
                self._mark_merged(task, result)
            review = self._skipped_review(skip_reason)
            return ("done" if merged else "blocked"), review

        append_progress(task.path, "🔍 独立审查开始（合并前）")
        self._activity_stage(phase="reviewing", action="review_code",
                             target=f"第 {int(getattr(task, 'review_round', 0) or 0) + 1} 轮独立审查")
        self._rec_event("review_start", model=getattr(self.review_llm, "model", ""),
                        round=getattr(task, "review_round", 0))
        from .task_model import remove_task_section, set_task_file_review_pending
        disputes = list(getattr(result, "review_disputes", []) or [])
        if disputes:
            from .task_model import upsert_task_section
            upsert_task_section(task.path, "## 审查申诉",
                                self._review_dispute_section(disputes))
            self._rec_event(
                "review_dispute", count=len(disputes),
                issue_ids=[str(d.get("issue_id") or "")[:40] for d in disputes])
        else:
            remove_task_section(task.path, "## 审查申诉")
        set_task_file_review_pending(task.path, True)
        review = self._run_review(task, task.path, wt_path=wt_path,
                                  base_branch=base_branch, work_branch=branch,
                                  ci_summary=self._gate_summary_text(result, "ci"),
                                  quality_summary=self._gate_summary_text(result, "quality"),
                                  security_summary=self._gate_summary_text(result, "security"),
                                  disputes=disputes)
        result.review = review
        set_task_file_review_pending(task.path, False)
        self._record_review_usage(task, review)
        self._record_review_artifact(review, disputes=disputes)
        if getattr(review, "evidence_downgraded", 0):
            self._rec_event("review_evidence_downgraded",
                            count=int(review.evidence_downgraded))
        if getattr(review, "overrode_prior", False):
            self._rec_event("review_override", verdict=review.verdict,
                            summary=getattr(review, "summary", "")[:300])
        # 审查结论已出：申诉/人工裁决节已完成使命，避免下一轮残留
        if getattr(review, "verdict", "") in ("pass", "fail"):
            remove_task_section(task.path, "## 审查申诉")
            remove_task_section(task.path, "## 人工审查裁决")

        if review.verdict == "pass":
            merged = _finish_merge()
            if merged is None:
                return "blocked", review
            self._record_merge_event(merged, review)
            if merged:
                self._mark_merged(task, result)
                self._merge_heal.pop(task.id, None)
                return "done", review
            # 冲突自愈（§3.3）：合入主工作区冲突不再直接 blocked——worktree 成果
            # 保留，标记 resume_run 让同一角色下轮 re-enter 消解冲突后重新合并；
            # 限次防死循环（2 次后仍冲突才 blocked，交人工）。
            attempts = self._merge_heal.get(task.id, 0)
            if attempts < 2:
                self._merge_heal[task.id] = attempts + 1
                # 冲突同步进 Agent 的 worktree：主工作区未提交改动以 apply --3way
                # 打进沙盒（冲突标记落在 Agent 可编辑的文件里），Agent 才有东西可解
                injected = ""
                try:
                    dirty = self.git.run("diff", "--binary")
                    if dirty.strip():
                        patch = tempfile.NamedTemporaryFile(delete=False, suffix=".patch")
                        patch.write(dirty.encode("utf-8", errors="replace"))
                        patch.close()
                        Git(wt_path).run("apply", "--3way", str(Path(patch.name)))
                        Path(patch.name).unlink(missing_ok=True)
                        injected = "主工作区未提交改动已同步进 worktree（含冲突标记）"
                except GitError as e:
                    injected = f"冲突同步失败（{e}）——请在 worktree 中对齐主工作区差异"
                from .task_model import set_task_file_resume
                set_task_file_resume(task.path, True)
                result.notes = (result.notes + "\n" if result.notes else "") + (
                    f"[冲突自愈] 合入主工作区发生冲突（第 {attempts + 1} 次自愈），已标记续跑。{injected}"
                    "请在 worktree 中解决 <<<<<<< 冲突标记、重跑测试后重新完成。")
                self.log.warning("任务 %s 合入冲突，标记续跑自愈（第 %d/2 次）",
                                 task.id, attempts + 1)
                return "open", review
            self.log.warning("任务 %s 合入冲突自愈次数耗尽，转 blocked 交人工", task.id)
            return "blocked", review

        # fail / error：不合并且不清 worktree（成果与 WIP 提交保留）
        if review.verdict == "fail":
            self.log.info("任务 %s 审查不通过：%s", task.id, review.summary)
        else:
            self.log.warning("任务 %s 审查失败（保持待审可补审）：%s", task.id, review.error)
        return "blocked", review

    def _merge_to_stage_and_land_main(self, task: Task, result: TaskResult,
                                      branch: str, wt_path: Path | None = None) -> bool:
        """合并任务分支至内部集成分支 orcsy/stage/<proj>，并增量安全落地主分支工作区。

        严守原则：绝不在主分支执行 git commit 与 git push，最后提交留待人工把关。
        """
        main_branch = self.project.allowed_branch or self.git.current_branch()
        stage_branch = self._stage_branch()
        stage_wt = self._stage_worktree()
        self._activity_stage(phase="merging", action="land_code",
                             target="合入主分支工作区（不自动提交）")
        if not self.git.branch_exists(stage_branch):
            self.git.run("branch", stage_branch, main_branch)

        reworked = (getattr(result.review, "verdict", "") == "pass"
                    and self._review_round_of(task) > 0
                    and self.review_cfg.squash_merge)
        summary_msg = getattr(result.review, "summary", "") or f"fix: {task.title}"
        commit_msg = (f"{summary_msg.splitlines()[0][:200]}\n\n"
                      f"Task: {task.id}（审查返工后收敛，squash 自 {branch}）")

        ok, prev_hash, new_hash, err = self.git.merge_into_stage(
            stage_branch,
            stage_wt,
            result.wip_commit or branch,
            f"Merge arranger work for {task.id}",
            squash=reworked,
            commit_msg=commit_msg,
        )
        if not ok:
            self.log.warning("任务 %s 合入集成分支 %s 冲突：%s", task.id, stage_branch, err)
            result.notes = (result.notes + "\n" if result.notes else "") + (
                f"合入集成分支 {stage_branch} 发生冲突（工作分支 {branch} 已保留，主分支未受影响）：{err}"
            )
            return False

        landed, land_err = self.git.apply_commit_delta_to_main(prev_hash, new_hash)
        if not landed:
            self.log.warning("任务 %s 增量落地主工作区冲突：%s", task.id, land_err)
            # 回退 stage 分支到合入前，保持 stage 与主工作区一致性
            try:
                Git(stage_wt).run("reset", "--hard", prev_hash)
            except GitError:
                pass
            result.notes = (result.notes + "\n" if result.notes else "") + (
                f"增量合入主工作区发生冲突（提交已保留在 {branch} 分支，主分支代码未损坏）：{land_err}"
            )
            return False

        result.commit = ""
        result.pushed = False
        append_progress(task.path, "📥 代码已安全合入主分支工作区（未自动提交，等待人工把关 commit）")
        self._cleanup_worktree_changes(wt_path)
        return True

    def _skipped_review(self, reason: str):
        """构造 skipped 审查结论（未启用审查时随结果落档）。"""
        from .review import VERDICT_SKIPPED, ReviewResult
        return ReviewResult(verdict=VERDICT_SKIPPED, summary=f"审查未执行（{reason}）",
                            model=self.review_llm.model if self.review_llm else "")

    def _review_non_git(self, task: Task, response: AgentResponse,
                        result: TaskResult) -> tuple[str, object]:
        """非 git 项目 action=completed：无提交/合并，审查直接读项目目录。

        fail 同样走返工（agent 层分派）；Agent 的改动已在盘上，返工从现状续作。
        """
        ci_review = self._run_ci_gate(task, Path(self.project.path), None, result)
        if ci_review is not None:
            result.review = ci_review
            return "blocked", ci_review
        quality_review = self._run_quality_gate(
            task, Path(self.project.path), None, result)
        if quality_review is not None:
            result.review = quality_review
            return "blocked", quality_review
        active, skip_reason = self._review_active()
        if not active:
            ok, reason = self._verify_claim(task)
            if not ok:
                return self._mark_stale_claim(task, result, reason)
            review = self._skipped_review(skip_reason)
            self._record_workspace_diff()
            self._note_nested_repo_commit(task)
            return "done", review
        append_progress(task.path, "🔍 独立审查开始（合并前）")
        self._activity_stage(phase="reviewing", action="review_code",
                             target=f"第 {int(getattr(task, 'review_round', 0) or 0) + 1} 轮独立审查")
        from .task_model import remove_task_section, set_task_file_review_pending
        disputes = list(getattr(result, "review_disputes", []) or [])
        if disputes:
            from .task_model import upsert_task_section
            upsert_task_section(task.path, "## 审查申诉",
                                self._review_dispute_section(disputes))
            self._rec_event(
                "review_dispute", count=len(disputes),
                issue_ids=[str(d.get("issue_id") or "")[:40] for d in disputes])
        else:
            remove_task_section(task.path, "## 审查申诉")
        set_task_file_review_pending(task.path, True)
        review = self._run_review_non_git(
            task, ci_summary=self._gate_summary_text(result, "ci"),
            quality_summary=self._gate_summary_text(result, "quality"),
            disputes=disputes)
        result.review = review
        set_task_file_review_pending(task.path, False)
        self._record_review_usage(task, review)
        self._record_review_artifact(review, disputes=disputes)
        if getattr(review, "evidence_downgraded", 0):
            self._rec_event("review_evidence_downgraded",
                            count=int(review.evidence_downgraded))
        if getattr(review, "overrode_prior", False):
            self._rec_event("review_override", verdict=review.verdict,
                            summary=getattr(review, "summary", "")[:300])
        if getattr(review, "verdict", "") in ("pass", "fail"):
            remove_task_section(task.path, "## 审查申诉")
            remove_task_section(task.path, "## 人工审查裁决")
        if review.verdict == "pass":
            ok, reason = self._verify_claim(task)
            if not ok:
                return self._mark_stale_claim(task, result, reason)
            self._record_workspace_diff()
            self._note_nested_repo_commit(task)
            return "done", review
        return "blocked", review

    def _run_review_non_git(self, task: Task, ci_summary: str = "",
                            quality_summary: str = "",
                            disputes: list[dict] | None = None):
        """工作区模式（未开启提交合并或非 git 项目）的审查执行：根为项目目录。"""
        from .review import review_task
        skills = self._load_skills_for_review()
        diff = self._workspace_diff() if self.is_git_repo else ""
        return review_task(
            self.project, task, self.project.path,
            "", "", diff, self.review_llm,
            guide_content=self._load_guide(), skill_bodies=skills,
            knowledge_refs=self.project.knowledge_refs or [],
            allowed_commands=self.allowed_commands,
            approval_gate=self._make_approval_gate(task),
            max_turns=(-1 if self.review_cfg.max_turns == -1 else max(1, self.review_cfg.max_turns)),
            allow_test_commands=self._review_allow_test_commands(task),
            extra_env=self.extra_env, ci_summary=ci_summary,
            quality_summary=quality_summary,
            max_issues=self.review_cfg.max_issues,
            prior_issues=self._prior_review_issues(task), disputes=disputes,
            require_evidence=bool(getattr(
                self.review_cfg, "require_evidence", True)),
            verify_repro=bool(getattr(self.review_cfg, "verify_repro", True)),
            sandbox=self.exec_sandbox,
            code_graph_cfg=self.code_graph_cfg,
            code_graph_cache_dir=self._code_graph_cache_dir,
            parent_activity_id=str(getattr(getattr(self, "_activity_handle", None), "agent_id", "") or ""))

    def _merge_and_push(self, task: Task, result: TaskResult,
                        branch: str, wt_path: Path | None = None) -> bool:
        """审查通过后合并工作分支回主分支（返回是否成功）。

        返工任务（review_round>0）且 squash_merge 开启时用 --squash 收敛分支
        上全部 WIP 提交为单提交；未返工任务维持 --no-ff（历史行为不变）。
        """
        reworked = (getattr(result.review, "verdict", "") == "pass"
                    and self._review_round_of(task) > 0
                    and self.review_cfg.squash_merge)
        main_branch = self.project.allowed_branch or self.git.current_branch()
        try:
            if not self.git.has_commits():
                # 零提交空仓库：主分支尚无 commit，直接以工作分支成果作为主分支起始提交
                self.git.run("checkout", "-B", main_branch, branch)
            else:
                self.git.checkout(main_branch)
                if reworked:
                    # --squash 把分支尖内容暂存到索引但不产生 merge commit：
                    # 用 Agent 的提交信息收敛为单提交（正文附任务 ID 与审查轮数可溯）
                    message = (getattr(result.review, "summary", "") or f"fix: {task.title}")
                    self.git.run("merge", "--squash", branch)
                    commit_msg = (f"{message.splitlines()[0][:200]}\n\n"
                                  f"Task: {task.id}（审查返工后合并，squash 自 {branch}）")
                    self.git.commit(commit_msg, author=self.git_author)
                else:
                    self.git.run("merge", "--no-ff", "-m",
                                 f"Merge arranger work for {task.id}", result.wip_commit or branch)
        except GitError:
            self.git.run("merge", "--abort", check=False)
            # squash 冲突没有 MERGE_HEAD；保留索引与工作树供人工裁决，
            # 不能 reset --hard：用户可能在合并期间修改了其他文件。
            self.log.exception("合并任务 %s 的提交失败，保留分支 %s 供人工处理",
                               task.id, branch)
            result.notes = (result.notes + "\n" if result.notes else "") + \
                f"合并主分支失败，提交保留在 {branch} 分支，需人工介入"
            return False

        result.commit = self.git.run("rev-parse", "--short", "HEAD")
        result.pushed = False
        if self.git.has_remote("origin"):
            try:
                self.git.push("origin", main_branch)
                result.pushed = True
            except GitError as e:
                self.log.warning("推送失败（不影响本地结果）：%s", e)

        self._cleanup_worktree_changes(wt_path)
        return True

    def _review_round_of(self, task: Task) -> int:
        """任务文件的当前返工轮数（解析回读；审查通过前 agent 层尚未累加）。"""
        try:
            from .task_model import parse_task_file
            return parse_task_file(task.path).review_round
        except Exception:  # noqa: BLE001 — 回读失败按未返工处理
            return 0

    def _load_guide(self) -> str:
        """项目指引内容（审查 agent 的验收参照；任务 agent 的一份由 agent 层传）。"""
        guide_path = self.project.path / self.project.guide_file
        try:
            return guide_path.read_text(encoding="utf-8")
        except OSError:
            return ""

    def _commit_and_merge(self, task: Task, response: AgentResponse, result: TaskResult) -> bool:
        """提交 worktree 改动并合回主分支。返回是否成功完成合并。"""
        message = response.commit_message or f"fix: {task.title}"
        committed = self.worktree_git.commit(message, author=self.git_author)
        if not committed:
            self.log.warning("模型报告 completed 但 worktree 无任何改动（任务 %s）", task.id)
            result.notes = (result.notes + "\n" if result.notes else "") + \
                "注意：Agent 报告完成但未产生文件改动，任务按 blocked 处理"
            return False

        result.commit = self.worktree_git.run("rev-parse", "--short", "HEAD")

        # 合回主分支
        main_branch = self.project.allowed_branch or self.git.current_branch()
        try:
            if not self.git.has_commits():
                self.git.run("checkout", "-B", main_branch, result.commit)
            else:
                self.git.checkout(main_branch)
                self.git.run("merge", "--no-ff", "-m", f"Merge arranger work for {task.id}",
                             result.commit)
        except GitError:
            self.log.exception("合并任务 %s 的提交失败，保留分支 %s 供人工处理",
                               task.id, f"arranger/{self.project.name}")
            result.notes = (result.notes + "\n" if result.notes else "") + \
                f"合并主分支失败，提交保留在 arranger/{self.project.name} 分支，需人工介入"
            return False

        result.pushed = False
        if self.git.has_remote("origin"):
            try:
                self.git.push("origin", main_branch)
                result.pushed = True
            except GitError as e:
                self.log.warning("推送失败（不影响本地结果）：%s", e)

        self._cleanup_worktree_changes()
        return True

    # ---- 任务提示词 ----

    def _agent_loop_external(self, task: Task, work_root: Path, *,
                             isolated_worktree: bool, guide_content: str = "",
                             stop_event=None,
                             budget_tracker=None,
                             evidence_out: dict | None = None,
                             usage_out: dict | None = None,
                             transaction=None) -> AgentResponse:
        """外部 Harness 编码分支：只交付工作区改动，结果真值由 Orcsy 复核。"""
        from .harness import preflight_harness, run_harness

        spec = self.harness_spec
        if spec is None:
            return AgentResponse(action="blocked", summary="外部 Harness 未配置",
                                 files_changed=[], commit_message="",
                                 notes="项目选择 external runner 但未注入 Harness 契约")
        review_active, _ = self._review_active()
        reasons = preflight_harness(
            isolated_worktree=isolated_worktree,
            review_required=review_active,
            review_identity_known=bool(spec.model_identity),
            budget_enabled=budget_tracker is not None,
            usage_reporting=spec.reports_usage,
            harness_model=spec.model_identity,
            review_model=getattr(self.review_llm, "model", "") if review_active else "",
        )
        if reasons:
            msg = "；".join(reasons)
            self._rec_event("harness_result", status="refused",
                            harness=self.harness_id, reason=msg)
            return AgentResponse(action="blocked", summary="外部 Harness 预检未通过",
                                 files_changed=[], commit_message="", notes=msg)
        prompt = self._build_harness_prompt(task, guide_content)
        self._rec_event("harness_start", harness=self.harness_id,
                        executable=spec.executable,
                        timeout_seconds=spec.timeout_seconds)
        result = run_harness(spec, work_root=work_root, prompt=prompt,
                             stop_event=stop_event,
                             require_usage=spec.reports_usage,
                             process_sink=(
                                 (lambda pid, pgid: transaction.note_process(
                                     pid, pgid=pgid, kind="harness"))
                                 if transaction is not None else None))
        for event in result.events[:50]:
            self._rec_event(
                "harness_event", harness=self.harness_id,
                event_type=str(event.get("type") or "")[:40],
                message=str(event.get("message") or "")[:500])
        self._rec_event("harness_result", status=result.status,
                        harness=self.harness_id, exit_code=result.exit_code,
                        protocol_error=result.protocol_error[:500])
        evidence = {
            "id": self.harness_id,
            "status": result.status,
            "exit_code": result.exit_code,
            "protocol_error": result.protocol_error[:500],
        }
        if evidence_out is not None:
            evidence_out["harness"] = evidence
        if usage_out is not None and result.usage:
            usage_out.update({
                "turns": 1,
                "prompt_tokens": int(result.usage.get("prompt_tokens") or 0),
                "completion_tokens": int(result.usage.get("completion_tokens") or 0),
            })
        notes = [f"外部 Harness：{self.harness_id or spec.executable}（{result.status}）"]
        if result.protocol_error:
            notes.append(f"协议错误：{result.protocol_error}")
        if result.diagnostics:
            notes.append(result.diagnostics)
        if result.status == "completed":
            action = "completed"
        elif result.status == "blocked":
            action = "blocked"
        elif result.status == "cancelled":
            action = "cannot_do"   # run_task 将非 blocked 的失败映射为 cancelled
        else:
            action = "blocked"
        return AgentResponse(
            action=action,
            summary=result.summary or "外部 Harness 未给出摘要",
            files_changed=[],
            commit_message="",
            notes=chr(10).join(n for n in notes if n),
        )

    def _build_harness_prompt(self, task: Task, guide_content: str = "") -> str:
        """外部 CLI 的任务提示：任务正文 + 上游摘要 + 只改工作区的约束与结果协议。"""
        upstream = ""
        dep_ids = getattr(task, "depends_on", None) or []
        if dep_ids:
            from .task_model import read_done_summaries
            tasks_dir = (Path(task.path).parent if getattr(task, "path", None)
                         else self.project.path / self.project.tasks_dir)
            summaries = read_done_summaries(tasks_dir, dep_ids)
            if summaries:
                parts = ["## Upstream Task Delivery Summary", ""]
                for summary in summaries:
                    who = (f" (role: {summary['assignee']})"
                           if summary["assignee"] else "")
                    parts.append(f"### [{summary['id']}] {summary['title']}{who}")
                    parts.append(summary["summary"])
                    parts.append("")
                upstream = chr(10).join(parts) + chr(10)
        lines = [
            "# Current Task", "",
            f"- Task ID: {task.id}",
            f"- Title: {task.title}",
            f"- Priority: {task.priority}",
            f"- Assigned role: {task.assignee or self.team_role or 'general'}", "",
            "## Task Content", "", task.description, "",
            upstream,
            ("## Project Guide" + chr(10) + chr(10)
             + guide_content.strip()[:8000] + chr(10)
             if guide_content.strip() else ""),
            "## Execution Constraints", "",
            "- Your current working directory is an isolated git worktree prepared by Orcsy for this task; modify only project files under it.",
            "- Do not run git commit / git push / switch branches; do not modify task files or Orcsy metadata.",
            "- Run relevant tests or build verification when possible; explain in the summary if unable to.",
            "- When finished, print exactly one JSON result event line to stdout:"
            ' {"type":"result","status":"completed|blocked|error","summary":"<short conclusion>"};'
            ' optional progress events: {"type":"progress","message":"..."}.',
        ]
        return chr(10).join(lines)

    def _build_task_prompt(self, task: Task,
                           enabled: frozenset[str] | None = None) -> str:
        # 工作要求里点名的工具按启用集过滤：被禁的工具不出现在提示词里，
        # 避免模型反复尝试调用一个不存在的工具浪费轮次
        def on(*names: str) -> bool:
            return enabled is None or any(n in enabled for n in names)

        explore = " / ".join(n for n in ("list_dir", "read_file", "find_files", "grep")
                             if on(n)) or "available tools"
        modify = " / ".join(n for n in ("write_file", "edit_file", "multi_edit",
                                        "delete_file", "move_file") if on(n))
        lines = [
            f"1. First use {explore} to understand the project structure and relevant code; follow AGENT.md.",
        ]
        if modify:
            lines.append(f"2. Use {modify} to modify code"
                         + ("; use run_command to run tests or build verification." if on("run_command")
                            else "."))
        elif on("run_command"):
            lines.append("2. Use run_command to run tests or build verification.")
        lines += [
            f"{len(lines) + 1}. When verification passes, call finish (action=completed) with the conclusion and commit message.",
            f"{len(lines) + 1}. If you cannot complete the task, also call finish (action=blocked or cannot_do) explaining why.",
            f"{len(lines) + 1}. Use paths relative to the project root everywhere.",
        ]
        # Pass through upstream delivery summaries for downstream contract alignment.
        upstream_block = ""
        dep_ids = getattr(task, "depends_on", None) or []
        if dep_ids:
            from .task_model import read_done_summaries
            tasks_dir = Path(task.path).parent if getattr(task, "path", None) else (self.project.path / self.project.tasks_dir)
            summaries = read_done_summaries(tasks_dir, dep_ids)
            if summaries:
                parts = ["## Upstream Task Delivery Summary\n"]
                for s in summaries:
                    who = f" (role: {s['assignee']})" if s["assignee"] else ""
                    parts.append(f"### [{s['id']}] {s['title']}{who}\n{s['summary']}\n")
                upstream_block = "\n".join(parts) + "\n"

        original_block = ""
        if getattr(task, "parent_id", ""):
            try:
                from .task_model import task_original_requirement
                original_req = task_original_requirement(task)
                if original_req:
                    original_block = (
                        "## Original User Requirement (authoritative)\n\n"
                        f"{original_req}\n\n"
                        "The subtask description below was derived by PM and may have paraphrased or omitted"
                        " details. When it conflicts with or drops explicit constraints from the original"
                        " requirement (technology stack, dependency/offline limits, acceptance, QA or verification"
                        " requirements), the original requirement wins.\n\n"
                    )
            except Exception:  # noqa: BLE001 — prompt injection is best-effort
                original_block = ""

        resume_block = ""
        if getattr(task, "resume_run", False):
            resume_block = (
                "## Resume Notes\n\n"
                "The previous run was interrupted during commit/review; prior code changes are preserved in the worktree.\n"
                "Check the current state with git status / git diff and continue from existing changes;"
                " do not rewrite from scratch or discard prior work.\n\n")

        rework_block = ""
        is_rework = (int(getattr(task, "review_round", 0) or 0) > 0
                     or "## 审查结果" in (task.description or "")
                     or "## 安全审查结果" in (task.description or "")
                     or "## Review Results" in (task.description or "")
                     or "## Security Audit Results" in (task.description or ""))
        if is_rework:
            rework_block = (
                "## Rework & Review Disputes\n\n"
                "- Review comments in the task body are **hypotheses to verify, not orders**. Check each item first;"
                " if valid, make the minimal fix and run relevant tests/builds; if invalid, conflicts with acceptance"
                " criteria, or fixing would break existing behavior, **do not blindly change code**.\n"
                "- For invalid review comments, run counter-evidence with `run_command` (relevant tests/builds), then use"
                " `finish.review_disputes` with the `[id:xxxxxxxx]` after the issue to submit reason and evidence;"
                " do not dispute without evidence.\n"
                "- Before `action=completed` on a rework round you MUST run relevant tests/builds and leave successful"
                " evidence; tasks with no runnable tests must explicitly declare `review_no_tests`.\n\n")

        state_block = ""
        try:
            from .task_state import load_state, progress_summary, tasks_dir_for_path
            td = tasks_dir_for_path(task.path)
            st = load_state(td, task.id)
            if (int(st.get("revision") or 0) > 1
                    or st.get("summary") or st.get("completed") or st.get("remaining")):
                summary = progress_summary(td, task.id, max_chars=900)
                if summary:
                    state_block = (
                        "## Externalized Progress State\n\n"
                        f"{summary}\n\n"
                        "Use read_task_state to refresh this structured summary on demand instead of"
                        " replaying prior conversation history.\n\n")
        except Exception:  # noqa: BLE001 — prompt injection is best-effort
            state_block = ""

        source_block = ""
        if getattr(self, "team_role", "") == "pm":
            try:
                from .probe import project_source_state
                st = project_source_state(
                    Path(self.project.path),
                    tasks_dir=getattr(self.project, "tasks_dir", "tasks"),
                    guide_file=getattr(self.project, "guide_file", "AGENT.md"),
                )
                if st.get("has_source"):
                    samples = list(st.get("manifests") or []) + list(st.get("source_files") or [])
                    sample_text = ", ".join(samples[:8]) or "(see project root)"
                    source_block = (
                        "## Project Source State\n\n"
                        f"EXISTING: source files or build manifests detected ({sample_text})."
                        " Treat this as an existing codebase; do not re-scaffold from scratch unless"
                        " the task explicitly asks.\n\n"
                    )
                else:
                    source_block = (
                        "## Project Source State\n\n"
                        "EMPTY: no source code or build manifest was found in the project root"
                        " (only project metadata such as tasks/, AGENT.md, .git). This is a brand-new project.\n"
                        "If your team roster includes an `architect` member, follow the empty-project workflow:"
                        " create an architecture + runnable scaffold subtask assigned to that architect first,"
                        " and make all backend/frontend/QA subtasks depend on it via `depends_on_refs`.\n\n"
                    )
            except Exception:  # noqa: BLE001 — prompt injection is best-effort
                source_block = ""

        return (
            f"# Current Task\n\n"
            f"- Task ID: {task.id}\n"
            f"- Title: {task.title}\n"
            f"- Priority: {task.priority}\n"
            f"- Type: {task.kind}\n"
            f"- Assigned role: {task.assignee or self.team_role or 'general'}\n"
            f"- Labels: {', '.join(task.labels) if task.labels else 'none'}\n\n"
            f"{resume_block}"
            f"{rework_block}"
            f"{state_block}"
            f"{source_block}"
            f"{original_block}"
            f"## Task Content\n\n{task.description}\n\n"
            f"{upstream_block}"
            f"## Work Requirements\n\n" + "\n".join(lines)
        )
