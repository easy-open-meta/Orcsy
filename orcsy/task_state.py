"""Externalized per-task progress state (CTX-03).

任务进度不再只堆在任务 Markdown 正文里，而是同时落一份结构化 JSON sidecar：
- 版本号 + revision + 创建/更新时间（每轮工具调用或阶段变化都会推进 revision）；
- phase / summary / last_progress / completed / remaining / resume 标记；
- 最近 N 条 checkpoints（有界，避免长任务把文件撑大）；
- 原子写（临时文件 + os.replace），进程级锁串行化并发写。

文件位置：``<tasks_dir>/.state/<task_id>.json``。任务正文里的「## 执行进度」
与 RunLog 保持兼容；Agent 可按需通过 ``read_task_state`` 读取摘要，而不必把
全部历史重复塞进上下文。
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

STATE_VERSION = 1
STATE_DIR_NAME = ".state"
MAX_CHECKPOINTS = 20
MAX_SUMMARY_CHARS = 500
MAX_PROGRESS_CHARS = 240
MAX_LIST_ITEMS = 20
MAX_LIST_ITEM_CHARS = 120

_LOCKS_GUARD = threading.Lock()
_LOCKS: dict[str, threading.Lock] = {}

_PHASE_BY_TOOL = {
    "list_dir": "exploring",
    "find_files": "exploring",
    "read_file": "exploring",
    "grep": "exploring",
    "read_skill": "exploring",
    "read_knowledge": "exploring",
    "code_map": "exploring",
    "delegate_explore": "exploring",
    "write_file": "editing",
    "edit_file": "editing",
    "multi_edit": "editing",
    "delete_file": "editing",
    "move_file": "editing",
    "update_architecture": "editing",
    "update_project_notes": "editing",
    "run_command": "testing",
    "dev_server_start": "debugging",
    "dev_server_logs": "debugging",
    "dev_server_stop": "debugging",
    "http_request": "debugging",
    "browser_navigate": "debugging",
    "browser_snapshot": "debugging",
    "browser_click": "debugging",
    "browser_type": "debugging",
    "browser_wait": "debugging",
    "browser_screenshot": "debugging",
    "browser_console": "debugging",
    "browser_network": "debugging",
    "browser_eval": "debugging",
    "browser_close": "debugging",
    "create_tasks": "planning",
    "reassign_task": "planning",
    "report_bug": "planning",
    "post_task_comment": "planning",
    "finish": "finishing",
}

_TOOL_LINE_RE = re.compile(r"第\s*\d+\s*轮\s*·\s*([A-Za-z0-9_]+)")
_TASK_ID_SAFE_RE = re.compile(r"^[\w][\w\-. ]{0,80}$")


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def tasks_dir_for_path(task_path: Path | str) -> Path:
    """从任务文件路径推导任务目录（兼容 tasks/done/ 归档文件）。"""
    p = Path(task_path)
    return p.parent.parent if p.parent.name == "done" else p.parent


def state_dir(tasks_dir: Path | str) -> Path:
    return Path(tasks_dir) / STATE_DIR_NAME


def state_path(tasks_dir: Path | str, task_id: str) -> Path:
    tid = str(task_id or "").strip()
    if tid in (".", "..") or not _TASK_ID_SAFE_RE.match(tid):
        raise ValueError(f"非法任务 ID：{task_id!r}")
    return state_dir(tasks_dir) / f"{tid}.json"


def _lock_for(path: Path) -> threading.Lock:
    key = os.path.abspath(str(path)).lower()
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


def _clip(text: Any, limit: int) -> str:
    s = str(text or "").strip()
    return s if len(s) <= limit else s[:limit].rstrip()


def _clip_list(values: Any) -> list[str]:
    if not isinstance(values, (list, tuple)):
        return []
    out: list[str] = []
    for v in values:
        s = _clip(v, MAX_LIST_ITEM_CHARS)
        if s and s not in out:
            out.append(s)
        if len(out) >= MAX_LIST_ITEMS:
            break
    return out


def _blank_state(task_id: str) -> dict[str, Any]:
    now = _now_iso()
    return {
        "version": STATE_VERSION,
        "task_id": task_id,
        "revision": 0,
        "created_at": now,
        "updated_at": now,
        "status": "",
        "phase": "",
        "summary": "",
        "last_progress": "",
        "completed": [],
        "remaining": [],
        "run_id": "",
        "resume": False,
        "checkpoints": [],
    }


def _normalize(raw: Any, task_id: str) -> dict[str, Any]:
    state = _blank_state(task_id)
    if isinstance(raw, dict):
        for key in ("created_at", "updated_at", "status", "phase", "summary",
                    "last_progress", "run_id"):
            if isinstance(raw.get(key), str):
                state[key] = raw[key]
        try:
            state["revision"] = max(0, int(raw.get("revision") or 0))
        except (TypeError, ValueError):
            state["revision"] = 0
        state["resume"] = bool(raw.get("resume", False))
        state["completed"] = _clip_list(raw.get("completed"))
        state["remaining"] = _clip_list(raw.get("remaining"))
        cps = raw.get("checkpoints")
        if isinstance(cps, list):
            state["checkpoints"] = [
                {
                    "revision": int(c.get("revision") or 0),
                    "at": str(c.get("at") or ""),
                    "phase": str(c.get("phase") or ""),
                    "summary": _clip(c.get("summary"), 200),
                }
                for c in cps[-MAX_CHECKPOINTS:]
                if isinstance(c, dict)
            ]
    return state


def load_state(tasks_dir: Path | str, task_id: str) -> dict[str, Any]:
    """读取状态文件；不存在/损坏时返回空白状态（不抛异常）。"""
    tid = str(task_id or "").strip()
    try:
        path = state_path(tasks_dir, tid)
    except ValueError:
        return _blank_state(tid)
    if not path.is_file():
        return _blank_state(tid)
    try:
        with _lock_for(path):
            raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _blank_state(tid)
    return _normalize(raw, tid)


def _write_atomic(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state, ensure_ascii=False, indent=2)
    last_exc: OSError | None = None
    for attempt in range(5):
        tmp = path.with_name(
            f"{path.name}.{os.getpid()}.{threading.get_ident()}.{attempt}.tmp")
        try:
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, path)
            return
        except PermissionError as exc:
            # Windows 上杀软/索引器短暂占用新文件时 os.replace 会报拒绝访问；
            # 短暂退避重试，避免并发状态写入偶发丢失。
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


def update_state(tasks_dir: Path | str, task_id: str, *,
                 status: str | None = None,
                 phase: str | None = None,
                 summary: str | None = None,
                 last_progress: str | None = None,
                 completed: list[str] | None = None,
                 remaining: list[str] | None = None,
                 run_id: str | None = None,
                 resume: bool | None = None,
                 source: str = "system") -> dict[str, Any]:
    """线程安全地更新状态；只在确有字段变化时推进 revision 与 updated_at。"""
    tid = str(task_id or "").strip()
    path = state_path(tasks_dir, tid)
    with _lock_for(path):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        exists = isinstance(raw, dict)
        state = _normalize(raw, tid) if exists else _blank_state(tid)
        old = dict(state)
        if status is not None:
            state["status"] = _clip(status, 64)
        if phase is not None:
            state["phase"] = _clip(phase, 64)
        if summary is not None:
            state["summary"] = _clip(summary, MAX_SUMMARY_CHARS)
        if last_progress is not None:
            state["last_progress"] = _clip(last_progress, MAX_PROGRESS_CHARS)
        if completed is not None:
            state["completed"] = _clip_list(completed)
        if remaining is not None:
            state["remaining"] = _clip_list(remaining)
        if run_id is not None:
            state["run_id"] = _clip(run_id, 120)
        if resume is not None:
            state["resume"] = bool(resume)

        tracked = ("status", "phase", "summary", "last_progress",
                   "completed", "remaining", "run_id", "resume")
        changed = not exists or any(state.get(k) != old.get(k) for k in tracked)
        if not changed:
            return state

        state["revision"] = int(old.get("revision") or 0) + 1
        now = _now_iso()
        state["updated_at"] = now
        # checkpoint 只在有意义的文本/阶段变化时追加，避免空更新刷屏
        cp_summary = state["summary"] or state["last_progress"]
        if state["phase"] or cp_summary:
            state["checkpoints"].append({
                "revision": state["revision"],
                "at": now,
                "phase": state["phase"],
                "summary": _clip(cp_summary, 200),
            })
            state["checkpoints"] = state["checkpoints"][-MAX_CHECKPOINTS:]
        _write_atomic(path, state)
        return state


def _phase_for_progress_line(line: str) -> str:
    m = _TOOL_LINE_RE.search(str(line or ""))
    if not m:
        return ""
    tool = m.group(1)
    return _PHASE_BY_TOOL.get(tool, "")


def record_progress_line(task_path: Path | str, line: str, *,
                         run_id: str | None = None) -> dict[str, Any] | None:
    """把一次工具进度行写入状态；保留既有 phase/summary。"""
    try:
        tasks_dir = tasks_dir_for_path(task_path)
        task_id = Path(task_path).stem
        phase = _phase_for_progress_line(line) or None
        return update_state(
            tasks_dir, task_id, phase=phase,
            last_progress=line, run_id=run_id,
            source="progress")
    except Exception:  # noqa: BLE001 — 状态写入是旁路，不影响执行
        return None


def progress_summary(tasks_dir: Path | str, task_id: str,
                     max_chars: int = 1200) -> str:
    """给 Agent/看板的可读紧凑摘要；无记录时返回空串。"""
    state = load_state(tasks_dir, task_id)
    if not state or int(state.get("revision") or 0) <= 0:
        return ""
    lines = [
        f"Task state v{STATE_VERSION} rev {state['revision']} "
        f"(updated {state['updated_at']})",
    ]
    if state.get("status"):
        lines.append(f"- status: {state['status']}")
    if state.get("phase"):
        lines.append(f"- phase: {state['phase']}")
    if state.get("summary"):
        lines.append(f"- summary: {state['summary']}")
    if state.get("last_progress"):
        lines.append(f"- last progress: {state['last_progress']}")
    if state.get("completed"):
        lines.append("- completed: " + "; ".join(state["completed"]))
    if state.get("remaining"):
        lines.append("- remaining: " + "; ".join(state["remaining"]))
    if state.get("run_id"):
        lines.append(f"- run_id: {state['run_id']}")
    if state.get("resume"):
        lines.append("- resume: true (continue from prior checkpoint/worktree)")
    cps = state.get("checkpoints") or []
    for cp in cps[-5:]:
        lines.append(
            f"- checkpoint rev {cp.get('revision')} [{cp.get('phase')}] "
            f"{cp.get('summary')}")
    text = "\n".join(lines)
    return text[:max_chars]


def clear_state(tasks_dir: Path | str, task_id: str) -> None:
    """删除某任务状态文件（测试/清理用）。"""
    try:
        path = state_path(tasks_dir, task_id)
    except ValueError:
        return
    with _lock_for(path):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


__all__ = [
    "MAX_CHECKPOINTS", "STATE_DIR_NAME", "STATE_VERSION",
    "clear_state", "load_state", "progress_summary",
    "record_progress_line", "state_dir", "state_path",
    "tasks_dir_for_path", "update_state",
]
