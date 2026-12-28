"""review 领域 TaskExecutor mixin（从 executor.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

import contextlib
import tempfile
from pathlib import (
    Path,
)
from typing import Any

from orcsy.executor.types import READONLY_VERIFY_ROLES, TaskResult, _ExecutorBase
from orcsy.git.ops import Git, GitError
from orcsy.llm import AgentResponse
from orcsy.runtime.skills import skill_bodies
from orcsy.tasks.control import get_task_controls
from orcsy.tasks.model import Task, append_progress


class ExecutorReviewMixin(_ExecutorBase):
    """TaskExecutor 的 review 领域方法集；由 executor.TaskExecutor 继承组合。"""

    def _run_review(self, task: Task, review_pending_path: Path | None,
                    wt_path: Path | None = None,
                    base_branch: str | None = None,
                    work_branch: str | None = None,
                    ci_summary: str = "", quality_summary: str = "",
                    security_summary: str = "",
                    disputes: list[dict] | None = None) -> Any:
        """构建审查上下文并执行审查 agent（见 review.review_task）。"""
        from orcsy.runtime.review import (
            review_task,  # 局部导入避免 executor→review 循环依赖  # 局部导入避免 executor→review 循环依赖
        )

        target_wt = wt_path or self.review_work_root(task)
        review_llm = self.review_llm
        if review_llm is None:
            raise RuntimeError("审查模型未配置，无法执行审查")
        skills = self._load_skills_for_review()
        gate = self._make_approval_gate(task)
        prior = self._prior_review_issues(task)
        try:
            return review_task(
                self.project, task, target_wt,
                "", "",
                self._review_diff(task, wt_path=target_wt,
                                  base_branch=base_branch, work_branch=work_branch),
                review_llm,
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
            from orcsy.runlog import get_run_store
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
                from orcsy.runtime.skills import load_skills, skills_for_project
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
            from orcsy.runtime.usage import get_usage_store
            get_usage_store().record(
                self.project.name, task.id, review.verdict, review.turns,
                review.prompt_tokens, review.completion_tokens,
                review.model, kind="review",
                role=self.team_role, agent_name=self.agent_name,
                cached_tokens=getattr(review, "cached_tokens", 0),
                cache_write_tokens=getattr(review, "cache_write_tokens", 0))
        except Exception:  # noqa: BLE001 — 台账是旁路
            self.log.warning("审查用量记录失败（可忽略）", exc_info=True)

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
        from orcsy.tasks.model import remove_task_section, set_task_file_review_pending
        disputes = list(getattr(result, "review_disputes", []) or [])
        if disputes:
            from orcsy.tasks.model import upsert_task_section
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
                from orcsy.tasks.model import set_task_file_resume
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
        from orcsy.runtime.review import VERDICT_SKIPPED, ReviewResult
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
        from orcsy.tasks.model import remove_task_section, set_task_file_review_pending
        disputes = list(getattr(result, "review_disputes", []) or [])
        if disputes:
            from orcsy.tasks.model import upsert_task_section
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
        from orcsy.runtime.review import review_task
        review_llm = self.review_llm
        if review_llm is None:
            raise RuntimeError("审查模型未配置，无法执行审查")
        skills = self._load_skills_for_review()
        diff = self._workspace_diff() if self.is_git_repo else ""
        return review_task(
            self.project, task, self.project.path,
            "", "", diff, review_llm,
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
            from orcsy.security.premerge import PremergeConflict, PremergeError, verify_candidate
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
                from orcsy.runlog import redact_text
                self._rec_event("premerge_test", verdict="pass", base=main_sha,
                                command=redact_text(" ".join(self.project.premerge_test_command or []), 300),
                                output=redact_text(output, 4000))
                if self.git.rev_parse(base_branch) != main_sha:
                    raise PremergeError("合并前候选基线变化，拒绝使用过期测试结果")
                if stage_mode:
                    from orcsy.security.premerge import stage_matches_main_workspace
                    if not stage_matches_main_workspace(self.git, main_branch, base_branch):
                        raise PremergeError("合并前主工作区与 stage 不再一致，拒绝落地")
                elif self.git.is_dirty() or self.git.current_branch() != main_branch:
                    raise PremergeError("合并前主工作区发生变化，拒绝使用过期测试结果")
                ok, reason = self._verify_claim(task)
                if not ok:
                    raise PremergeError(f"重测后任务租约失效，拒绝合入：{reason}")
            except PremergeConflict as exc:
                from orcsy.runlog import redact_text
                result.notes = (result.notes + "\n" if result.notes else "") + redact_text(str(exc), 2000)
                self._rec_event("premerge_test", verdict="conflict", summary=redact_text(str(exc), 2000))
                return False
            except (PremergeError, GitError) as exc:
                from orcsy.runlog import redact_text
                result.block_reason = "premerge_test_failed"
                result.notes = (result.notes + "\n" if result.notes else "") + redact_text(str(exc), 2000)
                self._rec_event("premerge_test", verdict="fail", summary=redact_text(str(exc), 2000))
                return None
        if result.block_reason == "premerge_test_failed":
            result.block_reason = ""
        if self.commit_and_merge:
            return self._merge_and_push(task, result, branch, wt_path=wt_path)
        return self._merge_to_stage_and_land_main(task, result, branch, wt_path=wt_path)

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
            from orcsy.tasks.model import parse_task_file
            return parse_task_file(task.path).review_round
        except Exception:  # noqa: BLE001 — 回读失败按未返工处理
            return 0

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
