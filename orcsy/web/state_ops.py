"""ops 领域 AppState mixin（从 web_state.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

import secrets
import shutil
import tempfile
import threading
import time
from pathlib import Path

import orcsy.tasks.approval as task_approval_mod
from orcsy.config import ProjectConfig, resolve_commands
from orcsy.integrations.exchange_rate import effective_usd_to_cny
from orcsy.integrations.mirrors import CATEGORY_KEYS
from orcsy.runlog import get_run_store
from orcsy.runtime.claims import claims_state_dir
from orcsy.runtime.usage import get_usage_store
from orcsy.security.approvals import get_manager
from orcsy.security.quorum_approval import get_manager as get_quorum_manager
from orcsy.security.risk_approval import get_manager as get_risk_approval_manager
from orcsy.tasks.chat import chat_summary, post_message, read_chat
from orcsy.tasks.comments import (
    MAX_BODY_CHARS,
    append_comment,
    get_mention_runner,
    mention_candidates,
    parse_mentions,
    read_comments,
)
from orcsy.tasks.model import append_progress, remove_task_section, upsert_task_section
from orcsy.tasks.service import adopt_comments as _svc_adopt_comments
from orcsy.tasks.service import task_path as _svc_task_path
from orcsy.web.common import log


class WebStateOpsMixin:
    """AppState 的 ops 领域方法集；由 web_state.AppState 继承组合。"""

    def approval_respond(self, data: dict) -> dict:
        """看板响应一条挂起的审批请求（批准/拒绝，可带「本任务内始终允许」）。"""
        rid = str(data.get("id") or "").strip()
        if not rid:
            raise ValueError("缺少审批请求 id")
        ok = get_manager().respond(rid, bool(data.get("approved")),
                                   always=bool(data.get("always")))
        if not ok:
            raise ValueError("审批请求不存在或已处理（可能已被响应或超时自动拒绝）")
        return {"ok": True}

    def risk_approval_respond(self, data: dict, *, actor: str = "",
                              ip: str = "") -> dict:
        """看板响应一条合入前风险审批；API Key 不允许代批。"""
        rid = str(data.get("id") or "").strip()
        if not rid:
            raise ValueError("缺少风险审批请求 id")
        if str(actor or "").startswith("api_key:"):
            raise ValueError("风险审批仅允许看板登录会话，API Key 不可代批")
        approved = data.get("approved")
        if not isinstance(approved, bool):
            raise ValueError("approved 必须是布尔值")
        comment = str(data.get("comment") or "")[:500]
        ok = get_risk_approval_manager().respond(
            rid, approved, comment=comment, actor=actor, ip=ip)
        if not ok:
            raise ValueError(
                "风险审批请求不存在或已处理（可能已被响应、超时或任务已停止）")
        return {"ok": True}

    def risk_approval_callback(self, provider_name: str,
                               headers: dict[str, str], raw_body: bytes) -> str:
        """外部 Provider 回调入口：按 Provider 配置验签并应用 quorum 决定。"""
        name = str(provider_name or "").strip()
        if not name:
            raise ValueError("缺少 Provider 名称")
        provider_cfg = self.config.approval_providers.get(name)
        if provider_cfg is None:
            raise ValueError(f"未知审批 Provider：{name}")
        manager = get_quorum_manager(claims_state_dir(self.config))
        return manager.apply_callback(name, provider_cfg, headers, raw_body)

    def stop_task(self, data: dict) -> dict:
        """强制停止执行中的任务：置位停止信号，循环在工具边界收尾为 cancelled。"""
        from orcsy.tasks.control import get_task_controls

        project = str(data.get("project") or "")
        task_id = str(data.get("id") or "").strip()
        if project not in self.agents:
            raise ValueError(f"未知项目：{project}")
        if not task_id:
            raise ValueError("缺少任务 id")
        if not get_task_controls().stop(project, task_id):
            raise ValueError("该任务当前不在执行中（可能已结束）")
        log.info("Web 强制停止任务 %s/%s", project, task_id)
        return {"ok": True,
                "message": "已发送停止信号，任务将在当前工具调用边界中止并标记为已取消"}

    def task_transaction(self, params: dict) -> dict:
        """任务最近一次事务摘要（人工回滚按钮态与预览）。"""
        from orcsy.tasks.task_transaction import transaction_info

        project = str(params.get("project") or "").strip()
        task_id = str(params.get("id") or "").strip()
        if not project or not task_id:
            raise ValueError("project 与 id 不能为空")
        return transaction_info(self.agents, project, task_id,
                                str(params.get("run_id") or ""))

    def cleanup_windows_sandbox(self, data: dict, *, actor: str = "") -> dict:
        """清理 Windows 沙箱痕迹（仅看板登录会话；API Key 不可代操作）。

        回收沙箱在项目/工具链目录上的 ACL、删除临时目录、AppContainer
        profile 与低权限本地用户。执行中任务仍引用这些授权，故拒绝在
        有任务执行时清理。
        """
        if str(actor or "").startswith("api_key:"):
            raise ValueError("沙箱清理仅允许看板登录会话，API Key 不可代操作")
        for agent in self.agents.values():
            if getattr(agent, "active_roles", None):
                raise ValueError("仍有任务正在执行，请先停止相关任务后再清理沙箱痕迹")
        try:
            from orcsy.security.windows_sandbox import cleanup
        except (ImportError, ValueError) as e:
            raise ValueError("Windows 沙箱清理仅在 Windows 可用") from e
        report = cleanup(
            str(self.config.exec_sandbox.windows.profile or "OrcsySandbox"),
            localuser_name=str(
                self.config.exec_sandbox.windows.localuser_name or "OrcsySandboxUser"))
        return {"ok": not report.get("errors"), "report": report}

    def rollback_task_transaction(self, data: dict, *, actor: str = "") -> dict:
        """人工回滚任务事务（仅看板登录会话；API Key 不可代操作）。"""
        from orcsy.tasks.task_transaction import rollback_task

        if str(actor or "").startswith("api_key:"):
            raise ValueError("人工回滚仅允许看板登录会话，API Key 不可代操作")
        project = str(data.get("project") or "").strip()
        task_id = str(data.get("id") or "").strip()
        if not project or not task_id:
            raise ValueError("project 与 id 不能为空")
        return rollback_task(self.agents, project, task_id,
                             run_id=str(data.get("run_id") or ""), actor=actor)

    def review_issue_disposition(self, data: dict, *, actor: str = "") -> dict:
        """人工逐条接受/驳回 AI 审查意见（仅看板登录会话）。"""
        from datetime import datetime

        from orcsy.tasks.control import get_task_controls

        if str(actor or "").startswith("api_key:"):
            raise ValueError("审查意见裁决仅允许看板登录会话，API Key 不可代操作")
        project = str(data.get("project") or "").strip()
        task_id = str(data.get("id") or "").strip()
        run_id = str(data.get("run_id") or "").strip()
        issue_id = str(data.get("issue_id") or "").strip()
        action = str(data.get("action") or "").strip().lower()
        reason = str(data.get("reason") or "").strip()
        if not project or not task_id or not run_id or not issue_id:
            raise ValueError("project / id / run_id / issue_id 不能为空")
        if action not in ("accept", "reject"):
            raise ValueError("action 必须是 accept 或 reject")
        if action == "reject" and not reason:
            raise ValueError("驳回审查意见必须填写理由")
        if get_task_controls().event(project, task_id) is not None:
            raise ValueError("任务正在执行，不能裁决审查意见")

        store = get_run_store()
        try:
            run = store.load_run(project, run_id, limit=1)
        except (FileNotFoundError, ValueError) as e:
            raise ValueError(f"运行记录不存在或不可读：{e}") from e
        meta = run.get("meta") or {}
        if str(meta.get("task_id") or "") != task_id:
            raise ValueError("run_id 与任务不匹配")
        issue = store.update_review_issue(
            project, run_id, issue_id,
            disposition=("rejected" if action == "reject" else "accepted"),
            disposition_reason=(reason[:500] if action == "reject" else ""),
            disposition_actor=actor or "user",
            disposition_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        if issue is None:
            raise ValueError("审查问题不存在或 review.json 不可写")
        fingerprint = str(issue.get("fingerprint") or
                          f"{issue.get('file') or ''}|"
                          f"{int(issue.get('line') or 0)}|"
                          f"{issue.get('severity') or ''}")
        store.append_event(
            project, run_id, "review_issue_disposition",
            actor=actor or "user", issue_id=issue_id, action=action,
            fingerprint=fingerprint, reason_chars=len(reason))
        updated = store.load_run(project, run_id, limit=1)

        found = task_approval_mod.find_task(self.agents, project, task_id)
        if found is not None:
            path = found[0]
            append_progress(
                path,
                f"⚖ 人工{'驳回' if action == 'reject' else '接受'}审查意见 "
                f"{issue_id}（{fingerprint}）"
                + (f"：{reason[:200]}" if reason else ""))
            rejected = [
                i for i in (updated.get("review_issues") or [])
                if str(i.get("disposition") or "") == "rejected"
            ]
            if rejected:
                lines = ["### 人工已驳回的审查意见", ""]
                for i in rejected:
                    loc = str(i.get("file") or "") + (
                        f":{i.get('line')}" if i.get("line") else "")
                    lines.append(
                        f"- [{i.get('severity') or '?'}] {loc or '（无文件）'} — "
                        f"{str(i.get('message') or '')[:500]}"
                        + (f"（理由：{str(i.get('disposition_reason') or '')[:300]}）"
                           if i.get("disposition_reason") else ""))
                upsert_task_section(path, "## 人工审查裁决", "\n".join(lines))
            else:
                remove_task_section(path, "## 人工审查裁决")

        issues = [i for i in (updated.get("review_issues") or [])
                  if isinstance(i, dict)]
        blocking = [
            i for i in issues
            if str(i.get("severity") or "") in ("blocker", "major")
            and not i.get("pre_existing")
            and i.get("verified", True)
            and str(i.get("disposition") or "") not in ("rejected", "withdrawn")
        ]
        rejected_count = sum(
            1 for i in issues
            if str(i.get("disposition") or "") == "rejected")
        return {
            "ok": True,
            "issue": issue,
            "blocking_remaining": len(blocking),
            "rejected": rejected_count,
            "all_blocking_rejected": bool(
                rejected_count and not blocking),
        }

    @staticmethod
    def _human_author(actor: str, actor_name: str = "") -> dict:
        """评论/审批里的人类作者：会话用户记「用户」，API Key 记哈希前缀。"""
        actor = str(actor or "")
        if actor.startswith("api_key:"):
            return {"type": "human", "id": actor, "name": f"API Key({actor[8:]})"}
        return {"type": "human", "id": actor or "user", "name": actor_name or "用户"}

    def _comment_target(self, project: str, task_id: str):
        """评论/审批端点的公共定位：返回 (agent, task_id, task_path, Task)。

        沿用 task_path 的 ID 合法性与路径越界校验；归档任务仍可 GET 回看评论，
        发表评论由调用方按状态拒绝（add_task_comment）。
        """
        agent = self.agents.get(project)
        if agent is None:
            raise ValueError(f"未知项目：{project}")
        _svc_task_path(self.agents, project, task_id)  # 仅做校验
        found = task_approval_mod.find_task(self.agents, project, task_id)
        if found is None:
            raise ValueError(f"任务不存在：{task_id}")
        path, task = found
        return agent, task_id, path, task

    def task_comments(self, params: dict) -> dict:
        """任务评论列表 + 可 @ 成员 + 在途 @ 状态（任务弹窗打开/轮询时拉取）。"""
        project = str(params.get("project") or "").strip()
        task_id = str(params.get("id") or "").strip()
        agent, task_id, _path, task = self._comment_target(project, task_id)
        comments = read_comments(agent.tasks_dir, task_id)
        runner = get_mention_runner()
        inflight = runner.inflight_for(project, task_id) if runner is not None else []
        approval = None
        if not task.error and task.status == task_approval_mod.STATUS_AWAITING_APPROVAL:
            approval = task_approval_mod.describe(agent.tasks_dir, task)
            approval["project"] = project
        return {
            "ok": True, "comments": comments,
            "members": mention_candidates(agent),
            "inflight": inflight,
            "approval": approval,
            "status": task.status,
            "requires_human_approval": task.requires_human_approval,
            "task_approval_cfg": {
                "enabled": self.config.task_approval.enabled,
                "timeout_minutes": self.config.task_approval.timeout_minutes,
                "timeout_action": self.config.task_approval.timeout_action,
            },
        }

    def add_task_comment(self, data: dict, *, actor: str = "",
                         actor_name: str = "") -> dict:
        """发表一条人类评论；含 @成员 时入队征求只读意见。

        未知成员整条拒绝（ValueError → 400），不静默丢弃。
        """
        project = str(data.get("project") or "").strip()
        task_id = str(data.get("id") or "").strip()
        body = str(data.get("body") or "").strip()
        if not body:
            raise ValueError("评论内容不能为空")
        if len(body) > MAX_BODY_CHARS:
            raise ValueError(f"评论过长（最多 {MAX_BODY_CHARS} 字符）")
        reply_to = str(data.get("reply_to") or "").strip()
        agent, task_id, path, task = self._comment_target(project, task_id)
        if path.parent.name == "done" or task.status in ("done", "cancelled"):
            # 与看板只读态一致：归档/终态任务只能回看，不能新发言（否则
            # append_comment 会把新评论写到活跃 sidecar，与归档文件脑裂）
            raise ValueError("已归档或已终态（done/cancelled）的任务只读回看，不能发表评论")
        mentions = parse_mentions(body, mention_candidates(agent))
        rec = append_comment(
            agent.tasks_dir, task_id,
            author=self._human_author(actor, actor_name), body=body,
            mentions=mentions, reply_to=reply_to)
        log.info("Web 评论 %s/%s（%d 字，@%d 人）", project, task_id, len(body), len(mentions))
        if mentions:
            runner = get_mention_runner()
            if runner is not None:
                runner.submit(project, task_id)
        return {"ok": True, "comment": rec, "queued": mentions}

    def project_chat(self, params: dict) -> dict:
        """项目群聊消息列表 + 可 @ 成员 + 最后一条摘要（群聊页拉取）。"""
        project = str(params.get("project") or "").strip()
        agent = self.agents.get(project)
        if agent is None:
            raise ValueError(f"未知项目：{project}")
        return {
            "ok": True,
            "messages": read_chat(agent.tasks_dir),
            "members": mention_candidates(agent),
            "last": chat_summary(agent.tasks_dir),
        }

    def project_chat_send(self, data: dict, *, actor: str = "",
                          actor_name: str = "") -> dict:
        """群聊发消息：解析 @ → 建任务 + 指派（业务实现在 project_chat）。"""
        return post_message(
            self.agents,
            str(data.get("project") or "").strip(),
            str(data.get("body") or "").strip(),
            author=self._human_author(actor, actor_name))

    def adopt_comments(self, data: dict) -> dict:
        """把评论采纳进任务正文「补充需求」节（task_service.adopt_comments）。

        评论区是讨论与依据、对执行器不可见；正文才是唯一真值。awaiting 任务
        采纳即编辑（凭证作废、写回 open、重新触发审批），状态在返回体里回传。"""
        return _svc_adopt_comments(self.agents, data)

    def task_approval_request(self, data: dict, *, actor: str = "",
                              actor_name: str = "") -> dict:
        """人工对 open 任务发起审批（挂起等人决定）。"""
        project = str(data.get("project") or "").strip()
        task_id = str(data.get("id") or "").strip()
        return task_approval_mod.request(
            self.agents, project, task_id, actor=actor, actor_name=actor_name)

    def task_approval_respond(self, data: dict, *, actor: str = "",
                              actor_name: str = "") -> dict:
        """同意/拒绝任务审批；意见必填；API Key 不允许代批（同风险审批规则）。"""
        if str(actor or "").startswith("api_key:"):
            raise ValueError("任务审批仅允许看板登录会话，API Key 不可代批")
        approved = data.get("approved")
        if not isinstance(approved, bool):
            raise ValueError("approved 必须是布尔值")
        project = str(data.get("project") or "").strip()
        ids_raw = data.get("ids")
        if ids_raw is None:
            ids_raw = [data.get("id")]
        if not isinstance(ids_raw, list) or not ids_raw:
            raise ValueError("缺少任务 id")
        ids = [str(x).strip() for x in ids_raw if str(x).strip()][:100]
        return task_approval_mod.respond(
            self.agents, project, ids, approved=approved,
            comment=str(data.get("comment") or ""), actor=actor, actor_name=actor_name)

    def mirror_test(self, data: dict) -> dict:
        """测速镜像源（可只测单类别），结果落边车并返回。

        HTTP 直连探测（绕过系统代理），全量约 20 个源并发测，最坏 ~15s——
        ThreadingHTTPServer 下不阻塞其它请求；前端按钮转 loading。
        """
        category = str((data or {}).get("category") or "").strip() or None
        if category and category not in CATEGORY_KEYS:
            raise ValueError(f"未知镜像类别：{category}（可用：{', '.join(CATEGORY_KEYS)}）")
        results = self.mirror_runtime.run_speedtest(category)
        ok = sum(1 for v in results.values() if v is not None)
        log.info("Web 镜像测速%s：%d/%d 可达",
                 f"（{category}）" if category else "", ok, len(results))
        return {"ok": True, "results": results,
                "speeds": self.mirror_runtime.load_speeds(),
                "message": f"测速完成：{ok}/{len(results)} 个源可达"}

    def mirror_apply(self, data: dict) -> dict:
        """把代理类（GOPROXY/pip/npm）最快源写进 env.vars（覆盖同名旧值）。"""
        fastest = self.mirror_runtime.apply_fastest()
        if not fastest:
            raise ValueError("没有可用的测速结果：请先点「测速」，成功后再应用最快源")
        merged = {**self.config.env.vars, **fastest}
        self.save_settings({"env": {"vars": merged}})
        log.info("Web 应用最快镜像源到 env.vars：%s", fastest)
        return {"ok": True, "applied": fastest,
                "message": "已写入 Agent 子进程环境变量："
                           + "，".join(f"{k}={v}" for k, v in fastest.items())}

    def replan_history(self, params: dict) -> dict:
        """ORC-01 计划快照与重规划历史（项目级只读 sidecar）。"""
        from orcsy.runtime.replanning import list_plans
        project = str(params.get("project") or "").strip()
        try:
            limit = int(params.get("limit") or 100)
        except (TypeError, ValueError):
            raise ValueError("limit 必须是整数") from None
        if project:
            agent = self.agents.get(project)
            if agent is None:
                raise ValueError(f"未知项目：{project}")
            plans = list_plans(agent.tasks_dir, limit=limit)
        else:
            plans = []
            for name, agent in self.agents.items():
                for item in list_plans(agent.tasks_dir, limit=limit):
                    plans.append({"project": name, **item})
            plans.sort(key=lambda x: (x.get("created_at") or ""), reverse=True)
            plans = plans[:max(1, min(limit, 500))]
        return {"ok": True, "project": project, "plans": plans}

    def metrics(self, params: dict) -> dict:
        """OBS-01 成本/质量/返工闭环指标；?project= 过滤，?compare=1 对比上一窗口。"""
        from orcsy.runtime.metrics import compare_metrics, compute_metrics

        try:
            days = int(params.get("days") or 14)
        except (TypeError, ValueError):
            raise ValueError("days 必须是整数") from None
        if not 1 <= days <= 180:
            raise ValueError("days 应为 1~180")
        want = str(params.get("project") or "").strip()
        projects = [
            (p.name, Path(p.path) / p.tasks_dir)
            for p in self.config.projects
            if (not want or p.name == want)
        ]
        if want and not projects:
            raise ValueError(f"未知项目：{want}")
        compare = str(params.get("compare") or "") in ("1", "true", "yes")
        runs_map = {}
        try:
            store = get_run_store()
            for name, _ in projects:
                runs = store.list_runs(project=name, limit=500)
                for run in runs:
                    try:
                        run["review_issues"] = store.review_issue_stats(
                            name, str(run.get("run_id") or ""))
                    except Exception:  # noqa: BLE001 — 统计旁路
                        pass
                runs_map[name] = runs
        except Exception:  # noqa: BLE001 — 台账不可用不影响用量指标
            runs_map = {}
        try:
            usage = get_usage_store().entries(days=days * 2 if compare else days)
        except Exception:  # noqa: BLE001
            usage = []
        budget = self.config.budget
        # 汇率取当前生效值（自动获取或手动）：指标与预算闸门口径一致
        rate = effective_usd_to_cny(budget)
        current = compute_metrics(projects, days=days, prices=budget.prices,
                                  usd_to_cny=rate,
                                  usage_entries=usage, runs_by_project=runs_map)
        if compare:
            previous = compute_metrics(projects, days=days,
                                       prices=budget.prices,
                                       usd_to_cny=rate,
                                       usage_entries=usage, runs_by_project=runs_map,
                                       previous=True)
            current["comparison"] = compare_metrics(current, previous)
        return {"ok": True, "metrics": current}

    def _eval_target(self, project_name: str,
                     manifest_rel: str = "") -> tuple[ProjectConfig, Path]:
        name = str(project_name or "").strip()
        project = next((p for p in self.config.projects if p.name == name), None)
        if project is None:
            raise ValueError(f"未知项目：{name}")
        rel = str(manifest_rel or "eval.yaml").strip()
        if not rel:
            rel = "eval.yaml"
        path = (project.path / rel).resolve()
        root = project.path.resolve()
        if path != root and root not in path.parents:
            raise ValueError("评测清单必须位于项目目录内")
        if path.suffix.lower() not in (".yaml", ".yml") or not path.is_file():
            raise ValueError(f"评测清单不存在或不是 YAML：{rel}")
        return project, path

    def eval_preview(self, params: dict) -> dict:
        from orcsy.runtime.evaluation import load_manifest
        project, path = self._eval_target(
            str(params.get("project") or ""), str(params.get("path") or ""))
        manifest = load_manifest(path)
        blind = sum(1 for t in manifest.tasks if t.split == "blind")
        heldout = sum(1 for t in manifest.tasks if t.split == "heldout")
        return {"ok": True, "manifest": {
            "name": manifest.name, "version": manifest.version,
            "baseline": manifest.baseline, "project": manifest.project,
            "tasks": len(manifest.tasks), "blind": blind, "heldout": heldout,
            "path": str(path.relative_to(project.path.resolve())),
        }}

    def eval_run(self, data: dict) -> dict:
        project, path = self._eval_target(
            str(data.get("project") or ""), str(data.get("path") or ""))
        job_id = f"eval-{int(time.time() * 1000)}-{secrets.token_hex(3)}"
        job = {"id": job_id, "status": "running", "project": project.name,
               "manifest": str(path.relative_to(project.path.resolve())),
               "started_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        with self._eval_lock:
            self._eval_jobs[job_id] = job
            # 只保留最近 20 个作业，避免长时间运行内存膨胀
            if len(self._eval_jobs) > 20:
                for old in sorted(self._eval_jobs, key=lambda k: self._eval_jobs[k].get(
                        "started_at", ""))[:len(self._eval_jobs) - 20]:
                    self._eval_jobs.pop(old, None)
        threading.Thread(target=self._eval_worker,
                         args=(job_id, project, path), daemon=True).start()
        return {"ok": True, "job": dict(job)}

    def _eval_worker(self, job_id: str, project: ProjectConfig,
                     manifest_path: Path) -> None:
        from orcsy.runtime.evaluation import build_report, load_manifest
        try:
            manifest = load_manifest(manifest_path)
            report = build_report(
                manifest, project=project.path, manifest_path=manifest_path,
                allowed_commands=resolve_commands(self.config.commands, project))
            with self._eval_lock:
                job = self._eval_jobs.get(job_id)
                if job is not None:
                    job.update(status="done", report=report,
                               _manifest=manifest, _manifest_path=manifest_path,
                               finished_at=time.strftime("%Y-%m-%d %H:%M:%S"))
        except Exception as e:  # noqa: BLE001 — 作业失败回传，不拖垮服务
            log.warning("评测作业 %s 失败：%s", job_id, e)
            with self._eval_lock:
                job = self._eval_jobs.get(job_id)
                if job is not None:
                    job.update(status="error", error=str(e),
                               finished_at=time.strftime("%Y-%m-%d %H:%M:%S"))

    def eval_job(self, params: dict) -> dict:
        job_id = str(params.get("id") or "").strip()
        with self._eval_lock:
            job = self._eval_jobs.get(job_id)
            if job is None:
                raise ValueError("评测作业不存在（可能已重启）")
            return {"ok": True, "job": {
                k: v for k, v in job.items() if not k.startswith("_")}}

    def eval_export(self, params: dict) -> tuple[bytes, str, str]:
        """导出评测工件包（zip）：报告/清单/schema/策略/提示词/轨迹/校验和。"""
        from orcsy.runtime.evaluation import export_bundle
        job_id = str(params.get("id") or "").strip()
        with self._eval_lock:
            job = self._eval_jobs.get(job_id)
            if job is None or job.get("status") != "done":
                raise ValueError("评测作业不存在或尚未完成")
            report = job.get("report")
            manifest = job.get("_manifest")
            project_name = str(job.get("project") or "")
        if not isinstance(report, dict) or manifest is None:
            raise ValueError("评测作业缺少报告/清单，无法导出")
        with tempfile.TemporaryDirectory(prefix="orcsy-eval-") as td:
            out = Path(td) / "bundle"
            export_bundle(report, manifest, out, config=self.config,
                          project_name=project_name)
            archive = shutil.make_archive(str(Path(td) / f"{job_id}"), "zip",
                                          root_dir=str(out))
            data = Path(archive).read_bytes()
        return data, "application/zip", f"{job_id}.zip"
