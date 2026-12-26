"""通用 Harness 外部编码执行器（M0 契约与安全基线）。

边界（见 docs/design-generic-harness.md）：
- 只支持本机非交互 CLI，由管理员显式配置绝对可执行文件与参数数组；
- 进程在 Orcsy 任务 worktree 内运行，`shell=False`，最小环境变量；
- Harness 只交付工作区改动与 JSONL 事件；是否完成、改动是什么、能否合并
  由 Orcsy 重新计算，不信任 CLI 自报的 diff/commit/测试结论；
- 输出按行解析、总量与单行都有上限，stdout/stderr 持续消费避免管道死锁；
- 停止/超时终止整个进程树；结果缺失、重复、非法或退出码非 0 一律 fail closed。

本模块当前只提供契约与进程层（M0），尚未接入 TaskExecutor 的编码阶段选择。
"""

from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from orcsy.runlog import redact_text
from orcsy.runtime.logging_setup import get_logger

log = get_logger("harness")

MAX_LINE_BYTES = 64 * 1024          # 单行 JSONL 上限
MAX_TOTAL_BYTES = 8 * 1024 * 1024   # stdout+stderr 总量上限
MAX_EVENTS = 500                    # 保留事件条数上限
MAX_DIAGNOSTIC_CHARS = 4000
ALLOWED_STATUS = ("completed", "blocked", "error", "cancelled")
# 最小环境：只保留进程运行必需项，绝不继承 API Key/Token
_ENV_KEEP = {
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
    "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
    "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
    "XDG_DATA_HOME", "LANG", "LC_ALL", "LC_CTYPE", "TZ",
}


class HarnessError(ValueError):
    """配置/协议错误（调用方应转为 error 结果，不抛给调度循环）。"""


@dataclass
class HarnessSpec:
    """一个具名 Harness 的启动契约。"""

    executable: str
    args: list[str] = field(default_factory=list)
    input: str = "stdin"              # stdin | prompt_file
    output: str = "jsonl"             # jsonl | text（text 仅诊断，不自动判成功）
    timeout_seconds: int = 1800
    model_identity: str = ""          # 可验证时填写；不是 CLI 昵称
    reports_usage: bool = False       # 终结事件是否提供可信用量（硬预算前提）

    def to_dict(self) -> dict:
        return {
            "executable": self.executable,
            "args": list(self.args),
            "input": self.input,
            "output": self.output,
            "timeout_seconds": self.timeout_seconds,
            "model_identity": self.model_identity,
            "reports_usage": self.reports_usage,
        }


@dataclass
class HarnessResult:
    """一次外部 Harness 运行的收敛结果（不含 diff/commit 真值）。"""

    status: str                       # completed / blocked / error / cancelled / timeout
    summary: str = ""
    events: list[dict] = field(default_factory=list)
    diagnostics: str = ""
    exit_code: int | None = None
    usage: dict = field(default_factory=dict)
    protocol_error: str = ""
    started_at: str = ""
    finished_at: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "completed"

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "summary": self.summary,
            "events": list(self.events),
            "diagnostics": self.diagnostics,
            "exit_code": self.exit_code,
            "usage": dict(self.usage),
            "protocol_error": self.protocol_error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


def validate_harness_spec(raw: Any, *, context: str = "harness") -> HarnessSpec:
    """校验并归一化 Harness 配置；非法值在加载/保存时立即报错。"""
    if not isinstance(raw, dict):
        raise HarnessError(f"{context} 必须是字典")
    executable = str(raw.get("executable") or "").strip()
    if not executable or "\x00" in executable:
        raise HarnessError(f"{context}.executable 不能为空且不得包含 NUL")
    if not Path(executable).is_absolute():
        raise HarnessError(f"{context}.executable 必须是绝对路径")
    args_raw = raw.get("args", [])
    if not isinstance(args_raw, list) or any(
            not isinstance(a, str) or "\x00" in a for a in args_raw):
        raise HarnessError(f"{context}.args 必须是字符串数组")
    if len(args_raw) > 50:
        raise HarnessError(f"{context}.args 最多 50 项")
    input_mode = str(raw.get("input", "stdin")).strip().lower()
    if input_mode not in ("stdin", "prompt_file"):
        raise HarnessError(f"{context}.input 必须是 stdin 或 prompt_file")
    output = str(raw.get("output", "jsonl")).strip().lower()
    if output not in ("jsonl", "text"):
        raise HarnessError(f"{context}.output 必须是 jsonl 或 text")
    try:
        timeout = int(raw.get("timeout_seconds", 1800))
    except (TypeError, ValueError) as e:
        raise HarnessError(f"{context}.timeout_seconds 必须是整数") from e
    if not 1 <= timeout <= 24 * 3600:
        raise HarnessError(f"{context}.timeout_seconds 应为 1~86400")
    reports_raw = raw.get("reports_usage", False)
    if not isinstance(reports_raw, bool):
        raise HarnessError(f"{context}.reports_usage 必须是布尔值")
    return HarnessSpec(
        executable=executable, args=list(args_raw), input=input_mode,
        output=output, timeout_seconds=timeout,
        model_identity=str(raw.get("model_identity") or "").strip(),
        reports_usage=reports_raw)


def preflight_harness(*, isolated_worktree: bool, review_required: bool,
                      review_identity_known: bool, budget_enabled: bool,
                      usage_reporting: bool, harness_model: str = "",
                      review_model: str = "") -> list[str]:
    """运行前安全门槛：返回拒绝原因（空 = 可启动）。

    fail closed：无法证明隔离/预算/审查独立性时不启动，而不是降级继续。
    """
    reasons: list[str] = []
    if not isolated_worktree:
        reasons.append("无 Git worktree 隔离，拒绝启动外部 Harness（请改用 builtin）")
    if budget_enabled and not usage_reporting:
        reasons.append("硬预算已启用，但 Harness 未声明可信用量，拒绝启动")
    if review_required and not review_identity_known:
        reasons.append("审查要求独立模型，但 Harness 模型身份不可验证，拒绝启动")
    if (review_required and harness_model and review_model
            and harness_model.strip().lower() == review_model.strip().lower()):
        reasons.append("Harness 模型与审查模型相同，无法保证独立审查")
    return reasons


def _now_iso() -> str:
    from datetime import datetime
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _minimal_env(extra_allow: list[str] | None = None) -> dict[str, str]:
    """只保留系统必需变量；`extra_allow` 为显式允许的具体变量名（非 glob）。"""
    env = {k: v for k, v in os.environ.items() if k.upper() in _ENV_KEEP}
    # Python 系 Harness 在 Windows 管道下默认按系统代码页输出，统一成 UTF-8；
    # 非 Python CLI 会忽略这两个变量。
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    for name in extra_allow or []:
        if name in os.environ:
            env[name] = os.environ[name]
    return env


def _kill_tree(proc: subprocess.Popen) -> None:
    """终止整个进程树；失败只记日志（调用方继续等待回收）。"""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           check=False, timeout=10)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:  # noqa: BLE001 — 尽力而为，随后 terminate/kill 兜底
        log.warning("终止 Harness 进程树失败（%s）", proc.pid, exc_info=True)
    try:
        proc.kill()
    except Exception:  # noqa: BLE001
        pass


def _reader(stream, sink: queue.Queue, counter: dict) -> None:
    """持续消费一行输出并放入有界队列；超限只计数不阻塞。"""
    try:
        for raw in iter(stream.readline, ""):
            size = len(raw.encode("utf-8", errors="replace"))
            counter["bytes"] = counter.get("bytes", 0) + size
            if size > MAX_LINE_BYTES:
                counter["oversize_lines"] = counter.get("oversize_lines", 0) + 1
                continue
            if counter["bytes"] > MAX_TOTAL_BYTES:
                counter["truncated"] = 1
                break
            try:
                sink.put_nowait(raw)
            except queue.Full:
                counter["dropped"] = counter.get("dropped", 0) + 1
    except Exception:  # noqa: BLE001 — 读线程异常不能影响主流程
        log.warning("Harness 输出读取异常", exc_info=True)
    finally:
        try:
            stream.close()
        except Exception:  # noqa: BLE001
            pass


def _sanitize(value: Any, depth: int = 0) -> Any:
    """递归脱敏事件字段，并限制深度/元素数（事件来自不可信子进程）。"""
    if depth > 4:
        return "…"
    if isinstance(value, str):
        return redact_text(value, 2000)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, list):
        return [_sanitize(v, depth + 1) for v in value[:100]]
    if isinstance(value, dict):
        return {str(k)[:80]: _sanitize(v, depth + 1)
                for k, v in list(value.items())[:100]}
    return redact_text(str(value), 500)


def _parse_event(line: str) -> dict | None:
    line = line.strip()
    if not line:
        return None
    try:
        data = json.loads(line)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def run_harness(spec: HarnessSpec, *, work_root: Path, prompt: str,
                stop_event=None, extra_env_allow: list[str] | None = None,
                require_usage: bool | None = None,
                process_sink=None) -> HarnessResult:
    """启动并收敛一次外部 Harness；不抛异常，所有失败都体现在结果里。

    `process_sink(pid, pgid)` 可选：任务事务用它登记 Harness 进程组，任务收口时
    可清理 CLI 派生的后台进程；登记失败不得影响运行。
    """
    started = _now_iso()
    if require_usage is None:
        require_usage = spec.reports_usage
    work_root = Path(work_root).resolve()
    if not work_root.is_dir():
        return HarnessResult(status="error", summary="工作目录不存在",
                             diagnostics=str(work_root), started_at=started,
                             finished_at=_now_iso())
    exe = Path(spec.executable)
    if not exe.is_file():
        return HarnessResult(status="error", summary="Harness 可执行文件不存在",
                             diagnostics=str(exe), started_at=started,
                             finished_at=_now_iso())
    if spec.output == "text":
        return HarnessResult(
            status="error", summary="text 输出仅用于诊断，不能自动判定完成",
            diagnostics="请为 Harness 配置 jsonl 结果协议", started_at=started,
            finished_at=_now_iso())

    temp_path: Path | None = None
    stdin_data = prompt
    args = list(spec.args)
    if spec.input == "prompt_file":
        try:
            fd, name = tempfile.mkstemp(prefix="orcsy-harness-", suffix=".md")
        except OSError as e:
            return HarnessResult(status="error", summary="无法创建 Harness 提示词文件",
                                 diagnostics=redact_text(str(e)),
                                 started_at=started, finished_at=_now_iso())
        temp_path = Path(name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(prompt.encode("utf-8"))
        except OSError:
            try:
                os.close(fd)
            except OSError:
                pass
        args.append(str(temp_path))
        stdin_data = None

    try:
        proc = subprocess.Popen(
            [str(exe)] + args, cwd=str(work_root), shell=False,
            stdin=subprocess.PIPE if stdin_data is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="replace",
            env=_minimal_env(extra_env_allow),
            start_new_session=(os.name != "nt"),
            creationflags=(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                           if os.name == "nt" else 0))
    except OSError as e:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        return HarnessResult(status="error", summary="Harness 启动失败",
                             diagnostics=redact_text(str(e)),
                             started_at=started, finished_at=_now_iso())

    if process_sink is not None:
        try:
            pgid = os.getpgid(proc.pid) if os.name == "posix" else proc.pid
            process_sink(proc.pid, pgid)
        except Exception:  # noqa: BLE001 — 台账旁路
            log.debug("登记 Harness 进程失败（忽略）", exc_info=True)

    events: list[dict] = []
    diagnostics: list[str] = []
    sink: queue.Queue = queue.Queue(maxsize=10000)
    err_sink: queue.Queue = queue.Queue(maxsize=1000)
    counter: dict = {}
    err_counter: dict = {}
    threads = [
        threading.Thread(target=_reader, args=(proc.stdout, sink, counter), daemon=True),
        threading.Thread(target=_reader, args=(proc.stderr, err_sink, err_counter), daemon=True),
    ]
    for thread in threads:
        thread.start()
    if stdin_data is not None and proc.stdin is not None:
        try:
            proc.stdin.write(stdin_data)
            proc.stdin.close()
        except OSError:
            pass

    timed_out = cancelled = overflow = False
    deadline = time.monotonic() + spec.timeout_seconds
    try:
        while proc.poll() is None:
            if stop_event is not None and stop_event.is_set():
                cancelled = True
                _kill_tree(proc)
                break
            if time.monotonic() > deadline:
                timed_out = True
                _kill_tree(proc)
                break
            if counter.get("truncated"):
                overflow = True
                _kill_tree(proc)
                break
            _drain(sink, events, diagnostics)
            _drain(err_sink, None, diagnostics)
            time.sleep(0.05)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
    finally:
        for thread in threads:
            thread.join(timeout=3)
        _drain(sink, events, diagnostics)
        _drain(err_sink, None, diagnostics)
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    diag = redact_text("\n".join(diagnostics), MAX_DIAGNOSTIC_CHARS)
    if counter.get("truncated"):
        diag = (diag + "\n[输出超过上限，已截断]").strip()
    result = _interpret(events, proc.returncode, timed_out=timed_out,
                        cancelled=cancelled, overflow=overflow, diagnostics=diag,
                        dropped=counter.get("dropped", 0)
                        + counter.get("oversize_lines", 0))
    result.started_at = started
    result.finished_at = _now_iso()
    if require_usage and result.status == "completed" and not result.usage:
        result.status = "error"
        result.summary = "硬预算已启用，但 Harness 未提供可信用量，拒绝按完成处理"
    return result


def _drain(source: queue.Queue, events: list[dict] | None,
           diagnostics: list[str]) -> None:
    while True:
        try:
            line = source.get_nowait()
        except queue.Empty:
            return
        if events is not None:
            event = _parse_event(line)
            if event is not None:
                if len(events) < MAX_EVENTS:
                    events.append(_sanitize(event))
                continue
            # 非 JSONL 行只作为诊断尾部保留（脱敏在最终输出统一做）
            diagnostics.append(line.rstrip()[:500])
        else:
            diagnostics.append(line.rstrip()[:500])


def _interpret(events: list[dict], exit_code: int | None, *, timed_out: bool,
               cancelled: bool, overflow: bool, diagnostics: str,
               dropped: int) -> HarnessResult:
    """把事件流与退出码收敛为最终状态；任何歧义都 fail closed。"""
    result = HarnessResult(status="error", exit_code=exit_code,
                           diagnostics=diagnostics, events=events)
    if cancelled:
        result.status = "cancelled"
        result.summary = "已被用户停止"
        return result
    if timed_out:
        result.status = "timeout"
        result.summary = "执行超时，进程树已终止"
        return result
    if overflow:
        result.status = "error"
        result.summary = "Harness 输出超过上限，进程树已终止"
        result.protocol_error = "stdout/stderr 总量超过 8MB"
        return result
    finals = [e for e in events if str(e.get("type") or "") == "result"]
    if dropped:
        result.protocol_error = f"输出行被丢弃 {dropped} 条（队列/单行上限）"
        result.status = "error"
        result.summary = "Harness 输出不完整（行被丢弃）"
        return result
    if len(finals) != 1:
        result.protocol_error = (result.protocol_error + "；" if result.protocol_error else "") \
            + f"终结事件必须恰好一个，实际 {len(finals)} 个"
        result.summary = "Harness 输出协议错误"
        return result
    final = finals[0]
    status = str(final.get("status") or "").strip().lower()
    if status not in ALLOWED_STATUS:
        result.protocol_error = f"非法终结状态：{status or '空'}"
        result.summary = "Harness 输出协议错误"
        return result
    usage = final.get("usage")
    if isinstance(usage, dict):
        for key in ("prompt_tokens", "completion_tokens"):
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                result.usage[key] = value
    if exit_code not in (0, None) and status == "completed":
        result.status = "error"
        result.summary = f"Harness 退出码 {exit_code} 与 completed 结论冲突"
        result.protocol_error = "退出码非 0 不得声明 completed"
        return result
    result.status = status
    result.summary = redact_text(str(final.get("summary") or ""), 500)
    return result


__all__ = ["HarnessSpec", "HarnessResult", "HarnessError",
           "validate_harness_spec", "preflight_harness", "run_harness"]
