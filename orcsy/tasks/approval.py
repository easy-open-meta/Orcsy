"""任务级人类审批门（roadmap #12）：任务执行前挂起等人同意/拒绝。

设计见 docs/design-task-comments-approval.md §4。要点：

- 触发：任务标注 > 全局开关——`requires_human_approval: true` 必等、`false`
  必不等、未标注才继承 `task_approval.enabled`（默认关）。不等待的任务不产生
  任何审批记录，行为与没有本功能时完全一致。
- 挂起发生在调度器领取时、建 worktree 与调用模型之前：等待期零 token。
- 真值在任务文件：status=awaiting_approval 即「有待审批」，重启后自然恢复；
  请求与决定的原文落在评论区（kind=approval_request/approval_decision）与任务
  正文「执行进度」节。
- 与合入前风险审批分层：本门管「做不做」，风险审批管「合不合」，互不替代。

并发：调度线程（领取→标 in_progress）与 Web 线程（发起/响应审批）必须串行化，
否则「人工挂起」会覆盖「调度器刚领走」的状态。看板与调度器各持一套 Agent 实例，
所以锁按**任务目录**在模块级共享（gate_lock），而不是挂在 Agent 实例上。
"""

from __future__ import annotations

import datetime as _dt
import threading
from pathlib import Path

from orcsy.config import TaskApprovalConfig
from orcsy.runtime.logging_setup import get_logger
from orcsy.tasks.comments import append_comment, read_comments
from orcsy.tasks.model import (
    STATUS_AWAITING_APPROVAL,
    TASK_ID_RE,
    VALID_STATUSES,
    Task,
    _next_requeue_seq,
    _set_frontmatter_field,
    append_progress,
    parse_task_file,
    set_task_file_approval_granted,
    set_task_file_block_reason,
    set_task_file_status,
)

log = get_logger("task_approval")

MAX_DECISION_COMMENT = 2000
BLOCK_REASON_REJECTED = "approval_rejected"
BLOCK_REASON_TIMEOUT = "approval_timeout"

_CFG = TaskApprovalConfig()


def configure(cfg: TaskApprovalConfig | None) -> None:
    """注入 task_approval 配置（模块级读取，热重载时由 Scheduler 调用）。"""
    global _CFG
    _CFG = cfg or TaskApprovalConfig()


def get_config() -> TaskApprovalConfig:
    return _CFG


_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def gate_lock(tasks_dir: Path | str) -> threading.Lock:
    """某个任务目录的审批门锁（调度器与看板的 Agent 实例共用同一把）。"""
    key = str(Path(tasks_dir).resolve())
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


# ---- 判定 ----

def needs_approval(task: Task, cfg: TaskApprovalConfig | None = None) -> tuple[bool, str]:
    """是否需要执行前人工审批。返回 (是否等待, 依据)。

    依据用于审批请求留言：显式 true / 显式 false / 全局开关开 / 全局开关关。
    持有有效批准凭证（approval_granted）的任务不算「需要等待」——凭证是上一次
    人类同意留下的放行许可，调度器领取时消费掉。
    """
    conf = cfg or _CFG
    marked = getattr(task, "requires_human_approval", None)
    if marked is True:
        if str(getattr(task, "approval_granted", "") or "").strip():
            return False, "任务已获人工批准，放行本次执行"
        return True, "任务显式标注 requires_human_approval: true"
    if marked is False:
        return False, "任务显式标注 requires_human_approval: false（豁免）"
    if conf.enabled:
        if str(getattr(task, "approval_granted", "") or "").strip():
            return False, "任务已获人工批准，放行本次执行"
        return True, "任务未标注，继承全局开关 task_approval.enabled: true"
    return False, "任务未标注，继承全局开关 task_approval.enabled: false"


def consume_grant(path: Path) -> None:
    """调度器领取任务时消费批准凭证：批准只对紧接的那一次执行有效。"""
    if set_task_file_approval_granted(path, None):
        return
    log.warning("任务 %s 清除批准凭证失败（忽略）", path.stem)


def find_task(agents: dict, project: str, task_id: str) -> tuple[Path, Task] | None:
    """在活跃目录与归档目录里找任务文件；找不到返回 None。"""
    agent = agents.get(project)
    if agent is None:
        return None
    tasks_dir = Path(agent.tasks_dir)
    for cand in (tasks_dir / f"{task_id}.md", tasks_dir / "done" / f"{task_id}.md"):
        if cand.is_file():
            return cand, parse_task_file(cand)
    return None


def _parse_iso(value: str) -> _dt.datetime | None:
    try:
        return _dt.datetime.fromisoformat(str(value))
    except (ValueError, TypeError):
        return None


def request_info(tasks_dir: Path, task_id: str) -> dict:
    """最近一次审批请求的元信息（请求时间、超时时刻、是否已提醒过）。"""
    info = {"request_comment_id": "", "requested_at": "", "requested_by": "",
            "source": "", "timeout_at": "", "reminded": False}
    last_request: dict | None = None
    for c in read_comments(tasks_dir, task_id):
        kind = str(c.get("kind") or "")
        if kind == "approval_request":
            last_request = c
            info["reminded"] = False
        elif kind == "approval_reminder" and last_request is not None:
            info["reminded"] = True
    if last_request is None:
        return info
    info["request_comment_id"] = str(last_request["id"])
    info["requested_at"] = str(last_request.get("created_at") or "")
    info["requested_by"] = str((last_request.get("author") or {}).get("id") or "")
    info["source"] = str(last_request.get("source") or "")
    started = _parse_iso(info["requested_at"])
    if started is not None and _CFG.timeout_minutes > 0:
        info["timeout_at"] = (started + _dt.timedelta(
            minutes=_CFG.timeout_minutes)).isoformat(timespec="seconds")
    return info


def describe(tasks_dir: Path, task: Task) -> dict:
    """看板「待审批」列表的一条。"""
    info = request_info(tasks_dir, task.id)
    _, source = needs_approval(task)
    return {
        "project": "",  # 由调用方补
        "id": task.id, "title": task.title, "priority": task.priority,
        "assignee": task.assignee,
        "requested_at": info["requested_at"],
        "requested_by": info["requested_by"],
        "timeout_at": info["timeout_at"],
        "source": info["source"] or source,
    }


# ---- 状态流转 ----

def _post_request(tasks_dir: Path, task: Task, *, source: str, by: str,
                  by_name: str) -> dict:
    return append_comment(
        tasks_dir, task.id,
        author={"type": "system", "id": "system", "name": "系统"},
        body=(f"任务执行前需要人工审批。\n- 触发依据：{source}\n"
              f"- 发起：{by_name}\n- 等待期间不执行工具、不消耗 token；"
              "同意后恢复执行，拒绝后转受阻。"),
        kind="approval_request", **{"source": source})


def _suspend(agent: object, path: Path, task: Task, *, source: str, by: str,
             by_name: str) -> bool:
    """open → awaiting_approval（调用方须持有 gate_lock）。挂起即作废任何旧凭证。"""
    if not set_task_file_status(path, STATUS_AWAITING_APPROVAL):
        log.warning("任务 %s 写入 awaiting_approval 失败", task.id)
        return False
    set_task_file_approval_granted(path, None)
    try:
        _post_request(Path(agent.tasks_dir), task, source=source, by=by, by_name=by_name)
    except OSError:
        log.warning("任务 %s 写入审批请求评论失败（忽略）", task.id)
    append_progress(path, f"⏸ 任务需要人工审批，已挂起等待看板同意（依据：{source}）")
    try:
        from orcsy.integrations.notify import notify_task_end
        notify_task_end(agent.project.name, task.id, task.title, STATUS_AWAITING_APPROVAL)
    except Exception:  # noqa: BLE001 — 提醒是旁路
        pass
    try:
        from orcsy.runtime.audit import record
        # 调度器自动挂起在此留痕；人工发起由 Web 层 _audit_post 统一记录，不重复
        record("task.approval_request", actor=by,
               target=f"{agent.project.name}/{task.id}",
               detail={"source": source, "mode": "auto" if by == "system" else "manual"})
    except Exception:  # noqa: BLE001 — 审计是旁路
        pass
    log.info("任务 %s 已挂起等待人工审批（%s）", task.id, source)
    return True


def gate_if_needed(agent: object, task: Task) -> bool:
    """调度器领取前的闸门：需要审批则挂起并返回 True（本轮跳过该任务）。

    挂起写入失败也返回 True（fail-closed）：宁可本轮不执行等下轮重试，也不能
    因为任务文件一时写不了就绕过「必须人工审批」。"""
    wait, source = needs_approval(task)
    if not wait or task.status != "open":
        return False
    with gate_lock(agent.tasks_dir):
        fresh = parse_task_file(task.path)
        if fresh.error or fresh.status != "open":
            return False
        suspended = _suspend(agent, task.path, fresh, source=source, by="system",
                             by_name="调度器（领取时）")
        if not suspended:
            log.warning("任务 %s 挂起写入失败，本轮跳过执行（fail-closed）", task.id)
        return True


def request(agents: dict, project: str, task_id: str, *, actor: str = "",
            actor_name: str = "") -> dict:
    """人工对 open 任务发起审批（把任务挂起等人决定）。"""
    if not TASK_ID_RE.fullmatch(str(task_id)):
        raise ValueError(f"任务 ID 不合法：{task_id!r}（只允许字母数字_-. 和空格）")
    found = find_task(agents, project, task_id)
    if found is None:
        raise ValueError(f"任务不存在：{task_id}")
    path, task = found
    if task.error:
        raise ValueError(f"任务文件无法解析：{task.error}")
    if task.status == STATUS_AWAITING_APPROVAL:
        raise ValueError("任务已在等待审批")
    if task.status != "open":
        raise ValueError(f"只有待办（open）任务可以发起审批，当前状态：{task.status}")
    agent = agents[project]
    with gate_lock(agent.tasks_dir):
        fresh = parse_task_file(path)
        if fresh.error or fresh.status != "open":
            raise ValueError("任务状态刚发生变化，请刷新后重试")
        _suspend(agent, path, fresh, source="人工在看板发起", by=actor or "user",
                 by_name=actor_name or "用户")
    return {"ok": True, "id": task_id}


def respond(agents: dict, project: str, task_ids: list[str], *, approved: bool,
            comment: str, actor: str = "", actor_name: str = "") -> dict:
    """同意/拒绝审批。意见必填；同意恢复执行，拒绝置受阻。可批量（ids）。

    单条失败不阻断其余条目，返回 decided / failed 明细。
    """
    opinion = str(comment or "").strip()
    if not opinion:
        raise ValueError("审批意见必填：请说明同意或拒绝的理由")
    if len(opinion) > MAX_DECISION_COMMENT:
        raise ValueError(f"审批意见过长（最多 {MAX_DECISION_COMMENT} 字符）")
    if not task_ids:
        raise ValueError("缺少任务 id")
    agent = agents.get(project)
    if agent is None:
        raise ValueError(f"未知项目：{project}")
    tasks_dir = Path(agent.tasks_dir)
    decided: list[str] = []
    failed: list[dict] = []
    for task_id in task_ids:
        if not TASK_ID_RE.fullmatch(task_id):
            # 与 task_service.task_path 同一规则：ID 拼接文件路径，畸形 ID 可能
            # 逃出任务目录，这里整条拒绝且不落任何盘
            failed.append({"id": task_id, "reason": "任务 ID 不合法（只允许字母数字_-. 和空格）"})
            continue
        found = find_task(agents, project, task_id)
        if found is None:
            failed.append({"id": task_id, "reason": "任务不存在"})
            continue
        path, task = found
        if task.error:
            failed.append({"id": task_id, "reason": f"任务文件无法解析：{task.error}"})
            continue
        with gate_lock(agent.tasks_dir):
            fresh = parse_task_file(path)
            if fresh.error or fresh.status != STATUS_AWAITING_APPROVAL:
                failed.append({"id": task_id,
                               "reason": f"任务不在等待审批状态（当前：{fresh.status or '解析失败'}）"})
                continue
            info = request_info(tasks_dir, task_id)
            author = {"type": "human", "id": actor or "user",
                      "name": actor_name or "用户"}
            try:
                # 审批意见先作为人类评论入线程（回复到审批请求），再落决定
                append_comment(tasks_dir, task_id, author=author, body=opinion,
                               reply_to=info["request_comment_id"], kind="comment")
                decision = append_comment(
                    tasks_dir, task_id,
                    author={"type": "system", "id": "system", "name": "系统"},
                    body=("人类已**同意**执行，任务重新入队。" if approved
                          else "人类已**拒绝**执行，任务转为受阻（可修改后重新入队，"
                               "重新入队会再次触发审批）。"),
                    kind="approval_decision",
                    **{"decision": "approved" if approved else "rejected",
                       "by": author["id"]})
            except OSError as e:
                failed.append({"id": task_id, "reason": f"评论写入失败：{e}"})
                continue
            if approved:
                set_task_file_block_reason(path, "")
                # 批准凭证：让调度器放行紧接的那一次执行（领取时消费）
                set_task_file_approval_granted(path, str(decision["id"]))
                set_task_file_status(path, "open")
                # 插队：刚批过的任务排到最前（下一轮即被领取；requeue_seq 是
                # 系统字段，不进租约指纹）
                _set_frontmatter_field(path, None, "requeue_seq",
                                       str(_next_requeue_seq(path.parent)))
                append_progress(path, f"✅ 人工审批同意，任务重新入队。意见：{opinion[:300]}")
            else:
                set_task_file_approval_granted(path, None)
                set_task_file_status(path, "blocked")
                set_task_file_block_reason(path, BLOCK_REASON_REJECTED)
                append_progress(path, f"⛔ 人工审批拒绝，任务转受阻。意见：{opinion[:300]}")
            decided.append(task_id)
        # 审计由 Web 层 _audit_post 统一记录（task.approval，含决定与条数）
        log.info("任务 %s 人工审批：%s", task_id, "同意" if approved else "拒绝")
    return {"ok": True, "decided": decided, "failed": failed}


def apply_timeouts(agent: object) -> list[str]:
    """处理超时的审批：按 timeout_action 转受阻 / 视为拒绝 / 仅提醒一次。"""
    conf = _CFG
    if conf.timeout_minutes <= 0:
        return []
    tasks_dir = Path(agent.tasks_dir)
    if not tasks_dir.is_dir():
        return []
    handled: list[str] = []
    now = _dt.datetime.now().astimezone()
    for path in sorted(tasks_dir.glob("*.md")):
        task = parse_task_file(path)
        if task.error or task.status != STATUS_AWAITING_APPROVAL:
            continue
        with gate_lock(agent.tasks_dir):
            fresh = parse_task_file(path)
            if fresh.error or fresh.status != STATUS_AWAITING_APPROVAL:
                continue
            info = request_info(tasks_dir, task.id)
            timeout_at = _parse_iso(info["timeout_at"])
            if timeout_at is None or now < timeout_at:
                continue
            if conf.timeout_action == "remind":
                if info["reminded"]:
                    continue
                try:
                    append_comment(
                        tasks_dir, task.id,
                        author={"type": "system", "id": "system", "name": "系统"},
                        body=f"审批已等待超过 {conf.timeout_minutes} 分钟仍未处理，"
                             "任务继续挂起，请尽快在看板同意或拒绝。",
                        kind="approval_reminder")
                except OSError:
                    continue
                append_progress(path, f"⏰ 审批等待已超过 {conf.timeout_minutes} 分钟（仅提醒，继续等待）")
                handled.append(task.id)
                continue
            reason = BLOCK_REASON_TIMEOUT
            if conf.timeout_action == "reject":
                reason = BLOCK_REASON_REJECTED
            label = ("审批超时未响应" if conf.timeout_action == "block"
                     else "审批超时，按超时策略视为拒绝")
            try:
                append_comment(
                    tasks_dir, task.id,
                    author={"type": "system", "id": "system", "name": "系统"},
                    body=f"{label}（等待 {conf.timeout_minutes} 分钟），任务转为受阻；"
                         "可重新入队再次发起审批。",
                    kind="approval_decision",
                    **{"decision": "timeout", "by": "system"})
            except OSError:
                continue
            set_task_file_status(path, "blocked")
            set_task_file_block_reason(path, reason)
            append_progress(path, f"⏰ {label}，任务转受阻")
            handled.append(task.id)
        try:
            from orcsy.runtime.audit import record
            record("task.approval_timeout", actor="system",
                   target=f"{agent.project.name}/{task.id}",
                   detail={"action": conf.timeout_action,
                           "timeout_minutes": conf.timeout_minutes})
        except Exception:  # noqa: BLE001
            pass
        log.warning("任务 %s 审批超时（%s）：%s", task.id, conf.timeout_action, label)
    return handled


def list_pending(agents: dict) -> list[dict]:
    """全部项目的待审批任务（看板顶栏「待审批」分区）。"""
    out: list[dict] = []
    for project, agent in list(agents.items()):
        tasks_dir = Path(agent.tasks_dir)
        if not tasks_dir.is_dir():
            continue
        for path in sorted(tasks_dir.glob("*.md")):
            task = parse_task_file(path)
            if task.error or task.status != STATUS_AWAITING_APPROVAL:
                continue
            item = describe(tasks_dir, task)
            item["project"] = project
            out.append(item)
    return out



__all__ = [
    "BLOCK_REASON_REJECTED",
    "BLOCK_REASON_TIMEOUT",
    "STATUS_AWAITING_APPROVAL",
    "VALID_STATUSES",
    "apply_timeouts",
    "configure",
    "consume_grant",
    "describe",
    "find_task",
    "gate_if_needed",
    "get_config",
    "list_pending",
    "needs_approval",
    "request",
    "request_info",
    "respond",
]
