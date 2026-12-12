"""最小权限执行层（SEC-03）自检：环境净化、沙箱前缀、配置往返、run_command 集成。

运行：uv run python tests/test_exec_sandbox.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.config import ExecSandboxConfig, load_config, save_config, validate_exec_sandbox
from orcsy.tools import ToolContext
from orcsy.tools_cmd import _augmented_env, _scrub_sensitive_env, apply_command_sandbox, tool_run_command


def check_config() -> None:
    sandbox = validate_exec_sandbox({
        "enabled": True, "scrub_env": True,
        "env_deny_patterns": ["*KEY*"], "env_allow": ["MY_KEY_ALLOWED"],
        "command_prefix": ["bwrap", "--unshare-net"],
    })
    assert sandbox.enabled and sandbox.command_prefix == ["bwrap", "--unshare-net"]
    assert validate_exec_sandbox(None).enabled is False
    for bad in ({"command_prefix": "bwrap"}, {"env_deny_patterns": ["", "x"]},
                {"enabled": "yes"}):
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
            "exec_sandbox:\n  enabled: true\n  command_prefix: [bwrap, --unshare-net]\n"
            "projects:\n  - name: demo\n"
            f"    path: {str(root / 'p').replace(chr(92), '/')}\n",
            encoding="utf-8")
        cfg = load_config(path, require_api_key=False)
        assert cfg.exec_sandbox.enabled
        save_config(cfg)
        again = load_config(path, require_api_key=False)
        assert again.exec_sandbox.command_prefix == ["bwrap", "--unshare-net"]
    print("① 配置校验 / 加载保存往返 ✅")


def check_scrub() -> None:
    env = {"PATH": "/bin", "MY_API_KEY": "secret", "GITHUB_TOKEN": "t",
           "SAFE_VAR": "1", "MY_KEY_ALLOWED": "keep"}
    sandbox = ExecSandboxConfig(enabled=True, env_allow=["MY_KEY_ALLOWED"],
                                env_deny_patterns=["*KEY*", "*TOKEN*", "*SECRET*"])
    removed = _scrub_sensitive_env(env, sandbox)
    assert "MY_API_KEY" in removed and "GITHUB_TOKEN" in removed
    assert "MY_API_KEY" not in env and "GITHUB_TOKEN" not in env
    assert env["PATH"] == "/bin" and env["SAFE_VAR"] == "1"
    assert env["MY_KEY_ALLOWED"] == "keep"

    with tempfile.TemporaryDirectory() as tmp:
        ctx = ToolContext(root=Path(tmp), sandbox=sandbox)
        with mock.patch.dict("os.environ", {"MY_SECRET": "top-secret", "SAFE": "ok"},
                             clear=False):
            out = _augmented_env(ctx)
        assert "MY_SECRET" not in out and out.get("SAFE") == "ok"
    print("② 敏感环境变量净化（系统必需变量与 env_allow 保留）✅")


def check_prefix_and_recorder() -> None:
    events: list[dict] = []

    class Rec:
        def event(self, kind, **data):
            events.append({"kind": kind, **data})

    with tempfile.TemporaryDirectory() as tmp:
        ctx = ToolContext(root=Path(tmp), run_recorder=Rec(),
                          sandbox=ExecSandboxConfig(
                              enabled=True, command_prefix=["bwrap", "--unshare-net"]))
        assert apply_command_sandbox(ctx, ["git", "status"]) == [
            "bwrap", "--unshare-net", "git", "status"]
        assert any(e.get("action") == "sandbox_prefix" for e in events)
        # 关闭时不改命令
        ctx2 = ToolContext(root=Path(tmp), sandbox=ExecSandboxConfig(enabled=False))
        assert apply_command_sandbox(ctx2, ["git", "status"]) == ["git", "status"]
    print("③ 沙箱前缀与安全事件 ✅")


def check_run_command_integration() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        sandbox = ExecSandboxConfig(enabled=True, scrub_env=True,
                                    env_deny_patterns=["*SECRET*"])
        ctx = ToolContext(root=root, allowed_commands=["python"], sandbox=sandbox)
        with mock.patch.dict("os.environ", {"MY_SECRET": "leak-me"}, clear=False):
            out = tool_run_command(ctx, {
                "command": [sys.executable, "-c",
                            "import os; print(os.environ.get('MY_SECRET', 'MISSING'))"],
                "timeout_seconds": 30})
        assert "MISSING" in out and "leak-me" not in out, out
    print("④ run_command 集成：子进程拿不到敏感环境变量 ✅")


def main() -> int:
    check_config()
    check_scrub()
    check_prefix_and_recorder()
    check_run_command_integration()
    print("\n最小权限执行层（SEC-03）全部自检通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
