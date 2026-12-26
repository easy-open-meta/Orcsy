"""任务评论区存储：每任务 append-only JSONL sidecar 的读取/追加/摘要/迁移（从 orcsy/task_comments.py 拆出）。"""

from __future__ import annotations

import datetime as _dt
import re
import threading
from pathlib import Path
from typing import Any

from orcsy.runtime.logging_setup import get_logger

log = get_logger("task_comments")
COMMENTS_DIRNAME = ".comments"
# 人类评论正文上限；@Agent 回复允许更长（要容纳结构化意见）
MAX_BODY_CHARS = 4000
MAX_AGENT_BODY_CHARS = 8000
# 注入 @Agent 上下文的最近评论条数与单条截断
RECENT_COMMENTS = 12
RECENT_COMMENT_CHARS = 1500
# 注入 @Agent 上下文的 diff 上限
MAX_DIFF_CHARS = 20000
_APPEND_LOCK = threading.Lock()
def _now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")
def comments_root(tasks_dir: Path) -> Path:
    return Path(tasks_dir) / COMMENTS_DIRNAME
def comment_file(tasks_dir: Path, task_id: str) -> Path | None:
    """评论 sidecar 路径：活跃任务在 .comments/，已归档在 .comments/done/。"""
    root = comments_root(tasks_dir)
    for cand in (root / f"{task_id}.jsonl", root / "done" / f"{task_id}.jsonl"):
        if cand.is_file():
            return cand
    return None
def move_comments(tasks_dir: Path, task_id: str, *, archived: bool) -> None:
    """任务归档/回迁时同步移动评论 sidecar；无评论文件时静默。"""
    try:
        root = comments_root(tasks_dir)
        # archived=True：活跃 → 归档目录；False：归档 → 活跃（重新入队回迁）
        src = ((root / f"{task_id}.jsonl") if archived
               else (root / "done" / f"{task_id}.jsonl"))
        dst_dir = (root / "done") if archived else root
        dst = dst_dir / f"{task_id}.jsonl"
        if src == dst or not src.is_file():
            return
        dst_dir.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            # 目标已存在（同名任务重建过）：把旧评论接在后面，不丢历史
            with open(dst, "a", encoding="utf-8") as out, open(src, encoding="utf-8") as inp:
                for line in inp:
                    if line.strip():
                        out.write(line if line.endswith("\n") else line + "\n")
            src.unlink()
            return
        src.replace(dst)
    except OSError as e:
        log.warning("移动任务 %s 的评论文件失败（忽略）：%s", task_id, e)
def delete_comments(tasks_dir: Path, task_id: str) -> None:
    """删除任务时一并删除其评论（两处都清）。"""
    root = comments_root(tasks_dir)
    for cand in (root / f"{task_id}.jsonl", root / "done" / f"{task_id}.jsonl"):
        try:
            cand.unlink(missing_ok=True)
        except OSError:
            pass
def read_comments(tasks_dir: Path, task_id: str) -> list[dict]:
    """按写入顺序返回全部评论；损坏行跳过（append-only 文件不因一行坏掉整体不可读）。"""
    path = comment_file(tasks_dir, task_id)
    if path is None:
        return []
    import json

    out: list[dict] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("id"):
            out.append(rec)
    return out
def append_comment(tasks_dir: Path, task_id: str, *, author: dict, body: str,
                   mentions: list[str] | None = None, reply_to: str = "",
                   kind: str = "comment", run_id: str = "",
                   mention_of: str = "", **extra: Any) -> dict:
    """追加一条评论并返回记录。写入失败抛 OSError（调用方决定是否吞掉）。

    extra：审批等系统记录的附加字段（source / decision / by），不得覆盖保留键。
    """
    import json
    import secrets

    rec = {
        "id": "c-" + secrets.token_hex(5),
        "task_id": task_id,
        "author": {"type": str(author.get("type") or "system"),
                   "id": str(author.get("id") or ""),
                   "name": str(author.get("name") or "")},
        "body": body,
        "mentions": list(mentions or []),
        "reply_to": str(reply_to or ""),
        # mention_of：本条是对哪个成员的 @ 的回复（@Agent 队列据此判定已消费）
        "mention_of": str(mention_of or ""),
        "run_id": str(run_id or ""),
        "kind": str(kind or "comment"),
        "created_at": _now_iso(),
    }
    for k, v in extra.items():
        if k not in rec and v not in (None, ""):
            rec[k] = v
    path = comments_root(tasks_dir) / f"{task_id}.jsonl"
    with _APPEND_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec
def comment_summary(tasks_dir: Path, task_id: str) -> dict:
    """看板任务卡片用的轻量摘要：评论数与最近一条时间。"""
    path = comment_file(tasks_dir, task_id)
    if path is None:
        return {"count": 0, "last_at": ""}
    count = 0
    last_at = ""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                # 只数像条记录的行（每条评论必有 created_at）——坏行不虚增计数
                m = _LAST_AT_RE.search(line)
                if not m:
                    continue
                count += 1
                last_at = m.group(1)
    except OSError:
        return {"count": 0, "last_at": ""}
    return {"count": count, "last_at": last_at}
_LAST_AT_RE = re.compile(r'"created_at":\s*"([^"]+)"')


__all__ = [
    "log",
    "COMMENTS_DIRNAME",
    "MAX_BODY_CHARS",
    "MAX_AGENT_BODY_CHARS",
    "RECENT_COMMENTS",
    "RECENT_COMMENT_CHARS",
    "MAX_DIFF_CHARS",
    "_APPEND_LOCK",
    "_LAST_AT_RE",
    "_now_iso",
    "comments_root",
    "comment_file",
    "move_comments",
    "delete_comments",
    "read_comments",
    "append_comment",
    "comment_summary",
]
