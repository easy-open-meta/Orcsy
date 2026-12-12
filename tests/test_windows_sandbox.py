"""Windows AppContainer 本地沙箱（SEC-06）自检。

运行：uv run python tests/test_windows_sandbox.py
Windows 上会真实创建/删除临时 AppContainer profile，并验证用户目录不可读；
非 Windows 或缺少 AppContainer/管理员权限时只做配置与 fail-closed 检查。
"""

from __future__ import annotations

import os
import secrets
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.config import (
    ExecSandboxConfig, WindowsSandboxConfig, load_config, save_config,
    validate_exec_sandbox,
)
from orcsy.process_guard import isolation_level
from orcsy.tools import ToolContext
from orcsy.tools_cmd import tool_run_command, windows_sandbox_enabled
from orcsy.windows_sandbox import SandboxResult, delete_profile, run_as_appcontainer


def _profile() -> str:
    return "OrcsySbxTest" + secrets.token_hex(4)


def _cfg(profile: str) -> ExecSandboxConfig:
    return ExecSandboxConfig(
        enabled=True,
        windows=WindowsSandboxConfig(enabled=True, profile=profile))


def check_config() -> None:
    cfg = validate_exec_sandbox({
        "enabled": True,
        "windows": {
            "enabled": True, "profile": "OrcsySandbox",
            "grant_project_acl": True, "grant_paths": ["C:/Python312"],
            "job_memory_mb": 1024, "job_process_limit": 32,
        },
    })
    assert cfg.windows.enabled and cfg.windows.job_memory_mb == 1024
    assert cfg.windows.grant_paths == ["C:/Python312"]
    assert validate_exec_sandbox(None).windows.enabled is False
    for bad in (
        {"windows": {"enabled": "yes"}},
        {"windows": {"profile": "bad name"}},
        {"windows": {"grant_paths": [""]}},
        {"windows": {"job_memory_mb": -1}},
        {"windows": {"job_process_limit": 10001}},
    ):
        try:
            validate_exec_sandbox(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"应报错：{bad}")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "p").mkdir()
        path = root / "config.yaml"
        path.write_text(
            "config_version: 3\n"
            "llm:\n  api_key: k\n  base_url: http://localhost:9\n  model: m\n"
            "exec_sandbox:\n"
            "  enabled: true\n"
            "  windows:\n"
            "    enabled: true\n"
            "    profile: OrcsySandbox\n"
            "    grant_paths: [C:/Python312]\n"
            "    job_memory_mb: 512\n"
            "projects:\n  - name: demo\n"
            f"    path: {str(root / 'p').replace(chr(92), '/')}\n",
            encoding="utf-8")
        cfg = load_config(path, require_api_key=False)
        assert cfg.exec_sandbox.windows.enabled
        assert cfg.exec_sandbox.windows.grant_paths == ["C:/Python312"]
        save_config(cfg)
        again = load_config(path, require_api_key=False)
        assert again.exec_sandbox.windows.profile == "OrcsySandbox"
        assert again.exec_sandbox.windows.job_memory_mb == 512

    assert windows_sandbox_enabled(_cfg("X")) is (os.name == "nt")
    assert windows_sandbox_enabled(ExecSandboxConfig(enabled=True)) is False
    if os.name == "nt":
        assert isolation_level(_cfg("X")) == "appcontainer"
    print("① Windows 沙箱配置校验/往返/fail-closed 开关 ✅")


def check_fail_closed_branch() -> None:
    if os.name != "nt":
        print("② 跳过：非 Windows 不执行 fail-closed 分支")
        return
    with tempfile.TemporaryDirectory() as tmp:
        ctx = ToolContext(root=Path(tmp), allowed_commands=["cmd"], sandbox=_cfg("X"))
        fake = SandboxResult(error="模拟权限不足")
        with mock.patch("orcsy.windows_sandbox.run_as_appcontainer", return_value=fake):
            out = tool_run_command(ctx, {"command": ["cmd.exe", "/c", "echo LOCAL"],
                                         "timeout_seconds": 5})
        assert "沙箱不可用" in out and "未执行" in out, out
        assert "LOCAL" not in out, out
    print("② AppContainer 不可用时 fail closed，不回退同用户执行 ✅")


def _integration() -> bool:
    if os.name != "nt":
        print("③ 跳过：非 Windows 不执行 AppContainer 集成")
        return True
    profile = _profile()
    root = Path(tempfile.mkdtemp(prefix="orcsy-sbx-test-"))
    project = root / "project"
    project.mkdir()
    (project / "ok.txt").write_text("project-visible", encoding="utf-8")
    secret = Path.home() / "AppData" / "Local" / "orcsy-sbx-test-secret.txt"
    secret.write_text("USER-SECRET", encoding="utf-8")
    cfg = WindowsSandboxConfig(enabled=True, profile=profile)
    try:
        cmd = f'type {secret} & echo --- & type {project / "ok.txt"}'
        res = run_as_appcontainer(
            ["cmd.exe", "/d", "/c", cmd], cwd=project, timeout=20, config=cfg)
        if res.error and ("管理员" in res.error or "AppContainer" in res.error
                          or "权限" in res.error):
            print("③ 跳过：当前环境无法启用 AppContainer：", res.error[:160])
            return True
        assert not res.error, res.error
        assert "project-visible" in res.stdout, res.stdout
        assert "USER-SECRET" not in res.stdout, res.stdout
        assert list(project.glob(".orcsy-sandbox/*")) == []

        stop = threading.Event()
        threading.Timer(0.5, stop.set).start()
        started = time.monotonic()
        res2 = run_as_appcontainer(
            ["powershell.exe", "-NoProfile", "-NonInteractive",
             "-Command", "Start-Sleep -Seconds 10"],
            cwd=project, timeout=10, stop_event=stop, config=cfg)
        assert res2.cancelled, res2
        assert time.monotonic() - started < 5, "停止信号响应过慢"

        ctx = ToolContext(root=project, allowed_commands=["cmd"],
                          sandbox=_cfg(profile))
        out = tool_run_command(ctx, {"command": ["cmd.exe", "/d", "/c", "echo via-tool"],
                                     "timeout_seconds": 10})
        assert "via-tool" in out, out
        print("③ AppContainer 隔离：用户目录不可读 / 项目可读写 / 停止 / run_command 集成 ✅")
        return True
    finally:
        secret.unlink(missing_ok=True)
        delete_profile(profile)
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    check_config()
    check_fail_closed_branch()
    _integration()
    print("\nWindows AppContainer 沙箱（SEC-06）自检完成 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
