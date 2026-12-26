"""任务级事务沙盒（SEC-01）：worktree 文件回滚 + 进程/端口台账。

边界：
- 仅对启用每任务 Git worktree 的代码任务生效；主工作区/非 git 项目不事务化；
- 回滚 worktree 内文件改动（git reset --hard 基线 + clean 未跟踪文件），并终止
  本任务记录的后台进程、校验端口释放；
- 进程/端口台账为 best effort：POSIX 按进程组，Windows 按根进程树；数据库、
  外部 API、宿主机其他目录副作用不在回滚范围内；
- 强隔离仍由 Runner 容器或 exec_sandbox.command_prefix 提供，本模块只记录并
  展示隔离级别，不是 OS 沙箱。
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from orcsy.git.ops import Git, GitError
from orcsy.runtime.logging_setup import get_logger
from orcsy.security.process_guard import cleanup_records, isolation_level, make_record, record_alive

log = get_logger("transaction")

VALID_ROLLBACK_ON = ("cancelled", "execution_error", "security_violation")
MAX_PROCESS_RECORDS = 100
MAX_PORTS = 50


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass
class TransactionResult:
    """一次事务的收口结果。status: running / committed / rolled_back / rollback_failed / skipped。"""

    transaction_id: str
    status: str
    reason: str = ""
    base_commit: str = ""
    head_after: str = ""
    restored_files: int = 0
    removed_files: int = 0
    services_stopped: int = 0
    processes_killed: int = 0
    ports_released: int = 0
    error: str = ""
    duration_ms: int = 0
    # 定位/审计元数据（旧记录缺失时给默认值）
    project: str = ""
    task_id: str = ""
    run_id: str = ""
    work_root: str = ""
    branch: str = ""
    isolation: str = ""
    started_at: str = ""
    finished_at: str = ""
    processes: list[dict] = field(default_factory=list)
    ports: list[int] = field(default_factory=list)
    rollbackable: bool = False
    runner_used: bool = False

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
            "processes_killed": self.processes_killed,
            "ports_released": self.ports_released,
            "error": self.error,
            "duration_ms": self.duration_ms,
            "project": self.project,
            "task_id": self.task_id,
            "run_id": self.run_id,
            "work_root": self.work_root,
            "branch": self.branch,
            "isolation": self.isolation,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "processes": list(self.processes),
            "ports": list(self.ports),
            "rollbackable": self.rollbackable,
            "runner_used": self.runner_used,
        }


@dataclass
class TaskTransaction:
    """一个任务 run 的事务句柄（只在 worktree 内回滚文件 + 清理任务资源）。"""

    work_root: Path
    base_commit: str
    run_id: str = ""
    transaction_id: str = ""
    mode: str = "worktree"
    project: str = ""
    task_id: str = ""
    branch: str = ""
    isolation: str = ""
    started: float = field(default_factory=time.monotonic)
    started_at: str = field(default_factory=_now_iso)
    services: list[dict] = field(default_factory=list)
    processes: list[dict] = field(default_factory=list)
    ports: set[int] = field(default_factory=set)
    runner_used: bool = False
    _finished: bool = False

    @classmethod
    def start(cls, work_root: Path, *, run_id: str = "",
              mode: str = "worktree", project: str = "", task_id: str = "",
              branch: str = "", isolation: str = "") -> TaskTransaction | None:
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
            project=str(project or ""),
            task_id=str(task_id or ""),
            branch=str(branch or ""),
            isolation=str(isolation or isolation_level()),
        )

    @classmethod
    def from_record(cls, record: dict, *, work_root: Path,
                    project: str = "", task_id: str = "",
                    branch: str = "") -> TaskTransaction | None:
        """从 transaction.json 的持久化记录重建句柄（人工回滚用）。"""
        if not isinstance(record, dict):
            return None
        base = str(record.get("base_commit") or "").strip()
        if not base:
            return None
        tx = cls(
            work_root=Path(work_root).resolve(),
            base_commit=base,
            run_id=str(record.get("run_id") or ""),
            transaction_id=str(record.get("transaction_id") or ""),
            mode=str(record.get("mode") or "worktree"),
            project=str(record.get("project") or project or ""),
            task_id=str(record.get("task_id") or task_id or ""),
            branch=str(record.get("branch") or branch or ""),
            isolation=str(record.get("isolation") or ""),
        )
        tx.processes = [dict(r) for r in (record.get("processes") or [])
                        if isinstance(r, dict)][:MAX_PROCESS_RECORDS]
        tx.runner_used = bool(record.get("runner_used"))
        for port in record.get("ports") or []:
            try:
                tx.ports.add(int(port))
            except (TypeError, ValueError):
                continue
        return tx

    # ---- 运行期记录 ----

    def note_services(self, services: list[dict] | None) -> None:
        """记录本次任务启动的临时服务（name/port/pid），合并进进程/端口台账。"""
        self.services = [dict(s) for s in (services or [])]
        for service in self.services:
            pid = int(service.get("pid") or 0)
            if pid:
                self.note_process(pid, kind="service")
            port = int(service.get("port") or 0)
            if port:
                self.note_ports([port])

    def note_process(self, pid: int, *, kind: str = "command",
                     pgid: int | None = None, cmd0: str = "") -> dict | None:
        """登记一个任务启动的进程/进程组；重复与已退出进程自动忽略。"""
        record = make_record(pid, kind=kind, pgid=pgid, cmd0=cmd0)
        if record is None:
            return None
        key = (record["pid"], record.get("start_id") or "")
        for existing in self.processes:
            if (int(existing.get("pid") or 0), str(existing.get("start_id") or "")) == key:
                return existing
        if len(self.processes) < MAX_PROCESS_RECORDS:
            self.processes.append(record)
        return record

    def note_ports(self, ports: list[int] | set[int] | None) -> None:
        for port in ports or []:
            try:
                value = int(port)
            except (TypeError, ValueError):
                continue
            if value > 0 and len(self.ports) < MAX_PORTS:
                self.ports.add(value)

    def prune_dead_processes(self) -> None:
        """命令结束/服务停止后剔除已退出记录，避免把正常结束算成回滚成果。"""
        self.processes = [r for r in self.processes if record_alive(r)]

    def to_record(self, status: str) -> dict:
        """当前态快照（初始化时写 status=running 的 transaction.json）。"""
        return TransactionResult(
            transaction_id=self.transaction_id,
            status=status,
            base_commit=self.base_commit,
            project=self.project,
            task_id=self.task_id,
            run_id=self.run_id,
            work_root=str(self.work_root),
            branch=self.branch,
            isolation=self.isolation,
            started_at=self.started_at,
            processes=list(self.processes),
            ports=sorted(self.ports),
            rollbackable=status in ("running", "committed", "rollback_failed"),
            runner_used=self.runner_used,
        ).to_dict()

    # ---- 收口 ----

    def commit(self) -> TransactionResult:
        """任务成功/保留成果：不还原文件，但清理本次任务遗留进程/端口。"""
        if self._finished:
            return self._result("committed", "")
        self._finished = True
        resource = self._cleanup_resources()
        result = self._result("committed", "")
        result.processes_killed = resource["killed"]
        result.ports_released = resource["ports_released"]
        result.services_stopped = len(self.services)
        return result

    def rollback(self, reason: str) -> TransactionResult:
        """先清理任务资源，再回滚 worktree 到事务基线；失败时保留现场。"""
        if self._finished:
            return self._result("rolled_back", reason)
        self._finished = True
        resource = self._cleanup_resources()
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
            result.processes_killed = resource["killed"]
            result.ports_released = resource["ports_released"]
            log.info("事务 %s 已回滚：%s（恢复 %d / 删除 %d / 进程 %d / 端口 %d）",
                     self.transaction_id, reason, restored, removed,
                     resource["killed"], resource["ports_released"])
            return result
        except (GitError, OSError) as e:
            result = self._result("rollback_failed", reason)
            result.error = str(e)
            result.head_after = self._safe_head(git)
            result.restored_files = restored
            result.removed_files = removed
            result.services_stopped = len(self.services)
            result.processes_killed = resource["killed"]
            result.ports_released = resource["ports_released"]
            log.warning("事务 %s 回滚失败（保留现场）：%s", self.transaction_id, e)
            return result

    def _cleanup_resources(self) -> dict:
        """终止台账中的进程/端口，并合并 Runner 事务清理结果。"""
        local = cleanup_records(self.processes, sorted(self.ports))
        killed = int(local.get("killed") or 0)
        released = int(local.get("ports_released") or 0)
        try:
            from orcsy.runtime.runner import get_runner

            runner = get_runner()
            if runner is not None and self.transaction_id and self.runner_used:
                snapshot = runner.snapshot_transaction(self.transaction_id)
                if isinstance(snapshot, dict):
                    self.note_ports(snapshot.get("ports") or [])
                remote = runner.cleanup_transaction(self.transaction_id)
                if isinstance(remote, dict):
                    killed += int(remote.get("killed") or 0)
                    released += int(remote.get("ports_released") or 0)
        except Exception:  # noqa: BLE001 — Runner 清理失败不影响文件回滚
            log.debug("Runner 事务清理失败（忽略）", exc_info=True)
        return {"killed": killed, "ports_released": released}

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
            project=self.project,
            task_id=self.task_id,
            run_id=self.run_id,
            work_root=str(self.work_root),
            branch=self.branch,
            isolation=self.isolation,
            started_at=self.started_at,
            finished_at=_now_iso(),
            processes=list(self.processes),
            ports=sorted(self.ports),
            rollbackable=status in ("committed", "rollback_failed"),
            runner_used=self.runner_used,
        )


__all__ = ["TaskTransaction", "TransactionResult", "VALID_ROLLBACK_ON"]
