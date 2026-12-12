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
import locale
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .logging_setup import get_logger

log = get_logger("sandbox.windows")

MAX_OUTPUT_BYTES = 2_000_000
_PROFILE_SIDS: dict[str, tuple[ctypes.c_void_p, str]] = {}
_ACL_GRANTED: set[tuple[str, str, str]] = set()
_PRIVILEGES_READY = False
_PRIVILEGES_ERROR = ""


class SandboxError(RuntimeError):
    """沙箱配置/执行错误。"""


class SandboxUnavailable(SandboxError):
    """当前环境无法启动 AppContainer；调用方必须 fail closed。"""


@dataclass
class SandboxResult:
    code: int = -1
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    cancelled: bool = False
    error: str = ""
    pid: int = 0


class _STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR), ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD), ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
        ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class _STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", _STARTUPINFOW),
                ("lpAttributeList", ctypes.c_void_p)]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD),
                ("dwThreadId", wintypes.DWORD)]


class _SECURITY_CAPABILITIES(ctypes.Structure):
    _fields_ = [("AppContainerSid", ctypes.c_void_p),
                ("Capabilities", ctypes.c_void_p),
                ("CapabilityCount", wintypes.DWORD),
                ("Reserved", wintypes.DWORD)]


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", _LUID), ("Attributes", wintypes.DWORD)]


class _TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", wintypes.DWORD),
                ("Privileges", _LUID_AND_ATTRIBUTES * 4)]


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


# Win32 常量
_TOKEN_ADJUST_PRIVILEGES = 0x0020
_TOKEN_QUERY = 0x0008
_TOKEN_ALL_ACCESS = 0xF01FF
_SE_PRIVILEGE_ENABLED = 0x00000002
_ERROR_NOT_ALL_ASSIGNED = 1300
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_CREATE_NO_WINDOW = 0x08000000
_CREATE_SUSPENDED = 0x00000004
_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_STARTF_USESTDHANDLES = 0x00000100
_PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
_JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_OPEN_EXISTING = 3
_FILE_ATTRIBUTE_NORMAL = 0x80
_HRESULT_ALREADY_EXISTS = 0x800700B7


class _WinAPI:
    def __init__(self) -> None:
        win_dll = getattr(ctypes, "WinDLL")
        self.k32 = win_dll("kernel32", use_last_error=True)
        self.a32 = win_dll("advapi32", use_last_error=True)
        self.u32 = win_dll("userenv", use_last_error=True)

        self.a32.CreateProcessAsUserW.argtypes = [
            wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPWSTR,
            ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL,
            wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
            ctypes.POINTER(_STARTUPINFOW),
            ctypes.POINTER(_PROCESS_INFORMATION)]
        self.a32.CreateProcessAsUserW.restype = wintypes.BOOL
        self.a32.OpenProcessToken.argtypes = [
            wintypes.HANDLE, wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE)]
        self.a32.OpenProcessToken.restype = wintypes.BOOL
        self.a32.LookupPrivilegeValueW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(_LUID)]
        self.a32.LookupPrivilegeValueW.restype = wintypes.BOOL
        self.a32.AdjustTokenPrivileges.argtypes = [
            wintypes.HANDLE, wintypes.BOOL,
            ctypes.POINTER(_TOKEN_PRIVILEGES), wintypes.DWORD,
            ctypes.c_void_p, ctypes.c_void_p]
        self.a32.AdjustTokenPrivileges.restype = wintypes.BOOL
        self.u32.CreateAppContainerProfile.argtypes = [
            wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
            ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p)]
        self.u32.CreateAppContainerProfile.restype = ctypes.c_long
        self.u32.DeriveAppContainerSidFromAppContainerName.argtypes = [
            wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
        self.u32.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
        self.u32.DeleteAppContainerProfile.argtypes = [wintypes.LPCWSTR]
        self.u32.DeleteAppContainerProfile.restype = ctypes.c_long
        self.a32.ConvertSidToStringSidW.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
        self.a32.ConvertSidToStringSidW.restype = wintypes.BOOL

        self.k32.GetCurrentProcess.restype = wintypes.HANDLE
        self.k32.InitializeProcThreadAttributeList.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
            ctypes.POINTER(ctypes.c_size_t)]
        self.k32.InitializeProcThreadAttributeList.restype = wintypes.BOOL
        self.k32.UpdateProcThreadAttribute.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t,
            ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
            ctypes.c_void_p]
        self.k32.UpdateProcThreadAttribute.restype = wintypes.BOOL
        self.k32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
        self.k32.CreateJobObjectW.argtypes = [
            ctypes.c_void_p, wintypes.LPCWSTR]
        self.k32.CreateJobObjectW.restype = wintypes.HANDLE
        self.k32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
            wintypes.DWORD]
        self.k32.SetInformationJobObject.restype = wintypes.BOOL
        self.k32.AssignProcessToJobObject.argtypes = [
            wintypes.HANDLE, wintypes.HANDLE]
        self.k32.AssignProcessToJobObject.restype = wintypes.BOOL
        self.k32.TerminateJobObject.argtypes = [
            wintypes.HANDLE, wintypes.UINT]
        self.k32.TerminateJobObject.restype = wintypes.BOOL
        self.k32.ResumeThread.argtypes = [wintypes.HANDLE]
        self.k32.ResumeThread.restype = wintypes.DWORD
        self.k32.WaitForSingleObject.argtypes = [
            wintypes.HANDLE, wintypes.DWORD]
        self.k32.WaitForSingleObject.restype = wintypes.DWORD
        self.k32.GetExitCodeProcess.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        self.k32.GetExitCodeProcess.restype = wintypes.BOOL
        self.k32.TerminateProcess.argtypes = [
            wintypes.HANDLE, wintypes.UINT]
        self.k32.TerminateProcess.restype = wintypes.BOOL
        self.k32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.k32.SetHandleInformation.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
        self.k32.SetHandleInformation.restype = wintypes.BOOL
        self.k32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
            wintypes.HANDLE]
        self.k32.CreateFileW.restype = wintypes.HANDLE
        self.k32.LocalFree.argtypes = [ctypes.c_void_p]


_API: _WinAPI | None = None


def _api() -> _WinAPI:
    global _API
    if os.name != "nt":
        raise SandboxUnavailable("Windows AppContainer 沙箱只在 Windows 可用")
    if _API is None:
        _API = _WinAPI()
    return _API


def _last_error(action: str) -> SandboxError:
    code = getattr(ctypes, "get_last_error", lambda: 0)()
    return SandboxError(f"{action} 失败（Win32 错误 {code}）")


def _enable_privileges() -> None:
    global _PRIVILEGES_READY, _PRIVILEGES_ERROR
    if _PRIVILEGES_READY:
        return
    if _PRIVILEGES_ERROR:
        raise SandboxUnavailable(_PRIVILEGES_ERROR)
    api = _api()
    token = wintypes.HANDLE()
    if not api.a32.OpenProcessToken(
            api.k32.GetCurrentProcess(),
            _TOKEN_ADJUST_PRIVILEGES | _TOKEN_QUERY,
            ctypes.byref(token)):
        _PRIVILEGES_ERROR = str(_last_error("OpenProcessToken"))
        raise SandboxUnavailable(_PRIVILEGES_ERROR)
    try:
        tp = _TOKEN_PRIVILEGES()
        tp.PrivilegeCount = 2
        for idx, name in enumerate((
                "SeAssignPrimaryTokenPrivilege",
                "SeIncreaseQuotaPrivilege")):
            if not api.a32.LookupPrivilegeValueW(
                    None, name, ctypes.byref(tp.Privileges[idx].Luid)):
                _PRIVILEGES_ERROR = str(_last_error("LookupPrivilegeValue"))
                raise SandboxUnavailable(_PRIVILEGES_ERROR)
            tp.Privileges[idx].Attributes = _SE_PRIVILEGE_ENABLED
        ctypes.set_last_error(0)
        if not api.a32.AdjustTokenPrivileges(
                token, False, ctypes.byref(tp), 0, None, None):
            _PRIVILEGES_ERROR = str(_last_error("AdjustTokenPrivileges"))
            raise SandboxUnavailable(_PRIVILEGES_ERROR)
        if ctypes.get_last_error() == _ERROR_NOT_ALL_ASSIGNED:
            _PRIVILEGES_ERROR = (
                "Windows AppContainer 需要管理员权限："
                "SeAssignPrimaryTokenPrivilege / SeIncreaseQuotaPrivilege 未授予")
            raise SandboxUnavailable(_PRIVILEGES_ERROR)
        _PRIVILEGES_READY = True
    finally:
        api.k32.CloseHandle(token)


def _ensure_profile(profile: str) -> tuple[ctypes.c_void_p, str]:
    """创建或复用 AppContainer profile，返回 SID 指针与字符串 SID。"""
    profile = str(profile or "OrcsySandbox").strip()
    if not profile or len(profile) > 64:
        raise SandboxError("Windows 沙箱 profile 名不能为空且最多 64 字符")
    cached = _PROFILE_SIDS.get(profile)
    if cached is not None:
        return cached
    api = _api()
    sid = ctypes.c_void_p()
    hr = api.u32.CreateAppContainerProfile(
        profile, profile, "Orcsy Agent command sandbox", None, 0,
        ctypes.byref(sid))
    unsigned = int(hr) & 0xFFFFFFFF
    if unsigned != 0 and unsigned != _HRESULT_ALREADY_EXISTS:
        raise SandboxError(
            f"创建 AppContainer profile 失败（HRESULT 0x{unsigned:08X}）；"
            "请确认当前 Windows 支持 AppContainer 且未被组策略禁用")
    if not sid.value:
        hr2 = api.u32.DeriveAppContainerSidFromAppContainerName(
            profile, ctypes.byref(sid))
        if int(hr2) & 0xFFFFFFFF or not sid.value:
            raise SandboxError(
                f"无法取得 AppContainer SID（HRESULT 0x{int(hr2) & 0xFFFFFFFF:08X}）")
    sid_text = wintypes.LPWSTR()
    if not api.a32.ConvertSidToStringSidW(sid, ctypes.byref(sid_text)):
        raise SandboxError(str(_last_error("ConvertSidToStringSidW")))
    try:
        sid_str = str(sid_text.value or "")
    finally:
        api.k32.LocalFree(sid_text)
    if not sid_str.startswith("S-1-15-2-"):
        raise SandboxError(f"AppContainer SID 异常：{sid_str[:80]}")
    _PROFILE_SIDS[profile] = (sid, sid_str)
    return sid, sid_str


def _secure_work_root(path: Path, sid_str: str) -> None:
    """Public 下的临时目录必须去掉 Users/INTERACTIVE 继承，只留当前用户 + AppContainer。"""
    try:
        resolved = str(path.resolve())
    except OSError:
        resolved = str(path)
    user = str(os.environ.get("USERNAME") or "").strip()
    domain = str(os.environ.get("USERDOMAIN") or "").strip()
    if not user:
        raise SandboxError("无法确定当前 Windows 用户名，拒绝创建可被其他用户读取的沙箱目录")
    account = domain + chr(92) + user if domain else user
    cmd = [
        "icacls", resolved, "/inheritance:r",
        "/grant:r", f"{account}:(OI)(CI)F",
        "/grant", f"*{sid_str}:(OI)(CI)M",
        "/grant", "*S-1-5-18:(OI)(CI)F",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, check=False, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        raise SandboxError(f"收紧沙箱临时目录 ACL 失败：{e}") from e
    if proc.returncode != 0:
        detail = proc.stderr[-300:].decode("mbcs", "replace").strip()
        raise SandboxError(
            f"收紧沙箱临时目录 ACL 失败（icacls 退出码 {proc.returncode}）"
            f"{('：' + detail) if detail else ''}")


def _grant_acl(path: Path, sid_str: str, rights: str) -> None:
    """给 AppContainer SID 授权；按路径/SID/权限缓存，避免每条命令重复 icacls。"""
    try:
        resolved = str(path.expanduser().resolve())
    except OSError:
        resolved = str(path.expanduser())
    key = (resolved, sid_str, rights)
    if key in _ACL_GRANTED:
        return
    if not Path(resolved).exists():
        raise SandboxError(f"沙箱授权路径不存在：{resolved}")
    flag = "(OI)(CI)" if Path(resolved).is_dir() else ""
    grant = f"*{sid_str}:{flag}{rights}"
    try:
        proc = subprocess.run(
            ["icacls", resolved, "/grant", grant],
            capture_output=True, check=False, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        raise SandboxError(f"授予 AppContainer 访问失败：{resolved}：{e}") from e
    if proc.returncode != 0:
        detail = proc.stderr[-300:].decode("mbcs", "replace").strip()
        raise SandboxError(
            f"授予 AppContainer 访问失败：{resolved}（icacls 退出码 "
            f"{proc.returncode}）{('：' + detail) if detail else ''}")
    _ACL_GRANTED.add(key)


def _toolchain_dirs() -> list[Path]:
    """Orcsy 自身 Python 与常见 CLI 所在目录；仅授予 RX，不授予用户目录写权限。"""
    out: list[Path] = []
    candidates = [Path(sys.executable)]
    for prefix in (getattr(sys, "base_prefix", ""), getattr(sys, "prefix", "")):
        if prefix:
            candidates.append(Path(prefix))
    for name in ("python", "node", "npm", "git"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    for item in candidates:
        try:
            parent = item.resolve().parent
        except OSError:
            continue
        if parent.is_dir() and parent not in out:
            out.append(parent)
    return out


def _path_entries(path: Path) -> list[str]:
    return [
        str(path / ".venv" / "Scripts"),
        str(path / "venv" / "Scripts"),
        str(path / "node_modules" / ".bin"),
        str(path / "vendor" / "bin"),
    ]


def _build_env(base_env: dict[str, str], cwd: Path, work: Path,
               grant_paths: list[Path]) -> dict[str, str]:
    system_root = str(base_env.get("SystemRoot") or os.environ.get("SystemRoot") or r"C:\Windows")
    system_drive = str(base_env.get("SystemDrive") or os.environ.get("SystemDrive") or "C:")
    path_parts = [
        str(Path(system_root) / "System32"),
        system_root,
        str(Path(system_root) / "System32" / "Wbem"),
        str(Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0"),
        str(Path(system_root) / "System32" / "OpenSSH"),
        *_path_entries(cwd),
        *[str(p) for p in grant_paths],
    ]
    # 保留调用者 PATH 中的系统/Program Files 目录；用户 AppData 目录不进入沙箱，
    # 避免命令意外依赖原始用户的可执行文件与凭据。
    for raw in str(base_env.get("PATH") or "").split(os.pathsep):
        text = raw.strip().strip('"')
        if not text:
            continue
        low = text.lower()
        if ("\\appdata\\" in low or "\\users\\" in low
                or "%userprofile%" in low):
            continue
        if text not in path_parts:
            path_parts.append(text)
    home = work / "home"
    appdata = work / "appdata"
    localappdata = work / "localappdata"
    temp = work / "tmp"
    for d in (home, appdata, localappdata, temp):
        d.mkdir(parents=True, exist_ok=True)
    env = {
        "SystemRoot": system_root,
        "windir": system_root,
        "SystemDrive": system_drive,
        "ComSpec": str(Path(system_root) / "System32" / "cmd.exe"),
        "PATHEXT": str(base_env.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD"),
        "PATH": os.pathsep.join(path_parts),
        "TEMP": str(temp),
        "TMP": str(temp),
        "HOME": str(home),
        "USERPROFILE": str(home),
        "APPDATA": str(appdata),
        "LOCALAPPDATA": str(localappdata),
        "USERNAME": str(base_env.get("USERNAME") or ""),
        "USERDOMAIN": str(base_env.get("USERDOMAIN") or ""),
        "PROCESSOR_ARCHITECTURE": str(base_env.get("PROCESSOR_ARCHITECTURE") or "AMD64"),
        "NUMBER_OF_PROCESSORS": str(base_env.get("NUMBER_OF_PROCESSORS") or "1"),
        "PYTHONIOENCODING": "utf-8",
    }
    return {k: v for k, v in env.items() if v}


def _env_block(env: dict[str, str]) -> ctypes.Array[ctypes.c_wchar]:
    items = [f"{key}={value}" for key, value in sorted(env.items())]
    return ctypes.create_unicode_buffer("\0".join(items) + "\0")


def _open_inherited(path: Path, write: bool) -> tuple[int, int]:
    import msvcrt
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC if write else os.O_RDONLY
    fd = os.open(str(path), flags, 0o600)
    handle = msvcrt.get_osfhandle(fd)
    api = _api()
    if not api.k32.SetHandleInformation(
            wintypes.HANDLE(handle), 1, 1):
        os.close(fd)
        raise SandboxError(str(_last_error("SetHandleInformation")))
    return fd, handle


def _open_nul() -> int:
    api = _api()
    handle = api.k32.CreateFileW(
        "NUL", _GENERIC_READ | _GENERIC_WRITE, 0, None,
        _OPEN_EXISTING, _FILE_ATTRIBUTE_NORMAL, None)
    if not handle or handle == _INVALID_HANDLE_VALUE:
        raise SandboxError(str(_last_error("打开 NUL")))
    if not api.k32.SetHandleInformation(wintypes.HANDLE(handle), 1, 1):
        api.k32.CloseHandle(handle)
        raise SandboxError(str(_last_error("SetHandleInformation")))
    return int(handle)


def _job_for(config: Any) -> int:
    api = _api()
    job = api.k32.CreateJobObjectW(None, None)
    if not job:
        raise SandboxError(str(_last_error("CreateJobObject")))
    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    memory_mb = int(getattr(config, "job_memory_mb", 0) or 0)
    if memory_mb > 0:
        info.BasicLimitInformation.LimitFlags |= _JOB_OBJECT_LIMIT_PROCESS_MEMORY
        info.ProcessMemoryLimit = memory_mb * 1024 * 1024
    process_limit = int(getattr(config, "job_process_limit", 0) or 0)
    if process_limit > 0:
        info.BasicLimitInformation.LimitFlags |= _JOB_OBJECT_LIMIT_ACTIVE_PROCESS
        info.BasicLimitInformation.ActiveProcessLimit = process_limit
    if not api.k32.SetInformationJobObject(
            job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(info), ctypes.sizeof(info)):
        api.k32.CloseHandle(job)
        raise SandboxError(str(_last_error("SetInformationJobObject")))
    return int(job)


def _read_limited(path: Path) -> str:
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    if len(data) > MAX_OUTPUT_BYTES:
        data = data[:MAX_OUTPUT_BYTES]
    for encoding in ("utf-8", locale.getpreferredencoding(False), "mbcs"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


def _terminate(api: _WinAPI, job: int, proc: int) -> None:
    if job:
        api.k32.TerminateJobObject(wintypes.HANDLE(job), 1)
    elif proc:
        api.k32.TerminateProcess(wintypes.HANDLE(proc), 1)
    if proc:
        api.k32.WaitForSingleObject(wintypes.HANDLE(proc), 5000)


def run_as_appcontainer(
    command: list[str],
    *,
    cwd: str | Path,
    env: dict[str, str] | None = None,
    timeout: int = 120,
    stop_event: threading.Event | None = None,
    config: Any = None,
) -> SandboxResult:
    """以 AppContainer 身份运行 argv；失败时返回 error（调用方 fail closed）。"""
    if os.name != "nt":
        return SandboxResult(error="Windows AppContainer 沙箱只在 Windows 可用")
    if not command or not str(command[0]).strip():
        return SandboxResult(error="命令为空")
    if any("\x00" in str(part) for part in command):
        return SandboxResult(error="命令包含 NUL 字符")
    api = _api()
    project = Path(cwd).expanduser().resolve()
    if not project.is_dir():
        return SandboxResult(error=f"沙箱工作目录不存在：{project}")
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
    try:
        _enable_privileges()
        sid, sid_str = _ensure_profile(profile)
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
        size = ctypes.c_size_t()
        api.k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        attr_buf = ctypes.create_string_buffer(size.value)
        if not api.k32.InitializeProcThreadAttributeList(
                attr_buf, 1, 0, ctypes.byref(size)):
            raise SandboxError(str(_last_error("InitializeProcThreadAttributeList")))
        sec = _SECURITY_CAPABILITIES(ctypes.c_void_p(sid.value), None, 0, 0)
        if not api.k32.UpdateProcThreadAttribute(
                attr_buf, 0, _PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
                ctypes.byref(sec), ctypes.sizeof(sec), None, None):
            raise SandboxError(str(_last_error("UpdateProcThreadAttribute")))
        si.lpAttributeList = ctypes.cast(attr_buf, ctypes.c_void_p)
        token = wintypes.HANDLE()
        if not api.a32.OpenProcessToken(
                api.k32.GetCurrentProcess(), _TOKEN_ALL_ACCESS,
                ctypes.byref(token)):
            raise SandboxError(str(_last_error("OpenProcessToken")))
        job = _job_for(config)
        pi = _PROCESS_INFORMATION()
        flags = (_CREATE_UNICODE_ENVIRONMENT | _CREATE_NO_WINDOW
                 | _CREATE_SUSPENDED | _EXTENDED_STARTUPINFO_PRESENT)
        try:
            ok = api.a32.CreateProcessAsUserW(
                token, None, cmdline, None, None, True, flags,
                ctypes.cast(envbuf, ctypes.c_void_p), str(project),
                ctypes.cast(ctypes.byref(si), ctypes.POINTER(_STARTUPINFOW)),
                ctypes.byref(pi))
            if not ok:
                raise SandboxError(str(_last_error("CreateProcessAsUser")))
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
        if job:
            try:
                api.k32.CloseHandle(wintypes.HANDLE(job))
            except Exception:  # noqa: BLE001
                pass


def status(profile: str = "OrcsySandbox") -> dict:
    """只读状态探测（设置页/诊断用）；不会启动进程。"""
    if os.name != "nt":
        return {"supported": False, "available": False,
                "message": "当前平台不是 Windows"}
    try:
        _enable_privileges()
        _sid, sid = _ensure_profile(profile)
        return {"supported": True, "available": True,
                "profile": profile, "sid": sid}
    except SandboxUnavailable as e:
        return {"supported": True, "available": False,
                "profile": profile, "message": str(e)}
    except SandboxError as e:
        return {"supported": True, "available": False,
                "profile": profile, "message": str(e)}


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

