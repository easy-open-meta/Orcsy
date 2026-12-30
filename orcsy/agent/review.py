"""ProjectAgent 审查 mixin：待审任务扫描、审查回写、告警与重规划（从 orcsy/agent.py 拆出）。"""

from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path

from orcsy.agent.common import (
    _CI_HEADING,
    _FRONTMATTER_RE,
    _PERMANENT_REVIEW_ERROR_RE,
    _QUALITY_HEADING,
    _REVIEW_HEADING,
    _SECURITY_HEADING,
    _now_str,
    _result_block,
    _strip_result_section,
    parse_task_fresh,
)
from orcsy.config import resolve_review_rounds
from orcsy.executor import TaskExecutor, TaskResult
from orcsy.runtime.skills import Skill, load_skills, skills_for_project
from orcsy.runtime.templates import default_guide
from orcsy.tasks.model import (
    Task,
    append_progress,
    increment_task_file_review_round,
    set_task_file_block_notes,
    set_task_file_block_reason,
    set_task_file_review_pending,
    set_task_file_status,
)


class AgentReviewMixin:
    """ProjectAgent 的 review 领域方法集；由 agent.ProjectAgent 继承组合。"""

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
            # 开工前标 in_progress：审查期间有活着的执行线程（review_task 内部
            # 注册停止信号），任务文件若仍是 open 会被看门狗判定「状态漂移」
            # 并强制停止 → 审查以 error 收场 → 下轮补审再被同样杀掉，自旋。
            self._mark_pending_review_in_progress(task)
            try:
                result = self._review_pending_task(task)
                if result is not None:
                    self._write_back_result(task, result)
                    self._cleanup_session_bus(task)
                    self._release_claim(task)
                    self._record_health(task, result)
                    results.append(result)
                # result 为 None 表示已自行归档（审查未启用兜底），文件已移走，
                # 无需再改状态。
            except Exception:
                # 补审/回写异常不能让任务永远停在 in_progress（无人扫描、
                # 下游依赖全卡）。回退到 open 并保持 pending，下轮补审接手。
                self.log.warning("补审任务 %s 异常，回退为待办等待下轮补审",
                                 task.id, exc_info=True)
                set_task_file_status(task.path, "open")
                set_task_file_review_pending(task.path, True)
        return results

    def _mark_pending_review_in_progress(self, task: Task) -> None:
        """补审开始前把任务标成 in_progress（看门狗的状态漂移判定需要）。

        补审只跑审查、不重跑执行 Agent，但审查期间同样有活着的执行线程
        （`review_task` 内部注册停止信号）。若任务文件仍是 open，看门狗每
        10 秒巡检就会判定「状态漂移」并强制停止——审查随即以 TaskStopped
        收场（verdict=error），下轮补审再被同样杀掉，形成自旋：
        2026-12-30 生产实例上任务 P0-1-Architecture 被误杀 500+ 次，
        审查轮次无限自增，下游 7 个任务全部卡在 waiting。

        任务真正结束前必须保持 in_progress（与正常执行路径一致，参见
        `orcsy/tools/task/create.py` 里 create_tasks 不提前改 done 的同源教训）。
        收尾状态由 `_write_back_result` 按各分支写回（done/blocked/open），
        此处只负责开工标记。
        """
        self._set_status(task.path, "in_progress")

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
            from orcsy.git.ops import Git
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
            from orcsy.tasks.model import _set_frontmatter_field
            _set_frontmatter_field(path, None, "requeue_seq", None)

    def _mark_in_progress(self, task: Task) -> None:
        # 标 in_progress 也清除受阻戳：任务已重新开工，不再享受插队优先
        from orcsy.tasks.model import _set_frontmatter_field
        self._set_status(task.path, "in_progress")
        _set_frontmatter_field(task.path, None, "requeue_seq", None)
        # 清掉上次的受阻原因（预算/stale_lease），避免本轮成功后仍显示旧原因
        set_task_file_block_reason(task.path, "")
        # 同步清掉上次的受阻原因全文，避免本轮成功后卡片仍显示旧受阻说明
        set_task_file_block_notes(task.path, "")

    def _alert_event(self, kind: str, task: Task, result: TaskResult, *,
                     headline: str = "", level: str = "", status: str = "",
                     review: object | None = None, reason: str = "",
                     extra: dict | None = None) -> None:
        """任务完成/受阻/审查事件 → 外部告警（默认关闭时零开销）。"""
        try:
            from orcsy.alerts import notify_task_event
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

    def _maybe_replan(self, task: Task, result: TaskResult) -> None:
        """最终受阻后按 ORC-01 条件触发重规划（旁路，失败不影响任务结果）。"""
        cfg = self.replan_cfg
        if cfg is None or not getattr(cfg, "enabled", False):
            return
        if not getattr(task, "parent_id", ""):
            return
        try:
            from orcsy.runtime.replanning import apply_replan, consider_replan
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
        from orcsy.runlog import get_run_store
        get_run_store().append_event(
            self.project.name, getattr(result, "run_id", ""), "replan_trigger",
            trigger=reason, failed=task.id,
            signature=decision.get("signature", ""),
            downstream=downstream, replan_task=replan_id)
        self.log.warning("任务 %s 触发动态重规划（%s），新任务 %s，下游 %d 个",
                         task.id, reason, replan_id, len(downstream))

    def _risk_section(self, result: TaskResult, risk) -> str:
        """任务正文「## 风险审批」：等级、原因、范围与人工决定。"""
        from orcsy.runlog import redact_text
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
            from orcsy.runtime.usage import get_usage_store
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


__all__ = [
    "AgentReviewMixin",
]
