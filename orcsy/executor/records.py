"""records 领域 TaskExecutor mixin（从 executor.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

import json
from pathlib import (
    Path,
)
from typing import Any

from orcsy.executor.types import TaskResult, _ExecutorBase
from orcsy.git.ops import Git, GitError
from orcsy.tasks.model import Task, append_progress


class ExecutorRecordsMixin(_ExecutorBase):
    """TaskExecutor 的 records 领域方法集；由 executor.TaskExecutor 继承组合。"""

    def _rec(self):
        return getattr(self, "_run_recorder", None)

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
            from orcsy.runtime.candidates import register_candidate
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

    def _record_gate_artifact(self, kind: str, gate: Any) -> None:
        """CI / 质量门结果入台账（ci.json / quality.json + 事件）；旁路。"""
        rec = self._rec()
        if rec is None or gate is None:
            return
        try:
            from orcsy.runlog import redact_text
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

    def _record_ci_artifact(self, ci: Any) -> None:
        self._record_gate_artifact("ci", ci)

    def _record_quality_artifact(self, quality: Any) -> None:
        self._record_gate_artifact("quality", quality)

    def _record_security_artifact(self, security: Any) -> None:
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

    def _record_review_artifact(self, review: Any,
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

    def _record_merge_event(self, merged: bool, review: Any = None) -> None:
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
