"""Candidate patch ledger and single-writer merge coordinator (ORC-02).

并行任务仍然各自在独立 worktree/分支上产出 WIP 提交；本模块把每次产出登记为
**候选补丁（candidate）**，所有对共享集成/主分支的写入都必须经过同一个
``MergeCoordinator``（由 ProjectAgent 持有共享锁并注入各成员执行器）：

- 候选记录持久化在 ``<tasks_dir>/.candidates/<task_id>.json``（来源、基准/HEAD
  SHA、改动文件、角色、run_id、并行批次、决策历史）；
- 每次合入前核对候选来源（task_id / branch / head 是否一致），不一致直接拒绝；
- 合入/冲突/阻断/异常决策写入候选自身及全局协调步骤账本
  ``<tasks_dir>/.candidates/decisions.jsonl``，每条带递增 coordinator_step、时间与原因；
- 共享锁保证同一时刻只有一个写者触碰共享分支（worktree setup 与 merge 共用同一把锁）。
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

CANDIDATE_VERSION = 1
CANDIDATE_DIR_NAME = ".candidates"
MAX_FILES = 200
MAX_DECISIONS = 20

_ID_RE = re.compile(r"^[\w][\w\-. ]{0,80}$")
_LOCKS_GUARD = threading.Lock()
_LOCKS: dict[str, threading.Lock] = {}


def _now_iso() -> str:
    return _dt.datetime.now(_dt.UTC).replace(microsecond=0).isoformat()


def candidate_dir(tasks_dir: Path | str) -> Path:
    return Path(tasks_dir) / CANDIDATE_DIR_NAME


def candidate_path(tasks_dir: Path | str, task_id: str) -> Path:
    tid = str(task_id or "").strip()
    if tid in (".", "..") or not _ID_RE.match(tid):
        raise ValueError(f"invalid task id for candidate: {task_id!r}")
    return candidate_dir(tasks_dir) / f"{tid}.json"


def _lock_for(path: Path) -> threading.Lock:
    key = os.path.abspath(str(path)).lower()
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=False, indent=2)
    last_exc: OSError | None = None
    for attempt in range(5):
        tmp = path.with_name(
            f"{path.name}.{os.getpid()}.{threading.get_ident()}.{attempt}.tmp")
        try:
            tmp.write_text(raw, encoding="utf-8")
            os.replace(tmp, path)
            return
        except PermissionError as exc:
            last_exc = exc
            if attempt < 4:
                time.sleep(0.02 * (attempt + 1))
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
    if last_exc is not None:
        raise last_exc


def _clip_list(values: Any, limit: int = MAX_FILES) -> list[str]:
    if not isinstance(values, (list, tuple)):
        return []
    out: list[str] = []
    for v in values:
        s = str(v or "").strip()
        if s and s not in out:
            out.append(s[:300])
        if len(out) >= limit:
            break
    return out


def load_candidate(tasks_dir: Path | str, task_id: str) -> dict[str, Any] | None:
    try:
        path = candidate_path(tasks_dir, task_id)
    except ValueError:
        return None
    if not path.is_file():
        return None
    try:
        with _lock_for(path):
            raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def register_candidate(
    tasks_dir: Path | str,
    task_id: str,
    *,
    branch: str,
    base_branch: str = "",
    base_sha: str = "",
    head_sha: str = "",
    files: list[str] | None = None,
    role: str = "",
    agent_name: str = "",
    run_id: str = "",
    parallel_group: str = "",
    source: str = "worktree",
) -> dict[str, Any]:
    """登记/更新候选补丁（同 task 再次提交会更新 head/基准并保留历史决策）。"""
    tid = str(task_id or "").strip()
    path = candidate_path(tasks_dir, tid)
    now = _now_iso()
    with _lock_for(path):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        exists = isinstance(raw, dict)
        cand: dict[str, Any] = dict(raw) if exists else {
            "version": CANDIDATE_VERSION,
            "candidate_id": tid,
            "task_id": tid,
            "revision": 0,
            "created_at": now,
            "updated_at": now,
            "status": "pending",
            "decisions": [],
        }
        if not isinstance(cand.get("decisions"), list):
            cand["decisions"] = []
        old = dict(cand)
        cand["branch"] = str(branch or "")
        cand["base_branch"] = str(base_branch or "")
        cand["base_sha"] = str(base_sha or "")
        cand["head_sha"] = str(head_sha or "")
        if files is not None:
            cand["files"] = _clip_list(files)
        elif "files" not in cand:
            cand["files"] = []
        cand["file_count"] = len(cand.get("files") or [])
        cand["role"] = str(role or "")
        cand["agent_name"] = str(agent_name or "")
        cand["run_id"] = str(run_id or "")
        cand["parallel_group"] = str(parallel_group or "")
        cand["source"] = str(source or "worktree")
        tracked = ("branch", "base_branch", "base_sha", "head_sha", "files",
                   "role", "agent_name", "run_id", "parallel_group", "source")
        changed = not exists or any(cand.get(k) != old.get(k) for k in tracked)
        if not changed:
            return cand
        cand["revision"] = int(old.get("revision") or 0) + 1
        cand["updated_at"] = now
        # 新提交/新候选回到 pending，等待协调器决策
        cand["status"] = "pending"
        _atomic_write_json(path, cand)
        return cand


def _next_step(tasks_dir: Path | str) -> int:
    cdir = candidate_dir(tasks_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    counter = cdir / ".coord_step"
    lock = _lock_for(counter)
    with lock:
        try:
            n = int((counter.read_text(encoding="utf-8") or "0").strip() or "0")
        except (OSError, ValueError):
            n = 0
        n += 1
        tmp = counter.with_name(f"{counter.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(str(n), encoding="utf-8")
            os.replace(tmp, counter)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        return n


def record_decision(
    tasks_dir: Path | str,
    task_id: str,
    *,
    decision: str,
    target: str = "",
    target_head: str = "",
    reason: str = "",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """记录一次协调器合并决策（候选本地 + 全局 decisions.jsonl）。"""
    tid = str(task_id or "").strip()
    now = _now_iso()
    step = _next_step(tasks_dir)
    dec = {
        "step": step,
        "at": now,
        "decision": str(decision or ""),
        "target": str(target or ""),
        "target_head": str(target_head or ""),
        "reason": str(reason or "")[:400],
    }
    if details:
        dec["details"] = dict(details)
    # 先追加全局账本（协调顺序可追溯）
    ledger = candidate_dir(tasks_dir) / "decisions.jsonl"
    line = json.dumps({"coordinator_step": step, "candidate_id": tid,
                       "task_id": tid, **dec}, ensure_ascii=False)
    with _lock_for(ledger):
        try:
            ledger.parent.mkdir(parents=True, exist_ok=True)
            with open(ledger, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
    try:
        path = candidate_path(tasks_dir, tid)
    except ValueError:
        return {"coordinator_step": step, **dec}
    with _lock_for(path):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        if not isinstance(raw, dict):
            raw = {
                "version": CANDIDATE_VERSION, "candidate_id": tid,
                "task_id": tid, "revision": 0, "created_at": now,
                "updated_at": now, "status": "pending", "decisions": [],
            }
        raw["updated_at"] = now
        raw["revision"] = int(raw.get("revision") or 0) + 1
        raw["status"] = str(decision or "unknown")
        dec["coordinator_step"] = step
        decisions = raw.get("decisions")
        if not isinstance(decisions, list):
            decisions = []
        decisions.append(dec)
        raw["decisions"] = decisions[-MAX_DECISIONS:]
        _atomic_write_json(path, raw)
    return {"coordinator_step": step, **dec}


class MergeCoordinator:
    """Single-writer coordinator for shared branch merges.

    同一 ProjectAgent 的所有成员执行器共享同一实例（或共享同一把锁）；任何
    对 stage/main 分支的写入都在 ``execute`` 中串行执行，并先核验候选来源。
    """

    def __init__(self, tasks_dir: Path | str, lock: object | None = None) -> None:
        self.tasks_dir = Path(tasks_dir)
        self.lock = lock if lock is not None else threading.Lock()

    def execute(
        self,
        task: Any,
        result: Any,
        branch: str,
        *,
        target_branch: str,
        apply_fn: Callable[[], bool | None],
        role: str = "",
        agent_name: str = "",
        event_sink: Callable[..., Any] | None = None,
    ) -> bool | None:
        """串行执行候选合入；返回与 apply_fn 相同的 True/False/None。"""
        task_id = str(getattr(task, "id", "") or "")

        def emit(kind: str, **data: Any) -> None:
            if event_sink is None:
                return
            try:
                event_sink(kind, **data)
            except Exception:  # noqa: BLE001 — 事件旁路
                pass

        with self.lock:
            candidate = load_candidate(self.tasks_dir, task_id)
            if candidate is None:
                candidate = register_candidate(
                    self.tasks_dir, task_id, branch=branch,
                    base_branch=target_branch,
                    base_sha="",
                    head_sha=str(getattr(result, "wip_commit", "") or ""),
                    role=role, agent_name=agent_name,
                    run_id=str(getattr(result, "run_id", "") or ""),
                    source="coordinator_fallback")
                emit("candidate_created", candidate_id=task_id,
                     branch=branch, source="coordinator_fallback")

            mismatch = ""
            if str(candidate.get("task_id") or "") != task_id:
                mismatch = "candidate_task_mismatch"
            elif str(candidate.get("branch") or "") != str(branch):
                mismatch = "candidate_branch_mismatch"
            else:
                cand_head = str(candidate.get("head_sha") or "")
                wip = str(getattr(result, "wip_commit", "") or "")
                if cand_head and wip:
                    short = len(wip)
                    if not (cand_head.startswith(wip)
                            or wip.startswith(cand_head[:short])):
                        mismatch = "candidate_head_mismatch"
            if mismatch:
                rec = record_decision(
                    self.tasks_dir, task_id, decision="rejected",
                    target=target_branch, reason=mismatch,
                    details={"branch": branch,
                             "candidate_branch": candidate.get("branch"),
                             "candidate_head": candidate.get("head_sha"),
                             "wip_commit": getattr(result, "wip_commit", "")})
                emit("merge_decision", candidate_id=task_id,
                     decision="rejected", reason=mismatch,
                     target=target_branch, coordinator_step=rec["coordinator_step"])
                result.block_reason = "candidate_mismatch"
                result.notes = (result.notes + "\n" if getattr(result, "notes", "") else "") + (
                    f"candidate provenance check failed: {mismatch}")
                return None

            target_head = ""
            try:
                head_getter = getattr(self, "_target_head", None)
                if callable(head_getter):
                    target_head = str(head_getter(target_branch) or "")
            except Exception:  # noqa: BLE001 — head 信息仅审计
                target_head = ""
            try:
                outcome = apply_fn()
            except Exception as exc:  # noqa: BLE001 — 记录异常决策后原样上抛
                rec = record_decision(
                    self.tasks_dir, task_id, decision="error",
                    target=target_branch, target_head=target_head,
                    reason=f"{type(exc).__name__}: {exc}",
                    details={"branch": branch})
                emit("merge_decision", candidate_id=task_id,
                     decision="error", reason=f"{type(exc).__name__}: {exc}",
                     target=target_branch, coordinator_step=rec["coordinator_step"])
                raise

            if outcome is True:
                decision = "merged"
            elif outcome is False:
                decision = "conflict"
            else:
                decision = "blocked"
            reason = ""
            if decision != "merged":
                reason = (str(getattr(result, "block_reason", "") or "")
                          or str(getattr(result, "notes", "") or "")[:300])
            rec = record_decision(
                self.tasks_dir, task_id, decision=decision,
                target=target_branch, target_head=target_head,
                reason=reason,
                details={"branch": branch,
                         "wip_commit": getattr(result, "wip_commit", "")})
            emit("merge_decision", candidate_id=task_id, decision=decision,
                 target=target_branch, reason=reason,
                 coordinator_step=rec["coordinator_step"])
            return outcome


__all__ = [
    "CANDIDATE_DIR_NAME", "CANDIDATE_VERSION", "MergeCoordinator",
    "candidate_dir", "candidate_path", "load_candidate",
    "record_decision", "register_candidate",
]
