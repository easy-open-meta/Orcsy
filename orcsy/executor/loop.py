"""TaskExecutor 的 Agent 循环、提示词构建与外部 Harness 执行 mixin。"""

from __future__ import annotations

import json
from pathlib import (
    Path,
)

from orcsy.executor.types import READONLY_VERIFY_ROLES as READONLY_VERIFY_ROLES
from orcsy.executor.types import _ExecutorBase
from orcsy.git.worktree import WORKTREE_DIR as WORKTREE_DIR
from orcsy.integrations.mirrors import decorate_skill_body
from orcsy.llm import AgentResponse, finish_response
from orcsy.runtime.prompts import ARCHITECTURE_FILE, NOTES_FILE, build_system_prompt, prompt_cache_info
from orcsy.runtime.skills import Skill, skill_bodies
from orcsy.tasks.model import Task, append_progress
from orcsy.tasks.transaction import TaskTransaction
from orcsy.tools import (
    FinishSignal,
    ToolContext,
    _tool_path_dirs,
    persist_path_dirs,
    scan_tool_env,
)
from orcsy.tools.memory import LONG_TERM_FILE


class ExecutorLoopMixin(_ExecutorBase):
    """TaskExecutor 的 Agent 循环、提示词构建与外部 Harness 执行 mixin。"""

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
                from orcsy.security.process_guard import isolation_level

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
            from orcsy.config import resolve_debug_hosts
            from orcsy.runtime.debug_session import DebugSession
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
                from orcsy.runtime.session_bus import SessionBus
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
        import orcsy.executor.lifecycle as _lifecycle
        from orcsy import executor as _ex
        from orcsy.llm import LLMClient as _real_llm_client

        # 兼容两种测试/扩展替换方式：直接补丁 facade 的 LLMClient，或补丁
        # `run_task.__globals__["LLMClient"]`（lifecycle 模块命名空间）。
        client_cls = getattr(_lifecycle, "LLMClient", None)
        if client_cls is None or client_cls is _real_llm_client:
            client_cls = _ex.LLMClient
        client = client_cls(self.llm)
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

    def _load_guide(self) -> str:
        """项目指引内容（审查 agent 的验收参照；任务 agent 的一份由 agent 层传）。"""
        guide_path = self.project.path / self.project.guide_file
        try:
            return guide_path.read_text(encoding="utf-8")
        except OSError:
            return ""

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
            from orcsy.tasks.model import read_done_summaries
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
                from orcsy.tasks.model import task_original_requirement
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
            from orcsy.tasks.state import load_state, progress_summary, tasks_dir_for_path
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
                from orcsy.runtime.probe import project_source_state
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

    def _build_harness_prompt(self, task: Task, guide_content: str = "") -> str:
        """外部 CLI 的任务提示：任务正文 + 上游摘要 + 只改工作区的约束与结果协议。"""
        upstream = ""
        dep_ids = getattr(task, "depends_on", None) or []
        if dep_ids:
            from orcsy.tasks.model import read_done_summaries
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

    def _agent_loop_external(self, task: Task, work_root: Path, *,
                             isolated_worktree: bool, guide_content: str = "",
                             stop_event=None,
                             budget_tracker=None,
                             evidence_out: dict | None = None,
                             usage_out: dict | None = None,
                             transaction=None) -> AgentResponse:
        """外部 Harness 编码分支：只交付工作区改动，结果真值由 Orcsy 复核。"""
        from orcsy.integrations.harness import preflight_harness, run_harness
        from orcsy.runtime.runner import app_side_exec_refusal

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
        # Harness 进程在 App 内启动：配置了 Runner 即绕过隔离，按预检拒绝处理
        app_side = app_side_exec_refusal("外部 Harness 进程")
        if app_side:
            reasons.append(app_side + "请把项目/成员的 runner 改回 builtin。")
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
