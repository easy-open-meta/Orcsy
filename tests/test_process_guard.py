"""SEC-01 进程/端口事务原语自检：进程组清理、端口释放、身份校验、隔离级别。

运行：uv run python tests/test_process_guard.py
"""

from __future__ import annotations

import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.runtime.runner import RunnerClient, set_runner_for_tests
from orcsy.security.process_guard import (
    cleanup_records,
    isolation_level,
    kill_records,
    listening_ports,
    make_record,
    port_closed,
    record_alive,
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_open(port: int, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not port_closed(port):
            return True
        time.sleep(0.1)
    return False


def check_isolation_level() -> None:
    assert isolation_level(None) == "worktree"
    sandbox = SimpleNamespace(enabled=True, command_prefix=["bwrap", "--"])
    assert isolation_level(sandbox) == "command_prefix"
    set_runner_for_tests(RunnerClient(tcp=("127.0.0.1", 1), timeout=0.1))
    try:
        assert isolation_level(sandbox) == "runner"
    finally:
        set_runner_for_tests(None)
    print("① 隔离级别：worktree / command_prefix / runner ✅")


def check_process_cleanup() -> None:
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(port)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=str(Path(tempfile.gettempdir())))
    try:
        assert _wait_open(port), f"测试服务未监听：{port}"
        record = make_record(proc.pid, kind="service", cmd0="python")
        assert record is not None and record_alive(record), record
        assert port in listening_ports([record]), (port, listening_ports([record]))

        result = cleanup_records([record], [port])
        assert result["killed"] >= 1, result
        assert result["ports_released"] >= 1, result
        assert port_closed(port), f"回滚后端口仍开放：{port}"
        proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
    print("② 进程组清理：监听服务被终止、端口释放、计数正确 ✅")


def check_stale_identity() -> None:
    if sys.platform == "win32":
        print("③ 陈旧身份校验：Windows 跳过（无 starttime 校验）")
        return
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(port)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert _wait_open(port), f"测试服务未监听：{port}"
        record = make_record(proc.pid, kind="service")
        assert record is not None
        stale = dict(record, start_id="0")  # 模拟 PID 复用：starttime 不匹配
        assert not record_alive(stale)
        assert kill_records([stale]) == 0, "身份不匹配时不得杀进程"
        assert proc.poll() is None, "无关进程被误杀"
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)
    print("③ 陈旧身份校验：starttime 不匹配时拒绝终止 ✅")


def main() -> int:
    check_isolation_level()
    check_process_cleanup()
    check_stale_identity()
    print("\nSEC-01 进程/端口事务原语自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
