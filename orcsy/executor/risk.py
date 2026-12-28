"""risk 领域 TaskExecutor mixin（从 executor.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

import json
import time
from pathlib import (
    Path,
)

from orcsy.executor.types import TaskResult, _ExecutorBase
from orcsy.git.ops import GitError
from orcsy.tasks.control import get_task_controls
from orcsy.tasks.model import Task, append_progress
from orcsy.tools import TaskStopped


class ExecutorRiskMixin(_ExecutorBase):
    """TaskExecutor 的 risk 领域方法集；由 executor.TaskExecutor 继承组合。"""

    def _assess_merge_risk(self, result: TaskResult, branch: str, wt_path: Path):
        """计算任务分支相对基准的 diff、文件与增删行数，返回风险评估。"""
        from orcsy.security.risk import assess_risk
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
            from orcsy.runlog import redact_text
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
        from orcsy.security.risk import failed_assessment
        from orcsy.security.risk_approval import get_manager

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
        from orcsy.runlog import redact_text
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
                from orcsy.runtime.audit import record as audit_record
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
        if cfg is None:
            result.block_reason = "risk_approval_provider_error"
            result.notes = (result.notes + chr(10) if result.notes else "") + (
                "风险审批未配置，拒绝合入")
            return False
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
        from orcsy.security.quorum_approval import get_manager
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
        from orcsy.runlog import redact_text
        from orcsy.security.risk import failed_assessment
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
