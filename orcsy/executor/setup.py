"""TaskExecutor 的初始化、路径/worktree/审批门与工具开关 mixin。"""

from __future__ import annotations

import tempfile
from pathlib import (
    Path,
)
from typing import Any

from orcsy.config import (
    ApprovalProviderConfig,
    LLMConfig,
    LocalDebugConfig,
    ProjectConfig,
    ReviewConfig,
    RiskApprovalConfig,
)
from orcsy.executor.types import READONLY_VERIFY_ROLES as READONLY_VERIFY_ROLES
from orcsy.executor.types import _ExecutorBase
from orcsy.git.ops import Git, GitError
from orcsy.git.worktree import WORKTREE_DIR as WORKTREE_DIR
from orcsy.git.worktree import WorktreeManager, safe_wt_name
from orcsy.runtime.logging_setup import get_logger
from orcsy.security.approvals import args_preview, requires_approval
from orcsy.tasks.model import Task, append_progress
from orcsy.tools import (
    TOGGLEABLE_TOOLS,
)


class ExecutorSetupMixin(_ExecutorBase):
    """TaskExecutor 的初始化、路径/worktree/审批门与工具开关 mixin。"""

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
                 merge_lock: Any | None = None,
                 merge_coordinator: Any | None = None,
                 skills_base: Path | None = None,
                 claims: Any | None = None) -> None:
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
        from orcsy.runtime.candidates import MergeCoordinator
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
        from orcsy.config import _expand_tools_map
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
        from orcsy import executor as _ex
        manager = _ex.get_manager()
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
            from orcsy.security.operation_policy import decide_operation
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
        from orcsy.tools import DEFAULT_OFF_TOOLS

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
        from orcsy.runtime.lsp import get_lsp_config
        lsp_on = bool(getattr(get_lsp_config(), "enabled", False))
        if not ((self.code_graph_cfg and getattr(self.code_graph_cfg, "enabled", False))
                or lsp_on):
            enabled.discard("code_map")
            enabled_all = False
        if enabled_all:
            return None
        return frozenset(enabled | {"finish"})  # finish 是协议工具，恒可用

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
