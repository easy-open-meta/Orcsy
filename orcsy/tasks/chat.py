"""项目群聊（roadmap #13）：项目级聊天日志 + 消息 → 建任务 + @ 定向指派。

设计见 docs/design-project-chat.md。要点：

- 存储：项目级 append-only JSONL（`<tasks_dir>/.chat/project.jsonl`），与 #11 的
  `.comments/` 平级、点开头目录——`scan_tasks`/`collect_task_statuses` 只扫 `*.md`，
  不受影响；项目删除时一并清理。
- 消息语义（确定性，无 LLM 意图分类）：默认建任务；0 个 `@` = 无指派（走 PM 拆单），
  恰 1 个 `@` = 定向指派（写 `assignee`，其余成员不可接取），≥2 个 `@` = 建任务 +
  逐成员征求只读建议（复用 #11 的 @Agent 机制）；`/进度 @成员` = 查询该成员当前
  进度（确定性读任务文件，零 LLM）。
- 单兵模式守卫：可 `@` 的候选只有「项目 Agent」（`SINGLE_AGENT_ID = "agent"`），
  而单兵路由里 `assignee` 非空且 ≠ 项目名会被跳过——故 assignee 恒落空串。
- 留痕：聊天消息本身不写审计（由 Web 层 `_audit_post` 记元数据）；任务创建走
  task_service（复用 assignee 校验、ID 自动生成、乐观锁）。
"""

from __future__ import annotations

import datetime as _dt
import json
import re
import secrets
import threading
from pathlib import Path
from typing import Any

from orcsy.runtime.logging_setup import get_logger
from orcsy.tasks.comments import MAX_BODY_CHARS, append_comment, get_mention_runner, mention_candidates, parse_mentions
from orcsy.tasks.model import PROGRESS_HEADING, STATUS_AWAITING_APPROVAL, parse_task_file

log = get_logger("project_chat")

CHAT_DIRNAME = ".chat"
CHAT_FILENAME = "project.jsonl"

# 行首祈使前缀（最长优先）：只剥「帮我/请/完成」这类包裹语，保留「实现/修复/
# 新增/优化」等正文动词（它们属于任务名本身）。
_IMPERATIVE_PREFIXES = (
    "请帮我完成", "请帮我做", "请帮我", "帮我完成", "帮我做", "帮我",
    "请完成", "请做", "完成任务", "做一个", "完成",
)
# 正文清理用：去掉 @mention 记号（解析复用 parse_mentions，这里只做标题清理；
# 记号定义与 task_comments._MENTION_RE 同源，仅用于剥离、不用于解析）
_MENTION_STRIP_RE = re.compile(r"@[^\s@,，。：；、()（）「」'\"`]+")
_TRAILING_PUNCT = "。．.!！?？,，;；:：、 \t"

_APPEND_LOCK = threading.Lock()


def _now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


# ---- 存储 ----

def chat_file(tasks_dir: Path) -> Path:
    return Path(tasks_dir) / CHAT_DIRNAME / CHAT_FILENAME


def read_chat(tasks_dir: Path) -> list[dict]:
    """按写入顺序返回全部聊天消息；损坏行跳过（append-only 不因一行坏掉整体不可读）。"""
    path = chat_file(tasks_dir)
    if not path.is_file():
        return []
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


def append_chat(tasks_dir: Path, project: str, *, author: dict, body: str,
                mentions: list[str] | None = None, kind: str = "message",
                task_id: str = "", **extra: Any) -> dict:
    """追加一条聊天消息并返回记录。写入失败抛 OSError（调用方决定是否吞掉）。"""
    rec = {
        "id": "c-" + secrets.token_hex(5),
        "project": str(project),
        "author": {"type": str(author.get("type") or "system"),
                   "id": str(author.get("id") or ""),
                   "name": str(author.get("name") or "")},
        "body": body,
        "mentions": list(mentions or []),
        "kind": str(kind or "message"),
        "task_id": str(task_id or ""),
        "created_at": _now_iso(),
    }
    for k, v in extra.items():
        if k not in rec and v not in (None, ""):
            rec[k] = v
    path = chat_file(tasks_dir)
    with _APPEND_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def delete_chat(tasks_dir: Path) -> None:
    """删除项目时一并清理聊天日志。"""
    try:
        chat_file(tasks_dir).unlink(missing_ok=True)
    except OSError:
        pass


def chat_summary(tasks_dir: Path) -> dict:
    """看板卡片用的轻量摘要：消息数与最后一条预览。"""
    messages = read_chat(tasks_dir)
    if not messages:
        return {"count": 0, "last_at": "", "last_body": ""}
    last = messages[-1]
    return {"count": len(messages), "last_at": str(last.get("created_at") or ""),
            "last_body": str(last.get("body") or "")[:80]}


# ---- 消息语义 ----

def extract_title(body: str) -> str:
    """从聊天正文抽任务标题：去 @mention → 去行首祈使前缀 → 去尾标点。

    结果为空回退整句（保证标题非空，空正文会被任务解析器判为格式错误）。
    """
    text = (body or "").strip()
    text = _MENTION_STRIP_RE.sub("", text).strip()
    for pfx in _IMPERATIVE_PREFIXES:
        if text.startswith(pfx):
            text = text[len(pfx):]
            break
    text = text.strip().rstrip(_TRAILING_PUNCT).strip()
    return text or (body or "").strip()


def resolve_assignee(agent: object, mentions: list[str]) -> str:
    """由 @ 成员数决定 assignee：0/≥2 → 空（PM 拆单）；恰 1 → 该成员（小组模式）。

    单兵模式恒空：唯一候选是「项目 Agent」，而单兵路由的 assignee 守卫会跳过
    非项目名的指派（见 agent._select_member_for_task）。
    """
    if len(mentions) != 1:
        return ""
    mid = mentions[0]
    if getattr(agent, "team_enabled", False):
        return mid
    return ""


# ---- /进度 查询（M3）----

_PROGRESS_CMD = "/进度"
_ACTIVE_STATUSES = ("open", "in_progress", "blocked", STATUS_AWAITING_APPROVAL)


def _is_progress_cmd(body: str) -> bool:
    """是否进度查询命令：`/进度` 后必须是空白 / @ / 结尾（避免把「/进度条」当命令）。"""
    b = body.strip()
    if not b.startswith(_PROGRESS_CMD):
        return False
    rest = b[len(_PROGRESS_CMD):]
    return rest == "" or rest[0].isspace() or rest[0] == "@"


def _last_progress(task: object) -> str:
    """任务正文「## 执行进度」节最后一条（去时间戳），无进度返回空串。"""
    body = task.description or ""
    marker = f"\n{PROGRESS_HEADING}\n"
    idx = body.find(marker)
    if idx < 0:
        return ""
    start = idx + len(marker)
    nxt = re.search(r"\n## ", body[start:])
    end = start + nxt.start() if nxt else len(body)
    lines = [ln.strip() for ln in body[start:end].splitlines() if ln.strip()]
    if not lines:
        return ""
    last = lines[-1]
    return last[2:].strip() if last.startswith("- ") else last


def _member_progress(agent: object, member_id: str) -> list[dict]:
    """该成员当前未完成任务的进度摘要（标题/状态/最近进度）。"""
    tasks_dir = Path(agent.tasks_dir)
    out: list[dict] = []
    if not tasks_dir.is_dir():
        return out
    for f in sorted(tasks_dir.glob("*.md")):
        t = parse_task_file(f)
        if t.error or t.assignee != member_id or t.status not in _ACTIVE_STATUSES:
            continue
        out.append({"id": t.id, "title": t.title, "status": t.status,
                    "progress": _last_progress(t)})
    return out


def _query_progress(agent: object, project: str, body: str, author: dict) -> dict:
    """`/进度 @成员`：确定性读任务文件汇总成员进度，回一条 progress 系统消息。"""
    rest = body.strip()[len(_PROGRESS_CMD):].strip()
    if not rest:
        raise ValueError(f"请 @ 要查询的成员，例如：{_PROGRESS_CMD} @frontend")
    candidates = mention_candidates(agent)
    mentions = parse_mentions(rest, candidates)  # 未知成员整条拒绝
    if not mentions:
        raise ValueError(f"请 @ 要查询的成员，例如：{_PROGRESS_CMD} @frontend")
    by_name = {c["id"]: c["name"] for c in candidates}
    lines: list[str] = []
    for mid in mentions:
        name = by_name.get(mid, mid)
        items = _member_progress(agent, mid)
        lines.append(f"@{mid}（{name}）的进度：")
        if not items:
            lines.append("  当前没有进行中的任务。")
        else:
            for it in items:
                lines.append(f"  - [{it['status']}] {it['id']} {it['title']}")
                if it["progress"]:
                    lines.append(f"    最近进度：{it['progress']}")
    rec = append_chat(Path(agent.tasks_dir), project,
                      author={"type": "system", "id": "system", "name": "系统"},
                      body="\n".join(lines), mentions=mentions, kind="progress")
    log.info("群聊查进度 %s（@%s）", project, "、".join(mentions))
    return {"ok": True, "kind": "progress", "mentions": mentions, "message": rec}


def _task_created_text(title: str, task_id: str, assignee: str,
                       mentions: list[str]) -> str:
    if assignee:
        who = f"指派给 @{assignee}"
    elif len(mentions) >= 2:
        who = "未指派单一执行者，已征求 @" + "、@".join(mentions) + " 的建议"
    else:
        who = "未指派，将由 PM 拆单"
    return f"已创建任务 {task_id}「{title}」，{who}。"


def _bridge_advice(agent: object, project: str, task_id: str,
                   body: str, author: dict, mentions: list[str]) -> None:
    """≥2 个 @：把人类消息写进任务评论线程并触发 #11 的 @Agent 只读建议。

    建议回复落在该任务评论线程（tasks/.comments/<id>.jsonl）；桥接失败不阻断
    建任务主流程（建议是可恢复的旁路，人类可随后在任务评论区重新 @）。
    """
    try:
        append_comment(Path(agent.tasks_dir), task_id, author=author, body=body,
                       mentions=mentions, kind="comment")
        runner = get_mention_runner()
        if runner is not None:
            runner.submit(project, task_id)
    except Exception as e:  # noqa: BLE001 — 建议桥接失败不影响建任务
        log.warning("群聊多 @ 建议桥接失败 %s/%s（忽略）：%s", project, task_id, e)


def post_message(agents: dict, project: str, body: str, author: dict) -> dict:
    """群聊发消息：解析 @ → 建任务 + 指派 → 记录聊天 → 多 @ 触发建议。

    未知项目/空消息/过长/未知成员抛 ValueError（Web 层转 400）。任务创建失败
    不落任何聊天记录（派单是原子的：失败即整体拒绝）。
    """
    from orcsy.tasks.service import create_or_update_task

    agent = agents.get(project)
    if agent is None:
        raise ValueError(f"未知项目：{project}")
    if not body:
        raise ValueError("消息不能为空")
    if len(body) > MAX_BODY_CHARS:
        raise ValueError(f"消息过长（最多 {MAX_BODY_CHARS} 字符）")

    # /进度 命令：查询成员当前进度（确定性读任务文件，不建任务、不耗 LLM）
    if _is_progress_cmd(body):
        return _query_progress(agent, project, body, author)

    candidates = mention_candidates(agent)
    mentions = parse_mentions(body, candidates)  # 未知成员整条拒绝
    title = extract_title(body)
    assignee = resolve_assignee(agent, mentions)

    result = create_or_update_task(agents, {
        "project": project,
        "title": title,
        "assignee": assignee,
        "status": "open",
        "description": "",
    })
    task_id = str(result.get("id") or "")
    tasks_dir = Path(agent.tasks_dir)

    append_chat(tasks_dir, project, author=author, body=body,
                mentions=mentions, kind="message")
    system = append_chat(
        tasks_dir, project,
        author={"type": "system", "id": "system", "name": "系统"},
        body=_task_created_text(title, task_id, assignee, mentions),
        mentions=mentions, kind="task_created", task_id=task_id)

    if len(mentions) >= 2:
        _bridge_advice(agent, project, task_id, body, author, mentions)

    log.info("群聊建任务 %s/%s（assignee=%r，@%d 人）", project, task_id, assignee, len(mentions))
    return {"ok": True, "id": task_id, "title": title, "assignee": assignee,
            "mentions": mentions, "message": system}


__all__ = [
    "CHAT_DIRNAME",
    "CHAT_FILENAME",
    "append_chat",
    "chat_file",
    "chat_summary",
    "delete_chat",
    "extract_title",
    "post_message",
    "read_chat",
    "resolve_assignee",
]
