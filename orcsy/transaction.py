"""任务级事务沙盒（SEC-01 MVP）：worktree 文件回滚 + 临时服务记录。

边界（首版）：
- 仅对启用每任务 Git worktree 的代码任务生效；主工作区/非 git 项目不事务化；
- 只回滚 worktree 内的文件改动（git reset --hard 基线 + clean 未跟踪文件）；
- 临时服务由既有 DebugSession/DevServerManager 在任务结束时关闭，本模块只
  记录本次启动的服务数量/端口，供审计与回滚结果展示；
- 数据库、外部 API、宿主机全局临时文件、任意命令在系统其他目录的副作用
  不在回滚范围内，文档与看板必须明确说明。
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path

from .git_ops import Git, GitError
from .logging_setup import get_logger

log = get_logger("transaction")

VALID_ROLLBACK_ON = ("cancelled", "execution_error", "security_violation")


@dataclass
class TransactionResult:
    """一次事务的收口结果。status: committed / rolled_back / rollback_failed / skipped。"""

    transaction_id: str
    status: str
    reason: str = ""
    base_commit: str = ""
    head_after: str = ""
    restored_files: int = 0
    removed_files: int = 0
    services_stopped: int = 0
    error: str = ""
    duration_ms: int = 0

    def to_dict(self) -> dict:
        return {
            "transaction_id": self.transaction_id,
            "status": self.status,
            "reason": self.reason,
            "base_commit": self.base_commit,
            "head_after": self.head_after,
            "restored_files": self.restored_files,
            "removed_files": self.removed_files,
            "services_stopped": self.services_stopped,
            "error": self.error,
            "duration_ms": self.duration_ms,
        }


@dataclass
class TaskTransaction:
    """一个任务 run 的事务句柄（只在 worktree 内工作）。"""

    work_root: Path
    base_commit: str
    run_id: str = ""
    transaction_id: str = ""
    mode: str = "worktree"
    started: float = field(default_factory=time.monotonic)
    services: list[dict] = field(default_factory=list)
    _finished: bool = False

    @classmethod
    def start(cls, work_root: Path, *, run_id: str = "",
              mode: str = "worktree") -> "TaskTransaction | None":
        """在 worktree 当前 HEAD 上开启事务；无提交/非 git 时返回 None。"""
        root = Path(work_root).resolve()
        try:
            base = Git(root).run("rev-parse", "HEAD").strip()
        except GitError:
            return None
        if not base:
            return None
        return cls(
            work_root=root,
            base_commit=base,
            run_id=str(run_id or ""),
            transaction_id=f"tx-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}",
            mode=mode,
        )

    # ---- 运行期记录 ----

    def note_services(self, services: list[dict] | None) -> None:
        """记录本次任务启动的临时服务（name/port/pid），供审计和回滚计数。"""
        self.services = [dict(s) for s in (services or [])]

    # ---- 收口 ----

    def commit(self) -> TransactionResult:
        """任务成功/保留成果：不做文件回滚，只收口记录。"""
        if self._finished:
            return self._result("committed", "")
        self._finished = True
        return self._result("committed", "")

    def rollback(self, reason: str) -> TransactionResult:
        """回滚 worktree 到事务基线；失败时保留现场并明确标记。"""
        if self._finished:
            return self._result("rolled_back", reason)
        self._finished = True
        git = Git(self.work_root)
        restored = removed = 0
        try:
            status = git.run("status", "--porcelain", "--untracked-files=all")
            for line in status.splitlines():
                if not line.strip():
                    continue
                if line.startswith("??"):
                    removed += 1
                else:
                    restored += 1
            git.run("reset", "--hard", self.base_commit)
            # 任务队列/指引目录不属于代码成果，即使未被 .gitignore 覆盖也保留
            git.run("clean", "-fd", "-e", "tasks/", "-e", "AGENT.md")
            head = git.run("rev-parse", "HEAD").strip()
            if head != self.base_commit:
                raise GitError(f"回滚后 HEAD 不一致：{head} != {self.base_commit}")
            result = self._result("rolled_back", reason)
            result.restored_files = restored
            result.removed_files = removed
            result.head_after = head
            result.services_stopped = len(self.services)
            log.info("事务 %s 已回滚：%s（恢复 %d / 删除 %d / 服务 %d）",
                     self.transaction_id, reason, restored, removed,
                     len(self.services))
            return result
        except (GitError, OSError) as e:
            result = self._result("rollback_failed", reason)
            result.error = str(e)
            result.head_after = self._safe_head(git)
            result.restored_files = restored
            result.removed_files = removed
            result.services_stopped = len(self.services)
            log.warning("事务 %s 回滚失败（保留现场）：%s", self.transaction_id, e)
            return result

    def _safe_head(self, git: Git) -> str:
        try:
            return git.run("rev-parse", "HEAD").strip()
        except GitError:
            return ""

    def _result(self, status: str, reason: str) -> TransactionResult:
        return TransactionResult(
            transaction_id=self.transaction_id,
            status=status,
            reason=str(reason or ""),
            base_commit=self.base_commit,
            head_after=self._safe_head(Git(self.work_root)),
            duration_ms=int((time.monotonic() - self.started) * 1000),
        )


__all__ = ["TaskTransaction", "TransactionResult", "VALID_ROLLBACK_ON"]
