"""Model routing capability checks (OBS-02).

在执行任务前核对模型能力标签与任务需求，避免把任务路由给明显不满足条件的
模型后静默失败或静默换模型：

- 能力标签（``model_capabilities``）：上下文窗口、最大输出、工具调用协议能力、
  输出稳定性（已知模型规格 = stable；未知模型 = unverified，显式降级提示）；
- 任务需求（``task_requirements``）：根据任务正文 + 项目指引估算最小上下文需求，
  并要求具备工具调用能力与最小输出预算；
- 路由决策（``evaluate_route``）：``allow`` / ``degrade`` / ``reject``，附原因；
- 决策留痕（``record_route_decision``）：追加到 ``<tasks_dir>/.routes/decisions.jsonl``，
  非静默、可追溯；执行器同时把 ``model_route`` / ``model_switch`` 写进 RunLog。
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import threading
from pathlib import Path
from typing import Any

ROUTE_SCHEMA_VERSION = 1
ROUTE_DIR_NAME = ".routes"
REQUIRED_BASE_CONTEXT_TOKENS = 4096
MIN_OUTPUT_TOKENS = 512
GUIDE_ESTIMATE_CHARS = 24000

_LOCKS_GUARD = threading.Lock()
_LOCKS: dict[str, threading.Lock] = {}


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def _lock_for(path: Path) -> threading.Lock:
    key = os.path.abspath(str(path)).lower()
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


def _est_tokens(text: str) -> int:
    """Lightweight token estimate (ASCII ~4 chars/token, non-ASCII ~0.7/char)."""
    if not text:
        return 0
    non_ascii = sum(1 for ch in text if ord(ch) >= 128)
    ascii_n = len(text) - non_ascii
    return max(1, ascii_n // 4 + int(non_ascii * 0.7))


def model_capabilities(llm: Any) -> dict[str, Any]:
    """Build capability tags from LLMConfig + built-in model spec table."""
    model = str(getattr(llm, "model", "") or "").strip()
    provider = str(getattr(llm, "provider", "") or "").strip().lower()
    try:
        from .llm import model_spec
        spec = model_spec(model)
    except Exception:  # noqa: BLE001 — capability lookup must never crash routing
        spec = None
    spec_ctx, spec_out = spec if spec else (0, 0)
    try:
        configured_ctx = int(getattr(llm, "max_context_tokens", 0) or 0)
    except (TypeError, ValueError):
        configured_ctx = 0
    try:
        configured_out = int(getattr(llm, "max_tokens", 0) or 0)
    except (TypeError, ValueError):
        configured_out = 0
    if spec_ctx and configured_ctx:
        context_tokens = min(spec_ctx, configured_ctx)
    else:
        context_tokens = configured_ctx or spec_ctx
    if spec_out and configured_out:
        max_output = min(spec_out, configured_out)
    else:
        max_output = configured_out or spec_out
    protocol = str(getattr(llm, "tool_protocol", "native") or "native").lower()
    tool_calling = "text_fallback" if protocol == "text" else "native"
    return {
        "schema_version": ROUTE_SCHEMA_VERSION,
        "model": model,
        "provider": provider,
        "tags": {
            "context_tokens": int(context_tokens or 0),
            "max_output_tokens": int(max_output or 0),
            "tool_calling": tool_calling,
            "output_stability": "stable" if spec else "unverified",
            "known_model_spec": bool(spec),
        },
    }


def task_requirements(task: Any, *, guide_content: str = "",
                      role: str = "") -> dict[str, Any]:
    """Estimate the capability requirements of a task before routing."""
    title = str(getattr(task, "title", "") or "")
    desc = str(getattr(task, "description", "") or "")
    labels = " ".join(str(x) for x in (getattr(task, "labels", None) or []))
    task_tokens = _est_tokens(f"{title}\n{desc}\n{labels}")
    guide_tokens = _est_tokens((guide_content or "")[:GUIDE_ESTIMATE_CHARS])
    # 系统协议 + 工具 schema + 单轮输出预留；再叠加任务正文与项目指引
    context_need = REQUIRED_BASE_CONTEXT_TOKENS + task_tokens + guide_tokens
    return {
        "context_tokens": int(context_need),
        "max_output_tokens": MIN_OUTPUT_TOKENS,
        "tool_calling": True,
        "output_stability": False,
        "role": str(role or ""),
    }


def evaluate_route(task: Any, llm: Any, *, guide_content: str = "",
                   role: str = "") -> dict[str, Any]:
    """Return {action: allow|degrade|reject, reasons, hard_reasons, ...}."""
    caps = model_capabilities(llm)
    tags = caps["tags"]
    req = task_requirements(task, guide_content=guide_content, role=role)
    hard: list[str] = []
    degrade: list[str] = []
    if not tags["tool_calling"] or tags["tool_calling"] == "none":
        hard.append("tool_calling_missing")
    if int(tags.get("context_tokens") or 0) <= 0:
        hard.append("context_window_unknown")
    elif int(tags["context_tokens"]) < int(req["context_tokens"]):
        hard.append(
            f"context_window_insufficient(need~{req['context_tokens']}, "
            f"model={tags['context_tokens']})")
    if int(tags.get("max_output_tokens") or 0) and (
            int(tags["max_output_tokens"]) < MIN_OUTPUT_TOKENS):
        hard.append(
            f"max_output_tokens_insufficient(need>={MIN_OUTPUT_TOKENS}, "
            f"model={tags['max_output_tokens']})")
    # 降级项不阻断执行，但必须显式记录，绝不静默换模型
    if tags["tool_calling"] == "text_fallback":
        degrade.append("tool_calling_text_fallback")
    if tags["output_stability"] == "unverified":
        degrade.append("output_stability_unverified")
    if hard:
        action = "reject"
    elif degrade:
        action = "degrade"
    else:
        action = "allow"
    reasons = hard + degrade
    return {
        "schema_version": ROUTE_SCHEMA_VERSION,
        "action": action,
        "allowed": action != "reject",
        "degraded": action == "degrade",
        "hard_reasons": hard,
        "degrade_reasons": degrade,
        "reasons": reasons,
        "model": caps["model"],
        "provider": caps["provider"],
        "tags": tags,
        "requirements": req,
    }


def reason_text(decision: dict[str, Any]) -> str:
    reasons = decision.get("reasons") or []
    return "; ".join(str(r) for r in reasons)


def routes_dir(tasks_dir: Path | str) -> Path:
    return Path(tasks_dir) / ROUTE_DIR_NAME


def record_route_decision(
    tasks_dir: Path | str,
    project: str,
    task_id: str,
    decision: dict[str, Any],
    *,
    previous_model: str = "",
    run_id: str = "",
    role: str = "",
    source: str = "task",
) -> dict[str, Any]:
    """Append route decision record; failure never breaks execution."""
    path = routes_dir(tasks_dir) / "decisions.jsonl"
    payload = {
        "schema_version": ROUTE_SCHEMA_VERSION,
        "at": _now_iso(),
        "project": str(project or ""),
        "task_id": str(task_id or ""),
        "run_id": str(run_id or ""),
        "role": str(role or ""),
        "source": str(source or "task"),
        "action": str(decision.get("action") or ""),
        "reasons": list(decision.get("reasons") or []),
        "model": str(decision.get("model") or ""),
        "provider": str(decision.get("provider") or ""),
        "previous_model": str(previous_model or ""),
        "model_changed": bool(previous_model and previous_model != decision.get("model")),
        "tags": dict(decision.get("tags") or {}),
        "requirements": dict(decision.get("requirements") or {}),
    }
    line = json.dumps(payload, ensure_ascii=False)
    with _lock_for(path):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
    return payload


def clear_route_decisions(tasks_dir: Path | str) -> None:
    """Test helper: remove route decision ledger."""
    path = routes_dir(tasks_dir) / "decisions.jsonl"
    with _lock_for(path):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


__all__ = [
    "MIN_OUTPUT_TOKENS", "REQUIRED_BASE_CONTEXT_TOKENS",
    "ROUTE_DIR_NAME", "ROUTE_SCHEMA_VERSION",
    "clear_route_decisions", "evaluate_route", "model_capabilities",
    "reason_text", "record_route_decision", "routes_dir",
    "task_requirements",
]
