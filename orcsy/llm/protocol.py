"""AgentResponse 与 finish 协议解析/校验（从 orcsy/llm.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

import json

# 连续 N 轮未调用任何工具（只输出纯文本）视为卡住，升级强制收尾；
# 否则「提醒」会无限循环（轮数不限的任务永不结束）
_NO_TOOL_FORCE_TURNS = 3
# finish 参数不完整（如缺 summary / JSON 被截断）时的模型自行修正预算：
# 先作为可恢复工具错误回给模型要求补齐重试，累计达到上限才 blocked 兜底
_FINISH_MAX_ATTEMPTS = 3
# HTTP 200 但响应非 JSON / 结构异常 / 空内容时的原地重试次数（不含首次）
_RESPONSE_RETRY_LIMIT = 2
class AgentResponse:
    """Agent 对单个任务的结构化结论（来自 finish 工具）。"""

    def __init__(self, action: str, summary: str, files_changed: list[str],
                 commit_message: str, notes: str,
                 issues: list[dict] | None = None,
                 review_disputes: list[dict] | None = None) -> None:
        self.action = action              # completed / blocked / cannot_do
        self.summary = summary
        self.files_changed = files_changed
        self.commit_message = commit_message
        self.notes = notes
        # 结构化问题清单（可选，审查场景使用；[{file, line?, severity, message}]）
        self.issues = issues or []
        # 执行 Agent 对上一轮审查意见的申诉（可选，返工轮使用）
        self.review_disputes = review_disputes or []

    @classmethod
    def fallback(cls, reason: str) -> AgentResponse:
        return cls(action="blocked", summary="", files_changed=[],
                   commit_message="", notes=f"模型未按协议给出结论：{reason}")
def parse_finish_args(args_json: str | dict) -> dict:
    """解析 finish 工具的参数；不是 JSON 对象时返回空 dict。"""
    try:
        payload = json.loads(args_json) if isinstance(args_json, str) else (args_json or {})
    except json.JSONDecodeError:
        payload = {}
    return payload if isinstance(payload, dict) else {}
def _parse_issues(raw: object) -> list[dict]:
    """宽松解析 finish.issues（审查场景的结构化问题清单）。

    只收形状完整的条目（file/severity/message 必填），line 可缺失；其余字段
    忽略。非法条目静默跳过——解析失败不应影响结论本身。
    """
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        file = str(item.get("file") or "").strip()
        severity = str(item.get("severity") or "").strip().lower()
        message = str(item.get("message") or "").strip()
        if not file or not message or severity not in ("blocker", "major", "minor"):
            continue
        entry: dict = {"file": file, "severity": severity, "message": message}
        line = item.get("line")
        if isinstance(line, int) and not isinstance(line, bool) and line > 0:
            entry["line"] = line
        if item.get("pre_existing") is True:
            entry["pre_existing"] = True
        criterion = str(item.get("criterion") or "").strip()
        if criterion:
            entry["criterion"] = criterion[:500]
        evidence = str(item.get("evidence") or "").strip()
        if evidence:
            entry["evidence"] = evidence[:2000]
        repro = item.get("repro_command")
        if isinstance(repro, list):
            argv = [str(x).strip()[:300] for x in repro
                    if str(x).strip() and not isinstance(x, bool)]
            if argv:
                entry["repro_command"] = argv[:20]
        rebuttal = str(item.get("rebuttal") or "").strip()
        if rebuttal:
            entry["rebuttal"] = rebuttal[:2000]
        out.append(entry)
    return out
def _parse_disputes(raw: object) -> list[dict]:
    """宽松解析 finish.review_disputes（执行 Agent 对审查意见的申诉）。

    issue_id/reason 必填；evidence/test_command 可选。非法条目静默跳过，
    最多 20 条，避免模型用大量申诉撑爆任务正文与上下文。
    """
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        issue_id = str(item.get("issue_id") or "").strip()
        reason = str(item.get("reason") or "").strip()
        if not issue_id or not reason:
            continue
        entry: dict = {"issue_id": issue_id[:40], "reason": reason[:1000]}
        evidence = str(item.get("evidence") or "").strip()
        if evidence:
            entry["evidence"] = evidence[:2000]
        cmd = item.get("test_command")
        if isinstance(cmd, list):
            argv = [str(x).strip()[:300] for x in cmd
                    if str(x).strip() and not isinstance(x, bool)]
            if argv:
                entry["test_command"] = argv[:20]
        out.append(entry)
        if len(out) >= 20:
            break
    return out
_FINISH_ACTIONS = ("completed", "blocked", "cannot_do", "split", "wait_retest")
def finish_validation_error(payload: dict) -> str:
    """Return a human/model-readable reason when a finish payload is incomplete."""
    action = str(payload.get("action", "")).strip().lower()
    summary = str(payload.get("summary", "")).strip()
    reasons: list[str] = []
    if action not in _FINISH_ACTIONS:
        reasons.append(
            f"action={action!r} is invalid (must be one of: "
            + ", ".join(_FINISH_ACTIONS) + ")")
    if not summary:
        reasons.append("summary must be a non-empty one-sentence conclusion")
    return "; ".join(reasons)
def _finish_retry_message(reason: str, payload: dict) -> str:
    """Correction tool result for an incomplete finish call (recoverable retry)."""
    action = str(payload.get("action", "")).strip().lower()
    action_hint = action if action in _FINISH_ACTIONS else "completed"
    return (
        f"Error: finish call was incomplete ({reason}); the task is NOT closed yet. "
        "This often happens when a model response was truncated or a field was omitted, "
        "and can be fixed by calling finish again. Call the finish tool again with valid "
        f"arguments: action=\"{action_hint}\" and a non-empty summary (one sentence "
        "describing what was done or why it is blocked), plus files_changed when relevant. "
        "Use action=\"blocked\" with summary and notes if you cannot finish."
    )
def finish_response(payload: dict) -> AgentResponse:
    """把 finish 参数转成 AgentResponse，协议不完整时返回 blocked 兜底。"""
    reason = finish_validation_error(payload)
    if reason:
        return AgentResponse.fallback(f"finish 参数不完整：{reason}")
    action = str(payload.get("action", "")).strip().lower()
    summary = str(payload.get("summary", "")).strip()
    files = payload.get("files_changed") or []
    return AgentResponse(
        action=action,
        summary=summary,
        files_changed=[str(f) for f in files] if isinstance(files, list) else [],
        commit_message=str(payload.get("commit_message", "")).strip(),
        notes=str(payload.get("notes", "")).strip(),
        issues=_parse_issues(payload.get("issues")),
        review_disputes=_parse_disputes(payload.get("review_disputes")),
    )


__all__ = [
    "_NO_TOOL_FORCE_TURNS",
    "_FINISH_MAX_ATTEMPTS",
    "_RESPONSE_RETRY_LIMIT",
    "AgentResponse",
    "parse_finish_args",
    "_parse_issues",
    "_parse_disputes",
    "_FINISH_ACTIONS",
    "finish_validation_error",
    "_finish_retry_message",
    "finish_response",
]
