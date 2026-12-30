"""TaskExecutor 的 run_task 生命周期主流程 mixin。"""

from __future__ import annotations

import json
import time
from pathlib import (
    Path,
)

from orcsy.executor.types import BLOCKING_BUG_SEVERITIES, TaskResult, _bug_gate, _ExecutorBase, _RouteRejected
from orcsy.executor.types import READONLY_VERIFY_ROLES as READONLY_VERIFY_ROLES
from orcsy.git.worktree import WORKTREE_DIR as WORKTREE_DIR
from orcsy.llm import LLMError
from orcsy.runtime.budget import BudgetExceeded, BudgetTracker, get_budget_config
from orcsy.runtime.skills import Skill
from orcsy.tasks.control import get_task_controls
from orcsy.tasks.model import Task, append_progress
from orcsy.tools import (
    TaskStopped,
)


class ExecutorLifecycleMixin(_ExecutorBase):
    """TaskExecutor 的 run_task 生命周期主流程 mixin。"""

    def run_task(self, task: Task, guide_content: str,
                 skills: list[Skill] | None = None) -> TaskResult:
        """执行一个任务（含实时行动轨迹生命周期包装）。"""
        from orcsy.activity import get_activity_registry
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
            from orcsy.runlog import get_run_store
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
            from orcsy.runtime.model_capabilities import evaluate_route, reason_text, record_route_decision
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
            from orcsy.tasks.state import tasks_dir_for_path, update_state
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
                from orcsy.tasks.state import record_progress_line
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
            # 如实回报停止来源：看门狗兜底停止（状态漂移）不是用户点的停止，
            # 统一写成「用户在看板强制停止」会把排查方向带偏。
            src = controls.stop_source(self.project.name, task.id)
            if src == "看板":
                stop_text = "已被用户在看板强制停止"
            elif src:
                stop_text = f"已被{src}停止"
            else:
                stop_text = "已被强制停止"
            self.log.warning("任务 %s %s", task.id, stop_text)
            result.outcome = "cancelled"
            result.notes = stop_text
            result.turns = int(usage.get("turns", 0))
            result.prompt_tokens = int(usage.get("prompt_tokens", 0))
            result.completion_tokens = int(usage.get("completion_tokens", 0))
            append_progress(task.path, f"⏹ {stop_text}（可按需重新入队）")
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
            from orcsy.runtime.usage import get_usage_store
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
                from orcsy.integrations.notify import notify_task_end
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
            from orcsy.tasks.state import tasks_dir_for_path, update_state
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
