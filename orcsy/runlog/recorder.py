"""运行台账写入器 `RunRecorder`：事件、进度、对话、工件与命令输出落盘。"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from orcsy.runlog.model import (
    _TEST_CMD_RE,
    ARTIFACTS,
    CHAT_CONTENT_CAP,
    CHAT_REASONING_CAP,
    EVENT_TYPES,
    MAX_ARTIFACT_BYTES,
    MAX_EVENT_DATA_BYTES,
    TOOL_RESULT_CAP,
    _json_safe,
    _merge_run_dirs,
    _move_dir,
    _now_iso,
    _same_path,
    log,
    redact_text,
)

if TYPE_CHECKING:
    from orcsy.runlog.store import RunStore


class RunRecorder:
    """单次 run 的写入句柄：事件、工件、元信息。线程安全、失败静默。"""

    def __init__(self, store: RunStore, project: str, task_id: str, *,
                 role: str = "", agent_name: str = "", model: str = "",
                 fingerprint: str = "") -> None:
        self.store = store
        self.project = str(project)
        self.task_id = str(task_id)
        self.role = str(role or "")
        self.agent_name = str(agent_name or "")
        self.model = str(model or "")
        self.fingerprint = str(fingerprint or "")
        self.started_at = _now_iso()
        self.run_id = store.new_run_id(self.task_id)
        self.dir = store.run_dir(self.project, self.run_id)
        self._lock = threading.Lock()
        self._seq = 0
        self._event_count = 0
        self._finished = False
        self._meta: dict = {
            "run_id": self.run_id,
            "project": self.project,
            "task_id": self.task_id,
            "role": self.role,
            "agent_name": self.agent_name,
            "model": self.model,
            "fingerprint": self.fingerprint,
            "started_at": self.started_at,
            "finished_at": "",
            "outcome": "",
            "exit_reason": "",
            "event_count": 0,
            "review_verdict": "",
            "commit": "",
            "tokens": {},
        }
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._write_meta()
        except OSError as e:  # 旁路：建目录失败也不能影响任务
            log.warning("运行台账目录创建失败（忽略）：%s", e)
        self.event("run_start", role=self.role, agent_name=self.agent_name,
                   model=self.model, fingerprint=self.fingerprint)

    # ---- 事件 ----

    def event(self, kind: str, **data: Any) -> None:
        if kind not in EVENT_TYPES:
            log.warning("未知运行事件类型已忽略：%s", kind)
            return
        if not self.store.enabled:
            return
        payload = _json_safe(data)
        try:
            line = json.dumps(payload, ensure_ascii=False)
        except (TypeError, ValueError):
            line = "{}"
        if len(line.encode("utf-8")) > MAX_EVENT_DATA_BYTES:
            payload = {"truncated": True, "digest": hashlib.sha256(line.encode()).hexdigest()[:16]}
        with self._lock:
            self._seq += 1
            entry = {
                "seq": self._seq,
                "ts": _now_iso(),
                "type": kind,
                "actor": self._actor(),
                "data": payload,
            }
            try:
                with open(self.dir / "events.jsonl", "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except OSError as e:
                log.warning("运行事件写入失败（忽略）：%s", e)
                return
            self._event_count += 1
            if self._event_count % 25 == 0:
                self._meta["event_count"] = self._event_count
                self._write_meta()

    def _actor(self) -> str:
        if self.role and self.agent_name:
            return f"{self.role}/{self.agent_name}"
        return self.role or self.agent_name or "agent"

    # ---- 语义化便捷写入（统一脱敏，调用方不必关心字段规则） ----

    def progress(self, line: str) -> None:
        self.event("progress", line=redact_text(line, 240))

    def model_event(self, model: str, prompt_tokens: int, completion_tokens: int,
                    *, turn: int = 0, duration_ms: int = 0) -> None:
        self.event("model_call", model=str(model or ""),
                   prompt_tokens=int(prompt_tokens or 0),
                   completion_tokens=int(completion_tokens or 0),
                   turn=int(turn or 0), duration_ms=int(duration_ms or 0))

    def chat_event(self, *, turn: int, content: str = "", reasoning: str = "",
                   tool_calls: list[dict] | None = None) -> None:
        """记录一轮模型消息（正文/思考/计划调用，各字段截断+脱敏）。"""
        self.event("chat", turn=int(turn or 0),
                   content=redact_text(content or "", CHAT_CONTENT_CAP),
                   reasoning=redact_text(reasoning or "", CHAT_REASONING_CAP),
                   tool_calls=tool_calls or [])

    def tool_result_event(self, name: str, *, ok: bool, result: str) -> None:
        """记录一次工具执行的结果文本（截断+脱敏）。"""
        self.event("tool_result", name=str(name or ""), ok=bool(ok),
                   result=redact_text(result or "", TOOL_RESULT_CAP))

    def tool_event(self, name: str, *, ok: bool, ms: int = 0,
                   preview: str = "", intercepted: bool = False) -> None:
        self.event("tool_call", name=str(name or ""), ok=bool(ok),
                   ms=int(ms or 0), intercepted=bool(intercepted),
                   preview=redact_text(preview, 160))

    # ---- 工件 ----

    def artifact(self, name: str, content: str | bytes, *, append: bool = False) -> None:
        """写入工件；内容超限截断。名字必须在白名单内。"""
        if name not in ARTIFACTS or name in ("meta.json", "events.jsonl"):
            return
        data = content.encode("utf-8") if isinstance(content, str) else bytes(content or b"")
        if not data:
            return
        clipped = len(data) > MAX_ARTIFACT_BYTES
        if clipped:
            data = data[:MAX_ARTIFACT_BYTES] + (
                "\n…（工件超过 2MB，已截断）\n").encode()
        with self._lock:
            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                mode = "ab" if append else "wb"
                with open(self.dir / name, mode) as f:
                    f.write(data)
            except OSError as e:
                log.warning("运行工件写入失败（忽略）%s：%s", name, e)

    def record_command_output(self, command: str, output: str) -> None:
        """测试类命令输出追加进 test.log（普通命令不入，避免污染证据）。"""
        if not _TEST_CMD_RE.search(str(command or "")):
            return
        self.artifact("test.log", f"\n$ {redact_text(command, 500)}\n{output}\n",
                      append=True)

    # ---- 目录迁移（V1-R1）----

    def relocate(self, new_dir: Path) -> None:
        """把本 run 已写入的内容迁到新目录并重指向（迁移线程调用）。

        调用方须先持 self._lock（RunStore._migrate 负责），这里不再加锁——
        否则会与 event/artifact 的写入锁互相等待。
        """
        new_dir = Path(new_dir)
        if _same_path(self.dir, new_dir):
            return
        old_dir = self.dir
        new_dir.parent.mkdir(parents=True, exist_ok=True)
        if old_dir.is_dir():
            if new_dir.exists():
                _merge_run_dirs(old_dir, new_dir)
            else:
                _move_dir(old_dir, new_dir)
        else:
            new_dir.mkdir(parents=True, exist_ok=True)
        self.dir = new_dir

    def close(self) -> None:
        """结束并注销活跃登记（幂等；异常路径也可调用）。"""
        try:
            self.store._unregister_recorder(self)
        except Exception:  # noqa: BLE001 — 注销失败不影响任务
            pass

    # ---- 元信息与收尾 ----

    def update_meta(self, **fields: Any) -> None:
        with self._lock:
            self._meta.update({k: _json_safe(v) for k, v in fields.items()})
            self._meta["event_count"] = self._event_count
            self._write_meta()

    def finish(self, outcome: str, exit_reason: str = "", **extra: Any) -> None:
        if self._finished:
            return
        self._finished = True
        # 先写 run_end 事件再收元信息：meta.event_count 必须与事件流实际行数一致
        self.event("run_end", outcome=outcome, exit_reason=exit_reason, **extra)
        with self._lock:
            self._meta.update({
                "finished_at": _now_iso(),
                "outcome": str(outcome or ""),
                "exit_reason": str(exit_reason or ""),
                **{k: _json_safe(v) for k, v in extra.items()},
                "event_count": self._event_count,
            })
            self._write_meta()
        self.close()

    def _write_meta(self) -> None:
        """原子写 meta.json（进程被强杀也不会留下半截 JSON）。"""
        tmp = self.dir / "meta.json.tmp"
        try:
            tmp.write_text(json.dumps(self._meta, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            os.replace(tmp, self.dir / "meta.json")
        except OSError as e:
            log.warning("运行 meta 写入失败（忽略）：%s", e)


__all__ = [
    "RunRecorder",
]
