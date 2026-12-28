"""命令执行 Runner：把 Agent 的 run_command 移出 App 容器。

设计边界（第一阶段）：
- App 通过 Unix socket（Docker Compose 内共享卷）把 argv 发给 Runner；
- Runner 只挂载 /projects，不挂 /data，因此看不到 config.yaml / API key；
- Runner 以独立容器运行，cwd 必须位于 --root（默认 /projects）内；
- App 配置了 ORCSY_RUNNER_SOCKET 时 fail closed：Runner 不可用不会回退本地执行；
- 未配置时保持旧的本地 subprocess 行为，单容器/单机升级不受影响。

App 侧执行策略（同样只在配置了 Runner 时生效）：Runner 的边界是「项目代码只在
Runner 内执行」。已经迁入 Runner 的路径——run_command、LSP、CI 门禁（ci_gate）、
合入前重测（premerge）、评测验收（evaluation）——统一经 RunnerClient / run_via_runner
在 Runner 内执行，Runner 不可用时 fail closed（RunnerUnavailable），绝不静默回退到
App 侧。仍未迁移的路径——后台开发服务（dev_server_start）、外部 Harness——一旦在 App
进程里启动项目命令就绕过了这层隔离，所以统一 fail closed（app_side_exec_refusal）；
App 自己的 git 操作也不再执行仓库钩子（_disable_git_hooks）。部署方确认项目可信时，
可用 ORCSY_RUNNER_ALLOW_APP_SIDE_EXEC=1 显式放行，恢复旧行为。

协议是单行 JSON：请求 {action: run|cancel|ping, ...}，响应 {ok, result|error}。
Unix socket 供 Docker 使用；TCP 仅用于本机测试/源码模式的显式启用。
"""

from __future__ import annotations

import json
import os
import signal
import socket
import socketserver
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from orcsy.runtime.logging_setup import get_logger
from orcsy.security.process_guard import cleanup_records, listening_ports, make_record, record_alive

log = get_logger("runner")

MAX_REQUEST_BYTES = 2_000_000
MAX_OUTPUT_BYTES = 2_000_000
DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 600
LSP_IDLE_SECONDS = 1800


class RunnerError(Exception):
    """Runner 协议/执行错误。"""


class RunnerUnavailable(RunnerError):
    """Runner socket 不存在或无法连接；调用方应 fail closed。"""


class AppSideExecRefused(RuntimeError):
    """配置了 Runner 且未显式放行：在 App 进程内执行项目代码的请求被拒绝。"""


@dataclass
class RunnerResult:
    code: int = -1
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    cancelled: bool = False
    error: str = ""
    duration_ms: int = 0
    pid: int = 0
    pgid: int = 0
    ports: list[int] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunnerResult:
        return cls(
            code=int(data.get("code", -1)),
            stdout=str(data.get("stdout") or ""),
            stderr=str(data.get("stderr") or ""),
            timed_out=bool(data.get("timed_out")),
            cancelled=bool(data.get("cancelled")),
            error=str(data.get("error") or ""),
            duration_ms=int(data.get("duration_ms") or 0),
            pid=int(data.get("pid") or 0),
            pgid=int(data.get("pgid") or 0),
            ports=[int(p) for p in (data.get("ports") or []) if str(p).isdigit()],
        )


@dataclass
class _Job:
    proc: subprocess.Popen
    cancelled: bool = False


def _kill_process(proc: subprocess.Popen) -> None:
    """终止 Runner 子进程及其进程组（POSIX）；Windows 退化为单进程。"""
    try:
        if os.name == "posix":
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        else:
            proc.kill()
    except (OSError, ProcessLookupError):
        try:
            proc.kill()
        except OSError:
            pass


def _drain(proc: subprocess.Popen) -> tuple[bytes, bytes]:
    try:
        return proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        return b"", b""


def _decode(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace")
    if len(raw) > MAX_OUTPUT_BYTES:
        text = (text[:MAX_OUTPUT_BYTES]
                + "\n…（Runner 输出过长，已截断）")
    return text


class _Handler(socketserver.StreamRequestHandler):
    def _send(self, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        self.wfile.write(data.encode("utf-8") + b"\n")
        self.wfile.flush()

    def handle(self) -> None:
        runner: RunnerServer = self.server.runner  # type: ignore[attr-defined]
        try:
            raw = self.rfile.readline(MAX_REQUEST_BYTES + 1)
            if not raw:
                return
            if len(raw) > MAX_REQUEST_BYTES:
                self._send({"ok": False, "error": "请求过大"})
                return
            req = json.loads(raw.decode("utf-8"))
            if not isinstance(req, dict):
                self._send({"ok": False, "error": "请求必须是 JSON 对象"})
                return
            action = str(req.get("action") or "").strip().lower()
            if action == "ping":
                self._send({"ok": True, "root": str(runner.root),
                            "jobs": runner.job_count()})
            elif action == "cancel":
                job_id = str(req.get("id") or "")
                self._send({"ok": True, "cancelled": runner.cancel(job_id)})
            elif action == "tx_cleanup":
                self._send({"ok": True,
                            "result": runner.cleanup_transaction(
                                str(req.get("tx") or ""))})
            elif action == "tx_snapshot":
                self._send({"ok": True,
                            "result": runner.snapshot_transaction(
                                str(req.get("tx") or ""))})
            elif action == "run":
                self._send({"ok": True,
                            "result": runner.run_request(req)})
            elif action == "lsp":
                self._send({"ok": True,
                            "result": runner.lsp_request(req)})
            else:
                self._send({"ok": False, "error": f"未知 action：{action}"})
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            self._send({"ok": False, "error": f"请求不是合法 JSON：{e}"})
        except RunnerError as e:
            self._send({"ok": False, "error": str(e)})
        except Exception as e:  # noqa: BLE001 — 单请求失败不能拖垮 Runner
            log.exception("Runner 请求异常")
            self._send({"ok": False, "error": f"Runner 内部错误：{e}"})


class RunnerServer:
    """命令执行服务；一个实例对应一个 socket/TCP 监听器。"""

    def __init__(self, root: str | Path = "/projects", *,
                 socket_path: str | Path | None = None,
                 tcp: tuple[str, int] | None = None) -> None:
        if (socket_path is None) == (tcp is None):
            raise ValueError("socket_path 与 tcp 必须二选一")
        self.root = Path(root).resolve()
        self.jobs: dict[str, _Job] = {}
        self._jobs_lock = threading.Lock()
        # 任务事务 → Runner 内命令进程记录（跨多次 run_command 累积）
        self._tx_records: dict[str, list[dict]] = {}
        # LSP servers are long-lived per (project root, language) and live only
        # inside the Runner container; App talks to them over the same socket.
        self._lsp_sessions: dict[str, Any] = {}
        self._lsp_last_used: dict[str, float] = {}
        self._lsp_lock = threading.Lock()
        self._socket_path = Path(socket_path).resolve() if socket_path else None
        if self._socket_path is not None:
            if not hasattr(socket, "AF_UNIX"):
                raise RunnerError("当前平台不支持 Unix socket，请使用 TCP 测试模式")
            self._socket_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                self._socket_path.parent.chmod(0o700)
            except OSError:
                pass
            if self._socket_path.exists():
                self._socket_path.unlink()
            self._server = socketserver.ThreadingUnixStreamServer(
                str(self._socket_path), _Handler)
            try:
                self._socket_path.chmod(0o600)
            except OSError:
                pass
            self.address: str | tuple[str, int] = str(self._socket_path)
        else:
            host, port = tcp  # type: ignore[misc]
            self._server = socketserver.ThreadingTCPServer((host, port), _Handler)
            self._server.allow_reuse_address = True
            self.address = (host, int(self._server.server_address[1]))
        self._server.daemon_threads = True
        self._server.runner = self  # type: ignore[attr-defined]

    def job_count(self) -> int:
        with self._jobs_lock:
            return len(self.jobs)

    def cancel(self, job_id: str) -> bool:
        with self._jobs_lock:
            job = self.jobs.get(job_id)
        if job is None:
            return False
        job.cancelled = True
        _kill_process(job.proc)
        return True

    def _note_tx_process(self, tx: str, record: dict | None) -> None:
        if not tx or not isinstance(record, dict):
            return
        with self._jobs_lock:
            records = self._tx_records.setdefault(tx, [])
            key = (int(record.get("pid") or 0), str(record.get("start_id") or ""))
            if all((int(r.get("pid") or 0), str(r.get("start_id") or "")) != key
                   for r in records):
                records.append(record)
            # 已退出记录及时裁剪，避免事务长期持有
            self._tx_records[tx] = [r for r in records
                                    if int(r.get("pid") or 0) and record_alive(r)][:100]

    def _prune_tx(self, tx: str) -> None:
        if not tx:
            return
        with self._jobs_lock:
            records = self._tx_records.get(tx)
            if records is not None:
                self._tx_records[tx] = [r for r in records if record_alive(r)]

    def snapshot_transaction(self, tx: str) -> dict:
        with self._jobs_lock:
            records = [dict(r) for r in self._tx_records.get(tx, [])]
        return {"processes": records,
                "ports": sorted(listening_ports(records))}

    def cleanup_transaction(self, tx: str) -> dict:
        with self._jobs_lock:
            records = self._tx_records.pop(tx, [])
        return cleanup_records(records, [])

    def cleanup_all_transactions(self) -> int:
        """Runner 关闭时回收所有任务遗留进程，返回终止数量。"""
        with self._jobs_lock:
            records = [r for items in self._tx_records.values() for r in items]
            self._tx_records.clear()
        return int(cleanup_records(records, []).get("killed") or 0)

    def run_request(self, req: dict) -> dict:
        from orcsy.tools.cmd import check_command_allowed

        command = req.get("command")
        if (not isinstance(command, list) or not command
                or any(not isinstance(x, str) or not x or "\x00" in x
                       for x in command)):
            raise RunnerError("command 必须是非空字符串 argv 数组")
        allowed = req.get("allowed_commands")
        if allowed is not None and not isinstance(allowed, list):
            raise RunnerError("allowed_commands 必须是数组或 null")
        ok, why = check_command_allowed(
            command, [str(x) for x in allowed] if allowed is not None else None)
        if not ok:
            raise RunnerError(why)
        raw_cwd = str(req.get("cwd") or self.root)
        cwd = Path(raw_cwd).resolve()
        try:
            cwd.relative_to(self.root)
        except ValueError as e:
            raise RunnerError(f"cwd 越出 Runner 根目录：{cwd}") from e
        if not cwd.is_dir():
            raise RunnerError(f"cwd 不存在或不是目录：{cwd}")
        try:
            timeout = int(req.get("timeout_seconds") or DEFAULT_TIMEOUT)
        except (TypeError, ValueError) as e:
            raise RunnerError("timeout_seconds 必须是整数") from e
        timeout = max(1, min(timeout, MAX_TIMEOUT))
        env_raw = req.get("env") or {}
        if not isinstance(env_raw, dict):
            raise RunnerError("env 必须是键值对字典")
        extra_env: dict[str, str] = {}
        for k, v in env_raw.items():
            key = str(k)
            value = str(v)
            if not key or "\x00" in key or "\x00" in value:
                raise RunnerError("env 含非法键值")
            extra_env[key] = value

        job_id = str(req.get("id") or uuid.uuid4().hex)
        tx = str(req.get("tx") or "").strip()
        with self._jobs_lock:
            if job_id in self.jobs:
                raise RunnerError(f"job 已存在：{job_id}")
        started = time.monotonic()
        try:
            proc = subprocess.Popen(
                command, cwd=str(cwd),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=False, shell=False,
                env={**os.environ, **extra_env},
                start_new_session=(os.name == "posix"),
            )
        except FileNotFoundError:
            return RunnerResult(code=-1,
                                error=f"命令 {command[0]} 不存在（Runner 环境未安装或不在 PATH）").__dict__
        except OSError as e:
            return RunnerResult(code=-1, error=str(e)).__dict__
        try:
            pgid = os.getpgid(proc.pid) if os.name == "posix" else proc.pid
        except OSError:
            pgid = proc.pid
        job = _Job(proc=proc)
        with self._jobs_lock:
            self.jobs[job_id] = job
        if tx:
            self._note_tx_process(tx, make_record(
                proc.pid, kind="command", pgid=pgid,
                cmd0=Path(command[0]).name))
        timed_out = False
        try:
            deadline = started + timeout
            while True:
                if job.cancelled:
                    _kill_process(proc)
                    stdout, stderr = _drain(proc)
                    return RunnerResult(
                        code=-1, stdout=_decode(stdout), stderr=_decode(stderr),
                        cancelled=True,
                        duration_ms=int((time.monotonic() - started) * 1000),
                        pid=proc.pid,
                        pgid=pgid,
                    ).__dict__
                try:
                    stdout, stderr = proc.communicate(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        timed_out = True
                        _kill_process(proc)
                        stdout, stderr = _drain(proc)
                        break
            cancelled = job.cancelled
            return RunnerResult(
                code=-1 if cancelled else int(
                    proc.returncode if proc.returncode is not None else -1),
                stdout=_decode(stdout), stderr=_decode(stderr),
                timed_out=timed_out and not cancelled,
                cancelled=cancelled,
                duration_ms=int((time.monotonic() - started) * 1000),
                pid=proc.pid,
                pgid=pgid,
            ).__dict__
        finally:
            self._prune_tx(tx)
            with self._jobs_lock:
                self.jobs.pop(job_id, None)

    def lsp_request(self, req: dict) -> dict:
        """Run one LSP query inside the Runner container.

        The session is cached by project root; language servers never run in the
        App container, so they cannot read /data/config.yaml.
        """
        from orcsy.config import LspConfig
        from orcsy.runtime.lsp import LspSession

        method = str(req.get("method") or "").strip().lower()
        if method not in ("definition", "references", "document_symbols",
                          "workspace_symbols", "close"):
            raise RunnerError(f"未知 LSP method：{method}")
        raw_root = str(req.get("root") or "").strip()
        if not raw_root:
            raise RunnerError("LSP root 不能为空")
        root = Path(raw_root).resolve()
        try:
            root.relative_to(self.root)
        except ValueError as e:
            raise RunnerError(f"LSP root 越出 Runner 根目录：{root}") from e
        if not root.is_dir():
            raise RunnerError(f"LSP root 不存在或不是目录：{root}")
        key = str(root)
        with self._lsp_lock:
            now = time.monotonic()
            for stale_key, used_at in list(self._lsp_last_used.items()):
                if now - used_at > LSP_IDLE_SECONDS:
                    stale = self._lsp_sessions.pop(stale_key, None)
                    self._lsp_last_used.pop(stale_key, None)
                    if stale is not None:
                        try:
                            stale.close()
                        except Exception:  # noqa: BLE001 — 空闲回收旁路
                            pass
            session = self._lsp_sessions.get(key)
            if method == "close":
                if session is not None:
                    session.close()
                    self._lsp_sessions.pop(key, None)
                    self._lsp_last_used.pop(key, None)
                return {"closed": bool(session)}
            if session is None:
                try:
                    timeout = max(5, min(int(req.get("timeout_seconds") or 20), 300))
                except (TypeError, ValueError):
                    timeout = 20
                session = LspSession(root, LspConfig(
                    enabled=True, timeout_seconds=timeout,
                    max_results=100, languages=[]), use_runner=False)
                self._lsp_sessions[key] = session
            self._lsp_last_used[key] = now
            language = str(req.get("language") or "").strip() or None
            path = str(req.get("path") or "").strip()
            if method == "definition":
                return session.definition(
                    path, int(req.get("line") or 1), int(req.get("column") or 1),
                    language)
            if method == "references":
                return session.references(
                    path, int(req.get("line") or 1), int(req.get("column") or 1),
                    language)
            if method == "document_symbols":
                return session.document_symbols(path, language)
            return session.workspace_symbols(
                str(req.get("query") or ""), language)

    def close_lsp_sessions(self) -> None:
        with self._lsp_lock:
            for session in self._lsp_sessions.values():
                try:
                    session.close()
                except Exception:  # noqa: BLE001
                    pass
            self._lsp_sessions.clear()
            self._lsp_last_used.clear()

    def serve_forever(self) -> None:
        log.info("Runner 启动：root=%s address=%s", self.root, self.address)
        try:
            self._server.serve_forever()
        finally:
            self._server.server_close()
            if self._socket_path is not None:
                try:
                    self._socket_path.unlink()
                except OSError:
                    pass

    def start_background(self) -> threading.Thread:
        thread = threading.Thread(target=self.serve_forever, daemon=True)
        thread.start()
        return thread

    def shutdown(self) -> None:
        self.close_lsp_sessions()
        with self._jobs_lock:
            jobs = list(self.jobs.values())
        for job in jobs:
            job.cancelled = True
            _kill_process(job.proc)
        self.cleanup_all_transactions()
        self._server.shutdown()


class RunnerClient:
    """App 侧 Runner 客户端；连接失败抛 RunnerUnavailable。"""

    def __init__(self, socket_path: str | Path | None = None,
                 tcp: tuple[str, int] | None = None,
                 timeout: float = 5.0) -> None:
        if (socket_path is None) == (tcp is None):
            raise ValueError("socket_path 与 tcp 必须二选一")
        self.socket_path = str(socket_path) if socket_path is not None else None
        self.tcp = tcp
        self.timeout = timeout

    @property
    def label(self) -> str:
        return self.socket_path or f"{self.tcp[0]}:{self.tcp[1]}"  # type: ignore[index]

    def _connect(self, timeout: float) -> socket.socket:
        try:
            if self.socket_path is not None:
                if not hasattr(socket, "AF_UNIX"):
                    raise RunnerUnavailable("当前平台不支持 Unix socket")
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.settimeout(timeout)
                sock.connect(self.socket_path)
                return sock
            sock = socket.create_connection(self.tcp, timeout=timeout)
            sock.settimeout(timeout)
            return sock
        except (OSError, ValueError) as e:
            raise RunnerUnavailable(f"无法连接 Runner（{self.label}）：{e}") from e

    def _call(self, payload: dict, *, timeout: float) -> dict:
        sock = self._connect(timeout)
        try:
            data = (json.dumps(payload, ensure_ascii=False,
                               separators=(",", ":")) + "\n").encode("utf-8")
            sock.sendall(data)
            reader = sock.makefile("rb")
            try:
                line = reader.readline(MAX_REQUEST_BYTES + 1)
            finally:
                reader.close()
            if not line:
                raise RunnerUnavailable("Runner 连接被关闭")
            if len(line) > MAX_REQUEST_BYTES:
                raise RunnerError("Runner 响应过大")
            resp = json.loads(line.decode("utf-8"))
            if not resp.get("ok"):
                raise RunnerError(str(resp.get("error") or "Runner 返回错误"))
            return resp
        except (OSError, json.JSONDecodeError) as e:
            if isinstance(e, RunnerError):
                raise
            raise RunnerUnavailable(f"Runner 通信失败（{self.label}）：{e}") from e
        finally:
            sock.close()

    def ping(self) -> dict:
        return self._call({"action": "ping"}, timeout=self.timeout)

    def _cancel(self, job_id: str) -> None:
        try:
            self._call({"action": "cancel", "id": job_id}, timeout=3.0)
        except RunnerError:
            pass

    def run(self, command: list[str], *, cwd: str | Path, timeout: int,
            env: dict[str, str] | None = None,
            allowed_commands: list[str] | None = None,
            stop_event: object | None = None,
            transaction_id: str = "") -> RunnerResult:
        job_id = uuid.uuid4().hex
        payload = {
            "action": "run",
            "id": job_id,
            "command": command,
            "cwd": str(cwd),
            "timeout_seconds": int(timeout),
            "env": dict(env or {}),
            "allowed_commands": allowed_commands,
            "tx": str(transaction_id or ""),
        }
        if stop_event is not None and getattr(stop_event, "is_set", lambda: False)():
            return RunnerResult(cancelled=True)
        watcher: threading.Thread | None = None
        if stop_event is not None:
            watcher = threading.Thread(
                target=self._watch_stop, args=(job_id, stop_event), daemon=True)
            watcher.start()
        try:
            resp = self._call(payload, timeout=max(self.timeout, timeout + 15))
        finally:
            if watcher is not None:
                watcher.join(timeout=0.2)
        return RunnerResult.from_dict(resp.get("result") or {})

    def cleanup_transaction(self, transaction_id: str) -> dict:
        """清理 Runner 内某任务事务登记的后台进程；Runner 不可用时返回空结果。"""
        tx = str(transaction_id or "")
        if not tx:
            return {"killed": 0, "ports_released": 0, "ports": []}
        try:
            resp = self._call({"action": "tx_cleanup", "tx": tx},
                              timeout=self.timeout)
        except RunnerError:
            return {"killed": 0, "ports_released": 0, "ports": []}
        result = resp.get("result")
        return result if isinstance(result, dict) else {
            "killed": 0, "ports_released": 0, "ports": []}

    def snapshot_transaction(self, transaction_id: str) -> dict:
        tx = str(transaction_id or "")
        if not tx:
            return {"processes": [], "ports": []}
        try:
            resp = self._call({"action": "tx_snapshot", "tx": tx},
                              timeout=self.timeout)
        except RunnerError:
            return {"processes": [], "ports": []}
        result = resp.get("result")
        return result if isinstance(result, dict) else {"processes": [], "ports": []}

    def lsp(self, *, root: str | Path, method: str,
            path: str = "", line: int = 1, column: int = 1,
            language: str | None = None, query: str = "",
            timeout: int = 20) -> Any:
        """语义查询走 Runner；Runner 不可用时 fail closed。"""
        payload = {
            "action": "lsp",
            "root": str(root),
            "method": str(method),
            "path": str(path),
            "line": int(line),
            "column": int(column),
            "language": str(language or ""),
            "query": str(query),
            "timeout_seconds": int(timeout),
        }
        resp = self._call(payload, timeout=max(self.timeout, timeout + 15))
        result = resp.get("result")
        if not isinstance(result, (dict, list)):
            raise RunnerError("Runner LSP 返回格式错误")
        return result

    def _watch_stop(self, job_id: str, stop_event: object) -> None:
        while not getattr(stop_event, "is_set", lambda: True)():
            if getattr(stop_event, "wait", None) is not None:
                if stop_event.wait(0.2):  # type: ignore[attr-defined]
                    break
            else:
                time.sleep(0.2)
        self._cancel(job_id)


def _truncate_runner_output(text: str, limit: int) -> str:
    """按字节上限截断 Runner 输出，并附截断提示。"""
    if limit <= 0 or len(text.encode("utf-8")) <= limit:
        return text
    return text[:limit] + "\n…（Runner 输出过长，已截断）"


def run_via_runner(command: list[str], *, cwd: str | Path, timeout: int,
                   env: dict[str, str] | None = None,
                   allowed_commands: list[str] | None = None,
                   stop_event: object | None = None,
                   transaction_id: str = "",
                   max_output_bytes: int = MAX_OUTPUT_BYTES) -> RunnerResult:
    """按当前全局 Runner 配置执行 argv；未配置或不可用时抛 RunnerUnavailable。

    供 CI 门禁、合入前重测、评测验收等已迁入 Runner 的路径复用：命令在 Runner
    的 /projects 边界内执行，输出按 max_output_bytes 截断，stop_event 会转发为
    cancel 请求；任何失败都不回退 App 侧执行（fail closed）。
    """
    client = get_runner()
    if client is None:
        raise RunnerUnavailable("未配置 Runner（ORCSY_RUNNER_SOCKET 为空）")
    result = client.run(
        command, cwd=cwd, timeout=timeout, env=env,
        allowed_commands=allowed_commands, stop_event=stop_event,
        transaction_id=transaction_id)
    if max_output_bytes and max_output_bytes > 0:
        result.stdout = _truncate_runner_output(result.stdout, max_output_bytes)
        result.stderr = _truncate_runner_output(result.stderr, max_output_bytes)
    return result


_CLIENT: RunnerClient | None = None
_CLIENT_LOCK = threading.Lock()
_HEALTH_CACHE: dict[str, Any] | None = None
_HEALTH_AT = 0.0
_HEALTH_LOCK = threading.Lock()


def runner_health(*, max_age: float = 15.0,
                  refresh: bool = False) -> dict[str, Any]:
    """Cached Runner health for /api/state; never blocks the dashboard for 5s."""
    global _HEALTH_AT, _HEALTH_CACHE
    client = get_runner()
    if client is None:
        return {
            "configured": False, "available": None, "mode": "local",
            "label": "", "root": "", "jobs": 0, "latency_ms": 0,
            "error": "", "checked_at": 0.0, "app_side_exec": "",
        }
    with _HEALTH_LOCK:
        now = time.monotonic()
        if (not refresh and _HEALTH_CACHE is not None
                and _HEALTH_CACHE.get("label") == client.label
                and now - _HEALTH_AT <= max_age):
            return dict(_HEALTH_CACHE)
        started = time.monotonic()
        try:
            resp = client._call({"action": "ping"}, timeout=1.5)
            result = {
                "configured": True, "available": True, "mode": "runner",
                "label": client.label, "root": str(resp.get("root") or ""),
                "jobs": int(resp.get("jobs") or 0),
                "latency_ms": int((time.monotonic() - started) * 1000),
                "error": "", "checked_at": time.time(),
                "app_side_exec": _app_side_exec_state(),
            }
        except Exception as e:  # noqa: BLE001 — 健康检查不能影响看板
            result = {
                "configured": True, "available": False, "mode": "runner",
                "label": client.label, "root": "", "jobs": 0,
                "latency_ms": int((time.monotonic() - started) * 1000),
                "error": str(e), "checked_at": time.time(),
                "app_side_exec": _app_side_exec_state(),
            }
        _HEALTH_CACHE = dict(result)
        _HEALTH_AT = time.monotonic()
        return result


# ---- App 侧执行策略：配置了 Runner 时，项目代码不得留在 App 进程内执行 ----

# 部署方显式承认「项目代码可以留在 App 进程内执行」的开关；未设置 = 一律拒绝
_APP_SIDE_EXEC_ENV = "ORCSY_RUNNER_ALLOW_APP_SIDE_EXEC"
_TRUTHY = ("1", "true", "yes", "on")
_EMPTY_HOOKS_DIR: str | None = None


def app_side_exec_allowed() -> bool:
    """Runner 模式下是否显式允许项目命令留在 App 进程内执行（默认否）。"""
    return os.environ.get(_APP_SIDE_EXEC_ENV, "").strip().lower() in _TRUTHY


def app_side_exec_refusal(what: str) -> str:
    """配置了 Runner 且未显式放行时返回拒绝原因（调用方原样回报），否则返回空串。"""
    if get_runner() is None or app_side_exec_allowed():
        return ""
    return (
        f"已配置 Runner，{what}不会在 App 进程内执行：项目命令在 App 侧运行会绕过 Runner"
        " 隔离（可读取 App 的配置与凭据），本次未执行。如确认项目可信并接受该风险，"
        f"可在部署环境显式设置 {_APP_SIDE_EXEC_ENV}=1 放行。")


def _app_side_exec_state() -> str:
    """看板展示用：allowed / denied；本地模式为空串。"""
    if get_runner() is None:
        return ""
    return "allowed" if app_side_exec_allowed() else "denied"


def _empty_hooks_dir() -> str:
    """一个保证存在且为空的目录，用作 core.hooksPath。"""
    global _EMPTY_HOOKS_DIR
    if _EMPTY_HOOKS_DIR is None or not Path(_EMPTY_HOOKS_DIR).is_dir():
        _EMPTY_HOOKS_DIR = tempfile.mkdtemp(prefix="orcsy-no-hooks-")
    return _EMPTY_HOOKS_DIR


def _disable_git_hooks() -> None:
    """让本进程派生的所有 git 命令都不执行仓库钩子（幂等）。

    App 与 Runner 挂的是同一份仓库：Runner 里的 npm install 之类会写 .git/hooks 或
    core.hooksPath（husky、pre-commit 框架），App 随后的 commit / merge / worktree add
    就会在 App 容器里跑起项目脚本。GIT_CONFIG_* 环境变量等同于 -c，优先级高于仓库
    级配置，仓库自己设的 hooksPath 压不过它。
    """
    hooks_dir = _empty_hooks_dir()
    try:
        count = int(os.environ.get("GIT_CONFIG_COUNT") or 0)
    except ValueError:
        count = 0
    for i in range(count):
        if (os.environ.get(f"GIT_CONFIG_KEY_{i}") == "core.hooksPath"
                and os.environ.get(f"GIT_CONFIG_VALUE_{i}") == hooks_dir):
            return
    os.environ[f"GIT_CONFIG_KEY_{count}"] = "core.hooksPath"
    os.environ[f"GIT_CONFIG_VALUE_{count}"] = hooks_dir
    os.environ["GIT_CONFIG_COUNT"] = str(count + 1)


def _apply_app_side_policy(client: RunnerClient | None) -> None:
    """按当前 Runner 配置应用 App 侧执行策略；本地模式不改任何东西。

    调用方已持有 _CLIENT_LOCK，所以直接收 client，不要再经 get_runner()（锁不可重入）。
    """
    if client is not None and not app_side_exec_allowed():
        _disable_git_hooks()


def configure_from_env() -> RunnerClient | None:
    """按 ORCSY_RUNNER_SOCKET 配置全局客户端；未设置 = 保持本地模式。"""
    global _CLIENT
    path = os.environ.get("ORCSY_RUNNER_SOCKET", "").strip()
    with _CLIENT_LOCK:
        _CLIENT = RunnerClient(socket_path=path) if path else None
        _apply_app_side_policy(_CLIENT)
        return _CLIENT


def get_runner() -> RunnerClient | None:
    with _CLIENT_LOCK:
        return _CLIENT


def set_runner_for_tests(client: RunnerClient | None) -> None:
    global _CLIENT
    with _CLIENT_LOCK:
        _CLIENT = client
        _apply_app_side_policy(_CLIENT)


def serve(socket_path: str | Path | None = None,
          tcp: tuple[str, int] | None = None,
          root: str | Path = "/projects") -> None:
    server = RunnerServer(root=root, socket_path=socket_path, tcp=tcp)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()


__all__ = [
    "AppSideExecRefused",
    "RunnerClient",
    "RunnerError",
    "RunnerResult",
    "RunnerServer",
    "RunnerUnavailable",
    "app_side_exec_allowed",
    "app_side_exec_refusal",
    "configure_from_env",
    "get_runner",
    "run_via_runner",
    "runner_health",
    "serve",
    "set_runner_for_tests",
]
