"""Windows AppContainer 本地执行沙箱（SEC-06 MVP）。

设计边界：
- 只作用于 Agent 的 ``run_command``；Runner 已配置时 Runner 优先，绝不回退本地。
- 用 AppContainer SID 启动子进程，默认无 ``internetClient`` 能力，网络不可达；
  用户配置目录、凭据库与 ``%LOCALAPPDATA%`` 没有 ACL 授权时不可读。
- 项目目录给 AppContainer SID 授予 Modify；工具链目录（``grant_paths`` 与
  Orcsy/Python/Node/Git 常见安装目录）授予 Read+Execute。授权属于显式配置，
  UI 必须展示边界；不是完整 OS 沙箱，也不替代 Runner。
- 进程用 Job Object 绑定，超时/停止/异常时连同子进程一起终止；stdout/stderr
  落到项目内临时目录（命令结束即删除），不继承调用者的句柄与环境凭据。

仅在 Windows 上启用；其他平台调用会抛 ``SandboxUnavailable``，由调用方
fail closed，不能静默降级为同用户直接执行。
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import shutil
import subprocess
import tempfile
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

from orcsy.security.windows_sandbox.winapi import _ACL_GRANTED as _ACL_GRANTED
from orcsy.security.windows_sandbox.winapi import _API as _API
from orcsy.security.windows_sandbox.winapi import _CREATE_NO_WINDOW as _CREATE_NO_WINDOW
from orcsy.security.windows_sandbox.winapi import _CREATE_SUSPENDED as _CREATE_SUSPENDED
from orcsy.security.windows_sandbox.winapi import _CREATE_UNICODE_ENVIRONMENT as _CREATE_UNICODE_ENVIRONMENT
from orcsy.security.windows_sandbox.winapi import _ERROR_MEMBER_IN_ALIAS as _ERROR_MEMBER_IN_ALIAS
from orcsy.security.windows_sandbox.winapi import _ERROR_NOT_ALL_ASSIGNED as _ERROR_NOT_ALL_ASSIGNED
from orcsy.security.windows_sandbox.winapi import _EXTENDED_STARTUPINFO_PRESENT as _EXTENDED_STARTUPINFO_PRESENT
from orcsy.security.windows_sandbox.winapi import _FILE_ATTRIBUTE_NORMAL as _FILE_ATTRIBUTE_NORMAL
from orcsy.security.windows_sandbox.winapi import _GENERIC_READ as _GENERIC_READ
from orcsy.security.windows_sandbox.winapi import _GENERIC_WRITE as _GENERIC_WRITE
from orcsy.security.windows_sandbox.winapi import _GRANTS_DIR as _GRANTS_DIR
from orcsy.security.windows_sandbox.winapi import _HRESULT_ALREADY_EXISTS as _HRESULT_ALREADY_EXISTS
from orcsy.security.windows_sandbox.winapi import _INTERNET_CLIENT_SID as _INTERNET_CLIENT_SID
from orcsy.security.windows_sandbox.winapi import _INVALID_HANDLE_VALUE as _INVALID_HANDLE_VALUE
from orcsy.security.windows_sandbox.winapi import _IO_COUNTERS as _IO_COUNTERS
from orcsy.security.windows_sandbox.winapi import (
    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION as _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
)
from orcsy.security.windows_sandbox.winapi import _JOB_OBJECT_LIMIT_ACTIVE_PROCESS as _JOB_OBJECT_LIMIT_ACTIVE_PROCESS
from orcsy.security.windows_sandbox.winapi import (
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE as _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
)
from orcsy.security.windows_sandbox.winapi import _JOB_OBJECT_LIMIT_PROCESS_MEMORY as _JOB_OBJECT_LIMIT_PROCESS_MEMORY
from orcsy.security.windows_sandbox.winapi import (
    _JOBOBJECT_BASIC_LIMIT_INFORMATION as _JOBOBJECT_BASIC_LIMIT_INFORMATION,
)
from orcsy.security.windows_sandbox.winapi import (
    _JOBOBJECT_EXTENDED_LIMIT_INFORMATION as _JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
)
from orcsy.security.windows_sandbox.winapi import _LOCALGROUP_MEMBERS_INFO_0 as _LOCALGROUP_MEMBERS_INFO_0
from orcsy.security.windows_sandbox.winapi import _LOGON_WITH_PROFILE as _LOGON_WITH_PROFILE
from orcsy.security.windows_sandbox.winapi import _LUID as _LUID
from orcsy.security.windows_sandbox.winapi import _LUID_AND_ATTRIBUTES as _LUID_AND_ATTRIBUTES
from orcsy.security.windows_sandbox.winapi import _NERR_USER_EXISTS as _NERR_USER_EXISTS
from orcsy.security.windows_sandbox.winapi import _NERR_USER_NOT_FOUND as _NERR_USER_NOT_FOUND
from orcsy.security.windows_sandbox.winapi import _OPEN_EXISTING as _OPEN_EXISTING
from orcsy.security.windows_sandbox.winapi import _PRIVILEGES_ERROR as _PRIVILEGES_ERROR
from orcsy.security.windows_sandbox.winapi import _PRIVILEGES_READY as _PRIVILEGES_READY
from orcsy.security.windows_sandbox.winapi import (
    _PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES as _PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
)
from orcsy.security.windows_sandbox.winapi import _PROCESS_INFORMATION as _PROCESS_INFORMATION
from orcsy.security.windows_sandbox.winapi import _PROFILE_SIDS as _PROFILE_SIDS
from orcsy.security.windows_sandbox.winapi import _SE_PRIVILEGE_ENABLED as _SE_PRIVILEGE_ENABLED
from orcsy.security.windows_sandbox.winapi import _SECURITY_CAPABILITIES as _SECURITY_CAPABILITIES
from orcsy.security.windows_sandbox.winapi import _SID_AND_ATTRIBUTES as _SID_AND_ATTRIBUTES
from orcsy.security.windows_sandbox.winapi import _SID_BUILTIN_USERS as _SID_BUILTIN_USERS
from orcsy.security.windows_sandbox.winapi import _STARTF_USESTDHANDLES as _STARTF_USESTDHANDLES
from orcsy.security.windows_sandbox.winapi import _STARTUPINFOEXW as _STARTUPINFOEXW
from orcsy.security.windows_sandbox.winapi import _STARTUPINFOW as _STARTUPINFOW
from orcsy.security.windows_sandbox.winapi import _TOKEN_ADJUST_PRIVILEGES as _TOKEN_ADJUST_PRIVILEGES
from orcsy.security.windows_sandbox.winapi import _TOKEN_ALL_ACCESS as _TOKEN_ALL_ACCESS
from orcsy.security.windows_sandbox.winapi import _TOKEN_PRIVILEGES as _TOKEN_PRIVILEGES
from orcsy.security.windows_sandbox.winapi import _TOKEN_QUERY as _TOKEN_QUERY
from orcsy.security.windows_sandbox.winapi import _UF_DONT_EXPIRE_PASSWD as _UF_DONT_EXPIRE_PASSWD
from orcsy.security.windows_sandbox.winapi import _UF_NORMAL_ACCOUNT as _UF_NORMAL_ACCOUNT
from orcsy.security.windows_sandbox.winapi import _UF_SCRIPT as _UF_SCRIPT
from orcsy.security.windows_sandbox.winapi import _USER_INFO_1 as _USER_INFO_1
from orcsy.security.windows_sandbox.winapi import _USER_INFO_1003 as _USER_INFO_1003
from orcsy.security.windows_sandbox.winapi import _USER_PRIV_USER as _USER_PRIV_USER
from orcsy.security.windows_sandbox.winapi import MAX_OUTPUT_BYTES as MAX_OUTPUT_BYTES
from orcsy.security.windows_sandbox.winapi import SandboxError as SandboxError
from orcsy.security.windows_sandbox.winapi import SandboxResult as SandboxResult
from orcsy.security.windows_sandbox.winapi import SandboxUnavailable as SandboxUnavailable
from orcsy.security.windows_sandbox.winapi import _api as _api
from orcsy.security.windows_sandbox.winapi import _build_env as _build_env
from orcsy.security.windows_sandbox.winapi import _enable_privileges as _enable_privileges
from orcsy.security.windows_sandbox.winapi import _ensure_local_user as _ensure_local_user
from orcsy.security.windows_sandbox.winapi import _ensure_profile as _ensure_profile
from orcsy.security.windows_sandbox.winapi import _env_block as _env_block
from orcsy.security.windows_sandbox.winapi import _grant_acl as _grant_acl
from orcsy.security.windows_sandbox.winapi import _grants_file as _grants_file
from orcsy.security.windows_sandbox.winapi import _job_for as _job_for
from orcsy.security.windows_sandbox.winapi import _last_error as _last_error
from orcsy.security.windows_sandbox.winapi import _load_grants as _load_grants
from orcsy.security.windows_sandbox.winapi import _localuser_sid as _localuser_sid
from orcsy.security.windows_sandbox.winapi import _open_inherited as _open_inherited
from orcsy.security.windows_sandbox.winapi import _open_nul as _open_nul
from orcsy.security.windows_sandbox.winapi import _path_entries as _path_entries
from orcsy.security.windows_sandbox.winapi import _read_limited as _read_limited
from orcsy.security.windows_sandbox.winapi import _record_grant as _record_grant
from orcsy.security.windows_sandbox.winapi import _secure_work_root as _secure_work_root
from orcsy.security.windows_sandbox.winapi import _terminate as _terminate
from orcsy.security.windows_sandbox.winapi import _toolchain_dirs as _toolchain_dirs
from orcsy.security.windows_sandbox.winapi import _users_group_name as _users_group_name
from orcsy.security.windows_sandbox.winapi import _WinAPI as _WinAPI
from orcsy.security.windows_sandbox.winapi import configure_grants_dir as configure_grants_dir
from orcsy.security.windows_sandbox.winapi import log as log


def run_as_appcontainer(
    command: list[str],
    *,
    cwd: str | Path,
    env: dict[str, str] | None = None,
    timeout: int = 120,
    stop_event: threading.Event | None = None,
    config: Any = None,
) -> SandboxResult:
    """以沙箱身份运行 argv；失败时返回 error（调用方 fail closed）。

    mode=appcontainer：AppContainer SID + 可选 internetClient 能力（full）；
    mode=localuser：低权限本地用户令牌（无 AppContainer 能力模型）。
    网络 off/full/allowlist 三档见 windows_network（WFP 过滤器先于子进程就位）。
    """
    if os.name != "nt":
        return SandboxResult(error="Windows 沙箱只在 Windows 可用")
    if not command or not str(command[0]).strip():
        return SandboxResult(error="命令为空")
    if any("\x00" in str(part) for part in command):
        return SandboxResult(error="命令包含 NUL 字符")
    api = _api()
    project = Path(cwd).expanduser().resolve()
    if not project.is_dir():
        return SandboxResult(error=f"沙箱工作目录不存在：{project}")
    mode = str(getattr(config, "mode", "appcontainer") or "appcontainer").strip().lower()
    if mode not in ("appcontainer", "localuser"):
        return SandboxResult(error=f"未知 Windows 沙箱模式：{mode}")
    localuser_name = str(
        getattr(config, "localuser_name", "") or "OrcsySandboxUser").strip()
    net_mode = str(getattr(config, "network_mode", "off") or "off").strip().lower()
    if net_mode not in ("off", "full", "allowlist"):
        return SandboxResult(error=f"未知 Windows 沙箱网络模式：{net_mode}")
    allow_raw = [str(x) for x in (getattr(config, "network_allow", None) or [])]
    profile = str(getattr(config, "profile", "") or "OrcsySandbox").strip()
    grant_paths_raw = getattr(config, "grant_paths", None) or []
    grant_paths: list[Path] = []
    for raw in grant_paths_raw:
        p = Path(str(raw)).expanduser()
        if not p.is_absolute():
            p = project / p
        grant_paths.append(p)
    toolchain = _toolchain_dirs()
    for p in toolchain:
        if p not in grant_paths:
            grant_paths.append(p)
    public_root = Path(os.environ.get("PUBLIC") or "C:/Users/Public")
    project_tag = hashlib.sha256(str(project).encode("utf-8", "replace")).hexdigest()[:12]
    work_root = public_root / "OrcsySandbox" / project_tag
    work: Path | None = None
    sid_str = ""
    pid = 0
    job = 0
    out_fd = err_fd = nul_h = 0
    net_session = None
    localuser_password = ""
    cap_refs: list[Any] = []
    try:
        sid = None
        if mode == "appcontainer":
            _enable_privileges()  # CreateProcessAsUser 需要 SeAssignPrimaryTokenPrivilege
            sid, sid_str = _ensure_profile(profile)
            identity_kind = "package"
        else:
            # 本地用户模式走 CreateProcessWithLogonW，不依赖上述两个特权
            sid_str, localuser_password = _ensure_local_user(localuser_name)
            identity_kind = "user"
        # 网络策略必须先于子进程就位（竞态：命令可能在过滤器下发前已出网）
        if net_mode == "allowlist":
            from orcsy.security.windows_network import NetworkFilterSession, parse_allow_entry, resolve_entries
            try:
                rules = resolve_entries([parse_allow_entry(x) for x in allow_raw])
            except ValueError as e:
                raise SandboxError(str(e)) from e
            net_session = NetworkFilterSession(
                sid_str, identity_kind, rules, block_unlisted=True)
            net_session.__enter__()
        elif net_mode == "off" and mode == "localuser":
            # 普通用户默认可联网：off 需要显式阻断全部（AppContainer 默认即断网）
            from orcsy.security.windows_network import NetworkFilterSession
            net_session = NetworkFilterSession(
                sid_str, "user", [], block_unlisted=True)
            net_session.__enter__()
        if bool(getattr(config, "grant_project_acl", True)):
            _grant_acl(project, sid_str, "M")
        for path in grant_paths:
            _grant_acl(path, sid_str, "RX")
        work_root.mkdir(parents=True, exist_ok=True)
        _secure_work_root(work_root, sid_str)
        work = Path(tempfile.mkdtemp(prefix="run-", dir=str(work_root)))
        _grant_acl(work, sid_str, "M")
        out_path = work / "stdout.txt"
        err_path = work / "stderr.txt"
        sandbox_env = _build_env(env or dict(os.environ), project, work, grant_paths)
        if mode == "localuser":
            sandbox_env["USERNAME"] = localuser_name
            sandbox_env["USERDOMAIN"] = str(os.environ.get("COMPUTERNAME") or "")
        envbuf = _env_block(sandbox_env)
        cmdline = ctypes.create_unicode_buffer(subprocess.list2cmdline([str(x) for x in command]))
        out_fd, out_h = _open_inherited(out_path, True)
        err_fd, err_h = _open_inherited(err_path, True)
        nul_h = _open_nul()
        si = _STARTUPINFOEXW()
        si.StartupInfo.cb = ctypes.sizeof(si)
        si.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
        si.StartupInfo.hStdInput = wintypes.HANDLE(nul_h)
        si.StartupInfo.hStdOutput = wintypes.HANDLE(out_h)
        si.StartupInfo.hStdError = wintypes.HANDLE(err_h)
        flags = _CREATE_UNICODE_ENVIRONMENT | _CREATE_NO_WINDOW | _CREATE_SUSPENDED
        token = wintypes.HANDLE()
        if mode == "appcontainer":
            size = ctypes.c_size_t()
            api.k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
            attr_buf = ctypes.create_string_buffer(size.value)
            if not api.k32.InitializeProcThreadAttributeList(
                    attr_buf, 1, 0, ctypes.byref(size)):
                raise SandboxError(str(_last_error("InitializeProcThreadAttributeList")))
            caps_ptr = None
            caps_count = 0
            if net_mode == "full":
                # full = 附加 internetClient 能力（仅互联网；不含内网/回环能力）
                cap_sid = ctypes.c_void_p()
                if not api.a32.ConvertStringSidToSidW(
                        _INTERNET_CLIENT_SID, ctypes.byref(cap_sid)):
                    raise SandboxError(str(_last_error("ConvertStringSidToSid(internetClient)")))
                cap_arr = (_SID_AND_ATTRIBUTES * 1)()
                cap_arr[0].Sid = cap_sid
                cap_arr[0].Attributes = 0
                cap_refs.extend([cap_sid, cap_arr])
                caps_ptr = ctypes.cast(cap_arr, ctypes.c_void_p)
                caps_count = 1
            sec = _SECURITY_CAPABILITIES(
                ctypes.c_void_p(sid.value if sid is not None else None),
                caps_ptr, caps_count, 0)
            if not api.k32.UpdateProcThreadAttribute(
                    attr_buf, 0, _PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
                    ctypes.byref(sec), ctypes.sizeof(sec), None, None):
                raise SandboxError(str(_last_error("UpdateProcThreadAttribute")))
            si.lpAttributeList = ctypes.cast(attr_buf, ctypes.c_void_p)
            flags |= _EXTENDED_STARTUPINFO_PRESENT
            if not api.a32.OpenProcessToken(
                    api.k32.GetCurrentProcess(), _TOKEN_ALL_ACCESS,
                    ctypes.byref(token)):
                raise SandboxError(str(_last_error("OpenProcessToken")))
        else:
            # 本地用户模式：普通 STARTUPINFOW（无扩展属性表）
            si.StartupInfo.cb = ctypes.sizeof(_STARTUPINFOW)
        job = _job_for(config)
        pi = _PROCESS_INFORMATION()
        try:
            if mode == "appcontainer":
                ok = api.a32.CreateProcessAsUserW(
                    token, None, cmdline, None, None, True, flags,
                    ctypes.cast(envbuf, ctypes.c_void_p), str(project),
                    ctypes.cast(ctypes.byref(si), ctypes.POINTER(_STARTUPINFOW)),
                    ctypes.byref(pi))
                if not ok:
                    raise SandboxError(str(_last_error("CreateProcessAsUser")))
            else:
                # CreateProcessWithLogonW（runas 底层）由 seclogon 服务持有特权，
                # 调用者不需要 SeAssignPrimaryTokenPrivilege
                ok = api.a32.CreateProcessWithLogonW(
                    localuser_name, ".", localuser_password, _LOGON_WITH_PROFILE,
                    None, cmdline, flags,
                    ctypes.cast(envbuf, ctypes.c_void_p), str(project),
                    ctypes.cast(ctypes.byref(si), ctypes.POINTER(_STARTUPINFOW)),
                    ctypes.byref(pi))
                if not ok:
                    raise SandboxError(str(_last_error("CreateProcessWithLogonW")))
            pid = int(pi.dwProcessId)
            if not api.k32.AssignProcessToJobObject(
                    wintypes.HANDLE(job), pi.hProcess):
                api.k32.TerminateProcess(pi.hProcess, 1)
                api.k32.CloseHandle(pi.hProcess)
                pi.hProcess = wintypes.HANDLE()
                raise SandboxError(str(_last_error("AssignProcessToJobObject")))
            if api.k32.ResumeThread(pi.hThread) == 0xFFFFFFFF:
                api.k32.TerminateProcess(pi.hProcess, 1)
                api.k32.CloseHandle(pi.hProcess)
                pi.hProcess = wintypes.HANDLE()
                raise SandboxError(str(_last_error("ResumeThread")))
        finally:
            # 子进程已继承标准句柄；父进程必须关闭自己的副本，否则临时目录
            # 在进程退出后仍会因打开的 stdout/stderr 文件无法删除。
            if out_fd:
                os.close(out_fd)
            if err_fd:
                os.close(err_fd)
            if nul_h:
                api.k32.CloseHandle(wintypes.HANDLE(nul_h))
            if pi.hThread:
                api.k32.CloseHandle(pi.hThread)
            if token:
                api.k32.CloseHandle(token)
        cancelled = False
        timed_out = False
        deadline = time.monotonic() + max(1, int(timeout))
        while True:
            if stop_event is not None and stop_event.is_set():
                cancelled = True
                _terminate(api, job, int(pi.hProcess))
                break
            if time.monotonic() >= deadline:
                timed_out = True
                _terminate(api, job, int(pi.hProcess))
                break
            wait = api.k32.WaitForSingleObject(pi.hProcess, 200)
            if wait == 0:  # WAIT_OBJECT_0
                break
        code = wintypes.DWORD(-1)
        api.k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
        api.k32.CloseHandle(pi.hProcess)
        return SandboxResult(
            code=int(code.value), stdout=_read_limited(out_path),
            stderr=_read_limited(err_path), timed_out=timed_out,
            cancelled=cancelled, pid=pid)
    except SandboxUnavailable as e:
        return SandboxResult(error=str(e), pid=pid)
    except SandboxError as e:
        return SandboxResult(error=str(e), pid=pid)
    except Exception as e:  # noqa: BLE001 — 沙箱异常必须转为 fail-closed 文本
        log.warning("Windows AppContainer 沙箱异常", exc_info=True)
        return SandboxResult(error=f"Windows AppContainer 沙箱异常：{e}", pid=pid)
    finally:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
        try:
            work_root.rmdir()
        except OSError:
            pass
        if net_session is not None:
            # 子进程已退出才关闭 WFP 会话（DYNAMIC 过滤器随会话消失）
            try:
                net_session.close()
            except Exception:  # noqa: BLE001 — 清理失败不影响结果
                pass
        for ref in cap_refs:
            if isinstance(ref, ctypes.c_void_p) and ref.value:
                try:
                    api.k32.LocalFree(ref)
                except Exception:  # noqa: BLE001
                    pass
        if job:
            try:
                api.k32.CloseHandle(wintypes.HANDLE(job))
            except Exception:  # noqa: BLE001
                pass
def _privilege_remediation(message: str) -> dict[str, Any] | None:
    """缺少 SeAssignPrimaryTokenPrivilege（非管理员）时给出结构化可执行替代方案。"""
    text = str(message or "")
    if ("SeAssignPrimaryTokenPrivilege" not in text
            and "未授予该特权" not in text and "管理员" not in text):
        return None
    return {
        "code": "missing_se_assign_primary_token_privilege",
        "message": "当前账户缺少 SeAssignPrimaryTokenPrivilege（AppContainer 模式通常需要以管理员权限运行）。",
        "options": [
            {
                "id": "run_as_admin",
                "title": "以管理员权限运行",
                "detail": "以管理员身份启动 Orcsy（或通过本地策略「替换进程级令牌」"
                          "授予该特权）后重试 AppContainer 模式。",
            },
            {
                "id": "docker_runner",
                "title": "改用 Docker Runner",
                "detail": "配置 ORCSY_RUNNER_SOCKET 使用 Orcsy Runner 容器执行命令，"
                          "不依赖 Windows 原生沙箱特权。",
            },
            {
                "id": "exec_sandbox_scrub",
                "title": "启用 exec_sandbox 环境变量清洗与命令白名单",
                "detail": "设置 exec_sandbox.enabled=true（scrub_env=true）并收紧项目 "
                          "allowed_commands，在无原生沙箱时降低命令执行风险。",
            },
        ],
    }


def status(profile: str = "OrcsySandbox", *,
           localuser_name: str = "OrcsySandboxUser") -> dict:
    """只读状态探测（设置页/诊断用）；不会启动进程、不会创建账户。"""
    if os.name != "nt":
        return {"supported": False, "available": False,
                "message": "当前平台不是 Windows", "remediation": None}
    try:
        _enable_privileges()
        _sid, sid = _ensure_profile(profile)
        return {"supported": True, "available": True,
                "profile": profile, "sid": sid,
                "localuser_name": localuser_name,
                "localuser_exists": _localuser_sid(localuser_name) is not None,
                "network_modes": ["off", "full", "allowlist"],
                "remediation": None}
    except SandboxUnavailable as e:
        message = str(e)
        return {"supported": True, "available": False,
                "profile": profile, "message": message,
                "remediation": _privilege_remediation(message)}
    except SandboxError as e:
        message = str(e)
        return {"supported": True, "available": False,
                "profile": profile, "message": message,
                "remediation": _privilege_remediation(message)}
def delete_profile(profile: str = "OrcsySandbox") -> bool:
    """删除 AppContainer profile（测试/卸载清理用）；失败返回 False。"""
    if os.name != "nt":
        return False
    try:
        api = _api()
        hr = api.u32.DeleteAppContainerProfile(str(profile))
        _PROFILE_SIDS.pop(str(profile), None)
        return (int(hr) & 0xFFFFFFFF) == 0
    except Exception:  # noqa: BLE001 — 清理失败不影响主流程
        return False
def cleanup(profile: str = "OrcsySandbox", *,
            localuser_name: str = "OrcsySandboxUser") -> dict:
    """卸载清理（SEC-06 收尾）：回收沙箱在系统里留下的全部痕迹。

    1. 按 state/windows_sandbox_grants.json 台账逐条 ``icacls /remove:g``
       回收项目/工具链目录上的沙箱 SID ACE（含 AppContainer 与本地用户）；
    2. 删除 ``%PUBLIC%\\OrcsySandbox`` 临时目录树；
    3. 删除 AppContainer profile；
    4. 删除低权限本地用户账户；
    5. 清空台账与进程内缓存。

    应在无任务执行时调用（进行中的命令仍引用这些授权）。每一步独立容错，
    返回逐项报告；失败项写入 errors，不中断后续清理。
    """
    report: dict[str, Any] = {
        "supported": os.name == "nt", "profile": profile,
        "localuser_name": localuser_name,
        "acls_removed": 0, "work_dirs_removed": 0,
        "profile_deleted": False, "localuser_deleted": False,
        "grants_cleared": 0, "errors": [],
    }
    if os.name != "nt":
        report["errors"].append("当前平台不是 Windows，无需清理")
        return report
    errors: list[str] = report["errors"]

    # 1. ACL 回收（台账 ∪ 进程内缓存，按 路径+SID 去重）
    pairs: dict[tuple[str, str], None] = {}
    for grant in _load_grants():
        pairs[(str(grant["path"]), str(grant["sid"]))] = None
    for path, sid, _rights in _ACL_GRANTED:
        pairs[(path, sid)] = None
    for path, sid in pairs:
        if not Path(path).exists():
            continue  # 目录已删除，ACE 随目录消失
        try:
            proc = subprocess.run(
                ["icacls", path, "/remove:g", f"*{sid}"],
                capture_output=True, check=False, timeout=30)
            if proc.returncode == 0:
                report["acls_removed"] += 1
            else:
                detail = proc.stderr[-200:].decode("mbcs", "replace").strip()
                # 「找不到映射/未找到 ACE」类错误视为已干净，不记错误
                if proc.returncode not in (0,):
                    errors.append(f"回收 ACL 失败：{path}（{detail or proc.returncode}）")
        except (OSError, subprocess.SubprocessError) as e:
            errors.append(f"回收 ACL 异常：{path}：{e}")
    _ACL_GRANTED.clear()

    # 2. 临时目录树
    public_root = Path(os.environ.get("PUBLIC") or "C:/Users/Public")
    work_base = public_root / "OrcsySandbox"
    if work_base.exists():
        try:
            shutil.rmtree(work_base, ignore_errors=True)
            if not work_base.exists():
                report["work_dirs_removed"] += 1
            else:
                errors.append(f"临时目录未完全删除：{work_base}")
        except OSError as e:
            errors.append(f"删除临时目录失败：{work_base}：{e}")

    # 3. AppContainer profile
    if delete_profile(profile):
        report["profile_deleted"] = True
    else:
        # 从未创建过也算干净；只有真实删除失败才记错误（DeleteAppContainerProfile
        # 对不存在的 profile 返回 HRESULT_FROM_WIN32(ERROR_NOT_FOUND)）
        try:
            api = _api()
            sid = ctypes.c_void_p()
            hr = api.u32.DeriveAppContainerSidFromAppContainerName(
                profile, ctypes.byref(sid))
            if (int(hr) & 0xFFFFFFFF) == 0 and sid.value:
                api.k32.LocalFree(sid)
                errors.append(f"删除 AppContainer profile 失败：{profile}")
        except Exception:  # noqa: BLE001 — 探测失败不追加错误
            pass

    # 4. 本地用户账户
    try:
        if _localuser_sid(localuser_name) is not None:
            api = _api()
            rc = api.n32.NetUserDel(None, localuser_name)
            if rc == 0:
                report["localuser_deleted"] = True
            elif rc != _NERR_USER_NOT_FOUND:
                errors.append(f"删除沙箱本地用户 {localuser_name} 失败（NetUserDel 错误 {rc}）")
    except (SandboxError, OSError) as e:
        errors.append(f"删除沙箱本地用户异常：{e}")

    # 5. 台账与缓存
    try:
        target = _grants_file()
        if target.exists():
            target.unlink()
            report["grants_cleared"] = 1
    except OSError as e:
        errors.append(f"删除 ACL 台账失败：{e}")
    _PROFILE_SIDS.clear()
    return report


__all__ = [
    "log",
    "MAX_OUTPUT_BYTES",
    "_PROFILE_SIDS",
    "_ACL_GRANTED",
    "_PRIVILEGES_READY",
    "_PRIVILEGES_ERROR",
    "SandboxError",
    "SandboxUnavailable",
    "SandboxResult",
    "_STARTUPINFOW",
    "_STARTUPINFOEXW",
    "_PROCESS_INFORMATION",
    "_SECURITY_CAPABILITIES",
    "_SID_AND_ATTRIBUTES",
    "_USER_INFO_1",
    "_USER_INFO_1003",
    "_LOCALGROUP_MEMBERS_INFO_0",
    "_LUID",
    "_LUID_AND_ATTRIBUTES",
    "_TOKEN_PRIVILEGES",
    "_IO_COUNTERS",
    "_JOBOBJECT_BASIC_LIMIT_INFORMATION",
    "_JOBOBJECT_EXTENDED_LIMIT_INFORMATION",
    "_TOKEN_ADJUST_PRIVILEGES",
    "_TOKEN_QUERY",
    "_TOKEN_ALL_ACCESS",
    "_SE_PRIVILEGE_ENABLED",
    "_ERROR_NOT_ALL_ASSIGNED",
    "_CREATE_UNICODE_ENVIRONMENT",
    "_CREATE_NO_WINDOW",
    "_CREATE_SUSPENDED",
    "_EXTENDED_STARTUPINFO_PRESENT",
    "_STARTF_USESTDHANDLES",
    "_PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES",
    "_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE",
    "_JOB_OBJECT_LIMIT_PROCESS_MEMORY",
    "_JOB_OBJECT_LIMIT_ACTIVE_PROCESS",
    "_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION",
    "_INVALID_HANDLE_VALUE",
    "_GENERIC_READ",
    "_GENERIC_WRITE",
    "_OPEN_EXISTING",
    "_FILE_ATTRIBUTE_NORMAL",
    "_HRESULT_ALREADY_EXISTS",
    "_LOGON_WITH_PROFILE",
    "_USER_PRIV_USER",
    "_UF_SCRIPT",
    "_UF_NORMAL_ACCOUNT",
    "_UF_DONT_EXPIRE_PASSWD",
    "_NERR_USER_EXISTS",
    "_NERR_USER_NOT_FOUND",
    "_ERROR_MEMBER_IN_ALIAS",
    "_SID_BUILTIN_USERS",
    "_INTERNET_CLIENT_SID",
    "_WinAPI",
    "_API",
    "_api",
    "_last_error",
    "_enable_privileges",
    "_ensure_profile",
    "_secure_work_root",
    "_grant_acl",
    "_GRANTS_DIR",
    "configure_grants_dir",
    "_grants_file",
    "_load_grants",
    "_record_grant",
    "_localuser_sid",
    "_users_group_name",
    "_ensure_local_user",
    "_toolchain_dirs",
    "_path_entries",
    "_build_env",
    "_env_block",
    "_open_inherited",
    "_open_nul",
    "_job_for",
    "_read_limited",
    "_terminate",
    "run_as_appcontainer",
    "status",
    "delete_profile",
    "cleanup",
]
