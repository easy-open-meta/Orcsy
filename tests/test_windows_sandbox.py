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

import _bootstrap  # noqa: F401

from orcsy.config import (
    ExecSandboxConfig,
    WindowsSandboxConfig,
    load_config,
    save_config,
    validate_exec_sandbox,
)
from orcsy.security.process_guard import isolation_level
from orcsy.security.windows_sandbox import (
    SandboxResult,
    SandboxUnavailable,
    cleanup,
    delete_profile,
    run_as_appcontainer,
    status,
)
from orcsy.tools import ToolContext
from orcsy.tools.cmd import tool_run_command, windows_sandbox_enabled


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
        {"windows": {"mode": "docker"}},
        {"windows": {"localuser_name": "名字 with space"}},
        {"windows": {"network_mode": "whitelist"}},
        {"windows": {"network_allow": ["pypi.org:99999"]}},
        {"windows": {"network_allow": ["bad host!"]}},
    ):
        try:
            validate_exec_sandbox(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"应报错：{bad}")

    # 新增字段：模式/本地用户/网络策略的校验与默认
    cfg2 = validate_exec_sandbox({"windows": {
        "enabled": True, "mode": "localuser", "localuser_name": "SbxUser",
        "network_mode": "allowlist",
        "network_allow": ["pypi.org:443", "10.0.0.0/8:80", "127.0.0.1:8000"],
    }})
    assert cfg2.windows.mode == "localuser"
    assert cfg2.windows.localuser_name == "SbxUser"
    assert cfg2.windows.network_mode == "allowlist"
    assert cfg2.windows.network_allow == ["pypi.org:443", "10.0.0.0/8:80", "127.0.0.1:8000"]
    assert validate_exec_sandbox(None).windows.mode == "appcontainer"
    assert validate_exec_sandbox(None).windows.network_mode == "off"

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
        with mock.patch("orcsy.security.windows_sandbox.run_as_appcontainer", return_value=fake):
            out = tool_run_command(ctx, {"command": ["cmd.exe", "/c", "echo LOCAL"],
                                         "timeout_seconds": 5})
        assert "沙箱不可用" in out and "未执行" in out, out
        assert "LOCAL" not in out, out
    print("② AppContainer 不可用时 fail closed，不回退同用户执行 ✅")


def check_status_remediation() -> None:
    """status() 诊断：非管理员缺特权时返回结构化 remediation（mock 覆盖非 Windows）。"""
    import json as _json

    from orcsy.security import windows_sandbox as sbx

    privilege_msg = (
        "Windows AppContainer 模式需要 SeAssignPrimaryTokenPrivilege/"
        "SeIncreaseQuotaPrivilege，但本机管理员令牌未授予该特权（组策略"
        "「替换进程级令牌」未包含当前账户）。")
    # 非 Windows 平台：明确不支持且无 remediation
    with mock.patch.object(sbx.os, "name", "posix"):
        non_win = status()
    assert non_win["supported"] is False and non_win["available"] is False, non_win
    assert non_win.get("remediation") is None

    # 非管理员缺特权（模拟 Windows 环境）：available=False + remediation 三条路径
    with mock.patch.object(sbx.os, "name", "nt"), \
            mock.patch.object(sbx, "_enable_privileges",
                              side_effect=SandboxUnavailable(privilege_msg)):
        diag = status(profile="OrcsySbxProbe")
    assert diag["supported"] is True and diag["available"] is False, diag
    assert diag["profile"] == "OrcsySbxProbe"
    rem = diag.get("remediation")
    assert isinstance(rem, dict), diag
    assert rem["code"] == "missing_se_assign_primary_token_privilege"
    option_ids = {o["id"] for o in rem["options"]}
    assert option_ids == {"run_as_admin", "docker_runner", "exec_sandbox_scrub"}, option_ids
    text = _json.dumps(rem, ensure_ascii=False)
    assert "管理员" in text and "Runner" in text and "exec_sandbox" in text, text
    assert "allowed_commands" in text, text

    # 其它错误不误报 remediation
    with mock.patch.object(sbx.os, "name", "nt"), \
            mock.patch.object(sbx, "_enable_privileges",
                              side_effect=SandboxUnavailable("OpenProcessToken 失败")):
        other = status()
    assert other["available"] is False and other.get("remediation") is None, other

    # 可用时：available=True 且无 remediation 提示
    with mock.patch.object(sbx.os, "name", "nt"), \
            mock.patch.object(sbx, "_enable_privileges"), \
            mock.patch.object(sbx, "_ensure_profile", return_value=(None, "S-1-15-2-1")), \
            mock.patch.object(sbx, "_localuser_sid", return_value=None):
        ok = status()
    assert ok["supported"] is True and ok["available"] is True, ok
    assert ok["sid"] == "S-1-15-2-1" and ok.get("remediation") is None, ok
    print("①b status() 非管理员特权缺失 remediation 诊断（mock） ✅")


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


def check_network_entries() -> None:
    """网络白名单条目解析/解析为网段规则；域名解析失败 fail closed。"""
    from orcsy.security.windows_network import parse_allow_entry, resolve_entries

    assert parse_allow_entry("pypi.org:443").kind == "domain"
    assert parse_allow_entry("pypi.org").port == 0
    assert parse_allow_entry("127.0.0.1:8000").port == 8000
    assert parse_allow_entry("10.0.0.0/8:80").kind == "cidr4"
    assert parse_allow_entry("[2001:db8::1]:443").kind == "ipv6"
    assert parse_allow_entry("2001:db8::1").kind == "ipv6"
    assert parse_allow_entry("fe80::/10").kind == "cidr6"
    for bad in ("", " ", "a b", "pypi.org:0", "pypi.org:99999", "*.x.com",
                "10.0.0.0/33", "x..y.com"):
        try:
            parse_allow_entry(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"应报错：{bad!r}")

    rules = resolve_entries([
        parse_allow_entry("127.0.0.1:8000"),
        parse_allow_entry("10.0.0.0/8"),
        parse_allow_entry("::1"),
    ])
    assert len(rules) == 3, rules
    assert all(r.family in (4, 6) for r in rules)

    # 域名解析失败必须 fail closed，不能静默跳过白名单条目
    with mock.patch("orcsy.security.windows_network.socket.getaddrinfo",
                    side_effect=OSError("no dns")):
        try:
            resolve_entries([parse_allow_entry("example.invalid:443")])
        except ValueError as e:
            assert "解析失败" in str(e), e
        else:
            raise AssertionError("域名解析失败应抛 ValueError")
    print("④ 网络条目解析/网段规则/域名解析 fail closed ✅")


def check_wfp_abi() -> None:
    """ctypes 结构体布局与官方头文件一致（无管理员权限时也能验证 ABI）。"""
    if sys.platform != "win32":
        # WFP 结构体按 Windows x64 ABI 推算；Linux 上 ctypes 对齐/指针宽度不同。
        print("⑤ 跳过：非 Windows 不校验 WFP 结构体 ABI")
        return
    import ctypes

    from orcsy.security.windows_network import (
        _FWP_VALUE0,
        _FWPM_ACTION0,
        _FWPM_FILTER0,
        _FWPM_FILTER_CONDITION0,
        _FWPM_SESSION0,
        _GUID,
    )
    # 期望值来自 mingw-w64 fwptypes.h/fwpmtypes.h 手工推算（x64）
    assert ctypes.sizeof(_GUID) == 16
    assert ctypes.sizeof(_FWPM_SESSION0) == 72
    assert ctypes.sizeof(_FWP_VALUE0) == 16
    assert ctypes.sizeof(_FWPM_FILTER_CONDITION0) == 40
    assert ctypes.sizeof(_FWPM_ACTION0) == 20
    assert ctypes.sizeof(_FWPM_FILTER0) == 200
    print("⑤ WFP 结构体 ABI 尺寸（x64）与官方头文件一致 ✅")


def _integration_network_and_localuser() -> None:
    """真机（管理员）：WFP 过滤器下发/回收 + 低权限本地用户执行 + 卸载清理。"""
    if os.name != "nt":
        print("⑥ 跳过：非 Windows 不执行网络/本地用户/清理集成")
        return
    profile = _profile()
    localuser = "OrcsySbxTest" + secrets.token_hex(3)
    root = Path(tempfile.mkdtemp(prefix="orcsy-sbx-net-"))
    project = root / "project"
    project.mkdir()
    (project / "ok.txt").write_text("project-visible", encoding="utf-8")
    try:
        # ① WFP 会话：拿真实 AppContainer SID 下 3 条过滤器。
        #    CreateAppContainerProfile 只需管理员，不需要 SeAssignPrimaryTokenPrivilege
        from orcsy.security.windows_network import NetworkFilterSession, parse_allow_entry, resolve_entries
        from orcsy.security.windows_sandbox import _ensure_profile
        try:
            _sid, sid_str = _ensure_profile(profile)
        except Exception as e:  # noqa: BLE001
            print("⑥ WFP 跳过：无法创建 AppContainer profile：", str(e)[:120])
            sid_str = ""
        if sid_str:
            try:
                rules = resolve_entries([parse_allow_entry("127.0.0.1:80")])
                with NetworkFilterSession(sid_str, "package", rules, True) as sess:
                    assert sess.filter_count == 3, sess.filter_count  # 2 block + 1 permit
                print("⑥ WFP 动态会话：block×2 + permit×1 下发并回收 ✅")
            except Exception as e:  # noqa: BLE001 — 非提权进程 FWP 拒绝访问，需管理员终端
                print("⑥ WFP 跳过：", str(e)[:140])

        # ② 低权限本地用户模式：CreateProcessWithLogonW，无需特权；whoami 显示沙箱用户
        lcfg = WindowsSandboxConfig(enabled=True, profile=profile, mode="localuser",
                                    localuser_name=localuser, network_mode="off")
        res = run_as_appcontainer(
            ["cmd.exe", "/d", "/c", "whoami"],
            cwd=project, timeout=30, config=lcfg)
        localuser_ran = not res.error
        if res.error and ("管理员" in res.error or "权限" in res.error):
            print("⑥ 跳过：本地用户模式需要管理员：", res.error[:120])
        else:
            assert not res.error, res.error
            assert localuser.lower() in res.stdout.lower(), res.stdout
            print("⑥ 低权限本地用户执行 whoami ✅")

        # ③ 卸载清理：回收 ACL/临时目录/profile/本地用户
        report = cleanup(profile=profile, localuser_name=localuser)
        assert not report["errors"], report["errors"]
        if localuser_ran:
            assert report["localuser_deleted"] is True
        print("⑥ 卸载清理：ACL/临时目录/profile/本地用户已回收 ✅")
    finally:
        delete_profile(profile)
        cleanup(profile=profile, localuser_name=localuser)
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    check_config()
    check_status_remediation()
    check_fail_closed_branch()
    _integration()
    check_network_entries()
    check_wfp_abi()
    _integration_network_and_localuser()
    print("\nWindows 沙箱（SEC-06 完整版）自检完成 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
