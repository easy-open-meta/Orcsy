"""gates 领域 TaskExecutor mixin（从 executor.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

import json
import time
from pathlib import (
    Path,
)

from orcsy.config import ProjectQualityConfig, assert_review_model_distinct, review_enabled_for
from orcsy.executor.types import TaskResult, _ExecutorBase
from orcsy.git.ops import Git, GitError
from orcsy.tasks.control import get_task_controls
from orcsy.tasks.model import Task, append_progress


class ExecutorGatesMixin(_ExecutorBase):
    """TaskExecutor 的 gates 领域方法集；由 executor.TaskExecutor 继承组合。"""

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
        from orcsy.runtime.review import VERDICT_ERROR, VERDICT_FAIL, ReviewIssue, ReviewResult
        from orcsy.security.ci_gate import run_ci_gate

        append_progress(task.path, "🧪 CI 门禁开始（lint / 类型 / 构建 / 测试）")
        self._activity_stage(phase="merging", action="ci_gate",
                             target="lint / 类型 / 构建 / 测试")
        self._rec_event("ci_start", steps=[s.name for s in ci.steps])
        started = time.monotonic()

        def _on_step(step) -> None:
            from orcsy.runlog import redact_text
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

        from orcsy.runlog import redact_text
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
        from orcsy.runtime.review import cap_review_issues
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
        from orcsy.quality_gate import run_quality_gate
        from orcsy.runtime.review import VERDICT_ERROR, VERDICT_FAIL, ReviewIssue, ReviewResult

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

        from orcsy.runlog import redact_text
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
        from orcsy.runtime.review import cap_review_issues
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
        from orcsy.quality_gate import run_security_audit
        from orcsy.runtime.review import VERDICT_ERROR, VERDICT_FAIL, ReviewIssue, ReviewResult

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
        from orcsy.runlog import redact_text
        if audit.verdict == "error":
            # 停止/环境故障不是代码缺陷：按 error 保持待审补跑，不误判返工
            return ReviewResult(verdict=VERDICT_ERROR, source="security",
                                summary=audit.summary or "安全审查中止",
                                error=redact_text(audit.error, 2000))
        from orcsy.runtime.review import cap_review_issues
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
