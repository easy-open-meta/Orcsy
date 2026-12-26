"""ProjectAgent 回写 mixin：执行结果/错误写回、状态与归档（从 orcsy/agent.py 拆出）。"""

from __future__ import annotations

from pathlib import Path

from orcsy.agent.common import _RISK_HEADING, _now_str
from orcsy.executor import TaskResult
from orcsy.tasks.model import (
    Task,
    _parse_frontmatter,
    append_progress,
    append_task_dependencies,
    increment_task_file_qa_round,
    set_task_file_block_notes,
    set_task_file_block_reason,
    set_task_file_status,
)


class AgentWritebackMixin:
    """ProjectAgent 的 writeback 领域方法集；由 agent.ProjectAgent 继承组合。"""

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
                from orcsy.integrations.notify import notify_task_end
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
        from orcsy.runtime.review import VERDICT_PASS, ReviewResult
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
            from orcsy.tasks.comments import move_comments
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


__all__ = [
    "AgentWritebackMixin",
]
