"""Windows 沙箱低层 WinAPI 封装：ctypes 结构/常量、API 绑定、账户/ACL 台账与作业对象。（从 orcsy/windows_sandbox.py 拆出，P1 巨石文件拆分）"""

from __future__ import annotations

import ctypes
import locale
import os
import shutil
import subprocess
import sys
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from orcsy.runtime.logging_setup import get_logger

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
class _SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]
class _USER_INFO_1(ctypes.Structure):
    _fields_ = [("name", wintypes.LPWSTR), ("password", wintypes.LPWSTR),
                ("password_age", wintypes.DWORD), ("priv", wintypes.DWORD),
                ("home_dir", wintypes.LPWSTR), ("comment", wintypes.LPWSTR),
                ("flags", wintypes.DWORD), ("script_path", wintypes.LPWSTR)]
class _USER_INFO_1003(ctypes.Structure):
    _fields_ = [("password", wintypes.LPWSTR)]
class _LOCALGROUP_MEMBERS_INFO_0(ctypes.Structure):
    _fields_ = [("sid", ctypes.c_void_p)]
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
# 本地用户模式（localuser）：用 CreateProcessWithLogonW（runas 底层，调用者
# 不需要 SeAssignPrimaryTokenPrivilege）；LOGON_WITH_PROFILE 才是真实用户令牌
_LOGON_WITH_PROFILE = 0x00000001
_USER_PRIV_USER = 1
_UF_SCRIPT = 0x0001
_UF_NORMAL_ACCOUNT = 0x0200
_UF_DONT_EXPIRE_PASSWD = 0x10000
_NERR_USER_EXISTS = 2224
_NERR_USER_NOT_FOUND = 2221
_ERROR_MEMBER_IN_ALIAS = 1378
_SID_BUILTIN_USERS = "S-1-5-32-545"
_INTERNET_CLIENT_SID = "S-1-15-3-1"  # internetClient 能力（network_mode=full）
class _WinAPI:
    def __init__(self) -> None:
        win_dll = ctypes.WinDLL
        self.k32 = win_dll("kernel32", use_last_error=True)
        self.a32 = win_dll("advapi32", use_last_error=True)
        self.u32 = win_dll("userenv", use_last_error=True)
        self.n32 = win_dll("netapi32", use_last_error=True)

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
        self.a32.ConvertStringSidToSidW.argtypes = [
            wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
        self.a32.ConvertStringSidToSidW.restype = wintypes.BOOL
        self.a32.LogonUserW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
            wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        self.a32.LogonUserW.restype = wintypes.BOOL
        self.a32.CreateProcessWithLogonW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPWSTR,
            wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
            ctypes.POINTER(_STARTUPINFOW), ctypes.POINTER(_PROCESS_INFORMATION)]
        self.a32.CreateProcessWithLogonW.restype = wintypes.BOOL
        self.a32.LookupAccountNameW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
            ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD)]
        self.a32.LookupAccountNameW.restype = wintypes.BOOL
        self.a32.LookupAccountSidW.argtypes = [
            wintypes.LPCWSTR, ctypes.c_void_p, wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD)]
        self.a32.LookupAccountSidW.restype = wintypes.BOOL
        self.n32.NetUserAdd.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
        self.n32.NetUserAdd.restype = wintypes.DWORD
        self.n32.NetUserSetInfo.argtypes = [
            wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_void_p, ctypes.c_void_p]
        self.n32.NetUserSetInfo.restype = wintypes.DWORD
        self.n32.NetUserDel.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        self.n32.NetUserDel.restype = wintypes.DWORD
        self.n32.NetLocalGroupAddMembers.argtypes = [
            wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_void_p, wintypes.DWORD]
        self.n32.NetLocalGroupAddMembers.restype = wintypes.DWORD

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
                "Windows AppContainer 模式需要 SeAssignPrimaryTokenPrivilege/"
                "SeIncreaseQuotaPrivilege，但本机管理员令牌未授予该特权（组策略"
                "「替换进程级令牌」未包含当前账户）。可改用 localuser 低权限本地"
                "用户模式（走 CreateProcessWithLogonW，无需该特权）或 Runner。")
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
    """给沙箱身份 SID 授权；按路径/SID/权限缓存，避免每条命令重复 icacls。

    授权同时记入 state/windows_sandbox_grants.json（跨重启台账），
    「清理沙箱痕迹」据此逐条回收，不留孤儿 ACE。
    """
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
        raise SandboxError(f"授予沙箱身份访问失败：{resolved}：{e}") from e
    if proc.returncode != 0:
        detail = proc.stderr[-300:].decode("mbcs", "replace").strip()
        raise SandboxError(
            f"授予沙箱身份访问失败：{resolved}（icacls 退出码 "
            f"{proc.returncode}）{('：' + detail) if detail else ''}")
    _ACL_GRANTED.add(key)
    _record_grant(resolved, sid_str, rights)
_GRANTS_DIR: Path | None = None
def configure_grants_dir(path: str | Path | None) -> None:
    """由 AppState 注入配置目录下的 state/；缺省回退 claims_state_dir（测试）。"""
    global _GRANTS_DIR
    _GRANTS_DIR = Path(path) if path else None
def _grants_file() -> Path:
    if _GRANTS_DIR is not None:
        return _GRANTS_DIR / "windows_sandbox_grants.json"
    from orcsy.runtime.claims import claims_state_dir
    return Path(claims_state_dir()) / "windows_sandbox_grants.json"
def _load_grants() -> list[dict[str, str]]:
    import json
    try:
        data = json.loads(_grants_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [g for g in data if isinstance(g, dict) and g.get("path") and g.get("sid")]
def _record_grant(resolved: str, sid_str: str, rights: str) -> None:
    import json
    grants = _load_grants()
    entry = {"path": resolved, "sid": sid_str, "rights": rights}
    if entry in grants:
        return
    grants.append(entry)
    target = _grants_file()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(grants, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(target)
    except OSError as e:
        # 台账写失败不阻断执行（内存缓存仍在）；但卸载清理可能漏掉该条——记 warning
        log.warning("沙箱 ACL 台账写入失败（清理时可能遗漏 %s）：%s", resolved, e)
def _localuser_sid(name: str) -> str | None:
    """LookupAccountName 取本地账户 SID；账户不存在返回 None（不创建）。"""
    api = _api()
    sid_buf = ctypes.create_string_buffer(68)
    sid_size = wintypes.DWORD(68)
    domain_buf = ctypes.create_unicode_buffer(256)
    domain_size = wintypes.DWORD(256)
    use = wintypes.DWORD()
    if not api.a32.LookupAccountNameW(
            None, name, sid_buf, ctypes.byref(sid_size),
            domain_buf, ctypes.byref(domain_size), ctypes.byref(use)):
        return None
    sid_text = wintypes.LPWSTR()
    if not api.a32.ConvertSidToStringSidW(
            ctypes.cast(sid_buf, ctypes.c_void_p), ctypes.byref(sid_text)):
        return None
    try:
        return str(sid_text.value or "")
    finally:
        api.k32.LocalFree(sid_text)
def _users_group_name() -> str:
    """BUILTIN\\Users 的本地化组名（英语 Users / 中文用户组…），按 SID 反查。"""
    api = _api()
    sid = ctypes.c_void_p()
    if not api.a32.ConvertStringSidToSidW(_SID_BUILTIN_USERS, ctypes.byref(sid)):
        return "Users"
    try:
        name_buf = ctypes.create_unicode_buffer(256)
        name_size = wintypes.DWORD(256)
        domain_buf = ctypes.create_unicode_buffer(256)
        domain_size = wintypes.DWORD(256)
        use = wintypes.DWORD()
        if api.a32.LookupAccountSidW(
                None, sid, name_buf, ctypes.byref(name_size),
                domain_buf, ctypes.byref(domain_size), ctypes.byref(use)):
            return str(name_buf.value or "Users")
        return "Users"
    finally:
        api.k32.LocalFree(sid)
def _ensure_local_user(name: str) -> tuple[str, str]:
    """创建/复用低权限本地用户并重置随机密码；返回 (sid_str, password)。

    - 账户只进 BUILTIN\\Users（非管理员）；密码每次运行随机重置，不落盘、
      不入 SecretStore——旧密码立即失效，他人即使拿到账户也无法登录。
    - 用 CreateProcessWithLogonW（见 run 路径）启动进程，因此**不需要**
      SeAssignPrimaryTokenPrivilege；只需管理员（NetUser* 语义）。
    """
    import secrets
    api = _api()
    password = secrets.token_urlsafe(18) + "Aa1!"
    sid_str = _localuser_sid(name)
    if sid_str is None:
        info = _USER_INFO_1(
            name=name, password=password, password_age=0,
            priv=_USER_PRIV_USER, home_dir=None,
            comment="Orcsy Agent command sandbox (low-privilege local user)",
            flags=_UF_SCRIPT | _UF_NORMAL_ACCOUNT | _UF_DONT_EXPIRE_PASSWD,
            script_path=None)
        rc = api.n32.NetUserAdd(None, 1, ctypes.byref(info), None)
        if rc not in (0, _NERR_USER_EXISTS):
            raise SandboxUnavailable(
                f"创建沙箱本地用户 {name} 失败（NetUserAdd 错误 {rc}）；"
                "需要管理员权限，且账户策略不能阻止创建本地用户")
        sid_str = _localuser_sid(name)
        if not sid_str:
            raise SandboxUnavailable(f"沙箱本地用户 {name} 创建后无法查询 SID")
    # 每次运行重置随机密码：旧会话/旧密码立即失效
    pwd_info = _USER_INFO_1003(password=password)
    rc = api.n32.NetUserSetInfo(None, name, 1003, ctypes.byref(pwd_info), None)
    if rc != 0:
        raise SandboxUnavailable(
            f"重置沙箱本地用户 {name} 密码失败（NetUserSetInfo 错误 {rc}）")
    # 确保在 Users 组（NetUserAdd 不保证组成员）；已在组内时忽略 1378
    member = _LOCALGROUP_MEMBERS_INFO_0()
    member_sid = ctypes.c_void_p()
    if not api.a32.ConvertStringSidToSidW(sid_str, ctypes.byref(member_sid)):
        raise SandboxUnavailable("无法转换沙箱用户 SID")
    try:
        member.sid = member_sid
        rc = api.n32.NetLocalGroupAddMembers(
            None, _users_group_name(), 0, ctypes.byref(member), 1)
        if rc not in (0, _ERROR_MEMBER_IN_ALIAS):
            raise SandboxUnavailable(
                f"把沙箱用户 {name} 加入 Users 组失败（错误 {rc}）")
    finally:
        api.k32.LocalFree(member_sid)
    return sid_str, password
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
]
