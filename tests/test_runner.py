"""Runner 命令执行服务自检：TCP 本地回环，覆盖执行/超时/取消/根目录限制。"""

from __future__ import annotations

import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

from orcsy.config import LspConfig
from orcsy.runtime.lsp import LspError, LspSession
from orcsy.runtime.runner import (
    RunnerClient,
    RunnerError,
    RunnerServer,
    RunnerUnavailable,
    runner_health,
    set_runner_for_tests,
)
from orcsy.tools import ToolContext
from orcsy.tools.cmd import tool_run_command


def check_runner() -> None:
    root = Path(tempfile.mkdtemp(prefix="orcsy-runner-"))
    try:
        server = RunnerServer(root=root, tcp=("127.0.0.1", 5312))
    except OSError:
        # CI machines may already use 5312; fall back to an OS-assigned loopback port.
        server = RunnerServer(root=root, tcp=("127.0.0.1", 0))
    server.start_background()
    client = RunnerClient(tcp=server.address)  # type: ignore[arg-type]
    try:
        result = client.run(
            [sys.executable, "-c", "print('RUNNER_OK')"],
            cwd=root, timeout=10, allowed_commands=["python"])
        assert result.code == 0 and "RUNNER_OK" in result.stdout, result
        assert not result.timed_out and not result.cancelled

        result = client.run(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            cwd=root, timeout=1, allowed_commands=["python"])
        assert result.timed_out, result

        stop = threading.Event()
        threading.Timer(0.5, stop.set).start()
        result = client.run(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            cwd=root, timeout=20, allowed_commands=["python"],
            stop_event=stop)
        assert result.cancelled, result

        # 任务事务：Runner 内命令派生的后台进程按 tx 登记，tx_cleanup 回收
        box: dict = {}

        def _tx_run() -> None:
            box["result"] = client.run(
                [sys.executable, "-c",
                 "import subprocess,sys,time; "
                 "subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']); "
                 "time.sleep(60)"],
                cwd=root, timeout=30, allowed_commands=["python"],
                transaction_id="tx-test")

        thread = threading.Thread(target=_tx_run, daemon=True)
        thread.start()
        time.sleep(1.5)
        snapshot = client.snapshot_transaction("tx-test")
        assert snapshot["processes"], snapshot
        cleaned = client.cleanup_transaction("tx-test")
        assert cleaned["killed"] >= 1, cleaned
        thread.join(timeout=20)
        assert not thread.is_alive(), "tx_cleanup 后 Runner 命令应结束"
        assert client.snapshot_transaction("tx-test")["processes"] == []

        try:
            client.run(
                [sys.executable, "-c", "print(1)"],
                cwd=root.parent, timeout=5, allowed_commands=["python"])
            raise AssertionError("cwd 越出 root 应被拒绝")
        except RunnerError:
            pass

        # 配置了 Runner 时 run_command 必须走 Runner，且不落回本地
        set_runner_for_tests(client)
        try:
            ctx = ToolContext(root=root)
            out = tool_run_command(ctx, {
                "command": [sys.executable, "-c", "print('VIA_RUNNER')"],
                "timeout_seconds": 10,
            })
            assert "退出码 0" in out and "VIA_RUNNER" in out, out

            # LSP 语义查询也必须走 Runner（Runner 内 server，不落 App）
            (root / "a.py").write_text(
                """def foo():
    return 1

x = foo()
""", encoding="utf-8")
            lsp = LspSession(root, LspConfig(enabled=True, languages=["python"]))
            try:
                defs = lsp.definition("a.py", 4, 5)
                assert defs and defs[0]["path"] == "a.py" and defs[0]["line"] == 1, defs
                refs = lsp.references("a.py", 1, 5)
                assert len(refs) >= 2, refs
                syms = lsp.document_symbols("a.py")
                assert any(s["name"] == "foo" for s in syms), syms
            finally:
                lsp.close()
            health = runner_health(refresh=True)
            assert health["configured"] and health["available"] is True, health
            assert health["jobs"] >= 0 and health["label"], health
            health_cached = runner_health()
            assert health_cached["checked_at"] == health["checked_at"], health_cached
        finally:
            set_runner_for_tests(None)

        # 连接失败必须 fail closed，不能静默本地执行
        bad = RunnerClient(tcp=("127.0.0.1", 1), timeout=0.5)
        set_runner_for_tests(bad)
        try:
            out = tool_run_command(ToolContext(root=root), {
                "command": [sys.executable, "-c", "print('SHOULD_NOT_RUN')"],
                "timeout_seconds": 5,
            })
            assert "Runner 不可用" in out, out
            assert "SHOULD_NOT_RUN" not in out, out
            # LSP 同样 fail closed，不在 App 本地起 server
            try:
                LspSession(root, LspConfig(enabled=True, languages=["python"])).definition(
                    "a.py", 1, 5)
            except LspError as e:
                assert "Runner 不可用" in str(e), e
            else:
                raise AssertionError("Runner 不可用时 LSP 应 fail closed")
            health = runner_health(refresh=True)
            assert health["configured"] and health["available"] is False, health
            assert "Runner" in health["error"] or health["error"], health
        finally:
            set_runner_for_tests(None)
            health = runner_health(refresh=True)
            assert health["configured"] is False and health["available"] is None, health
        print("ok: Runner 执行/超时/取消/根目录/run_command/LSP/fail closed")
    finally:
        server.shutdown()
        shutil.rmtree(root, ignore_errors=True)


def check_unavailable() -> None:
    try:
        RunnerClient(tcp=("127.0.0.1", 1), timeout=0.5).ping()
        raise AssertionError("不可用 Runner 应抛 RunnerUnavailable")
    except RunnerUnavailable:
        pass
    print("ok: Runner 不可用明确报错")


def main() -> int:
    _stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(_stdout_reconfigure):
        _stdout_reconfigure(encoding="utf-8", errors="replace")
    check_unavailable()
    check_runner()
    print("\nRunner 自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
