"""命令执行环境与 PATH：工具链目录、PATH 增补与持久化、敏感环境变量净化、命令沙箱与 Windows 沙箱开关。"""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from orcsy.runtime.logging_setup import get_logger

if TYPE_CHECKING:
    from orcsy.tools import ToolContext


log = get_logger("tools.cmd")
# 无窗口实例（托盘 exe）派生控制台程序会闪黑窗，CREATE_NO_WINDOW 抑制之
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
def _windows_startupinfo() -> subprocess.STARTUPINFO | None:
    """Windows 下彻底隐藏控制台子进程窗口的 STARTUPINFO。

    配合 CREATE_NO_WINDOW 与 stdin=DEVNULL 使用，确保 Windows 窗口管理器
    在创建进程第一帧即以 SW_HIDE 初始，彻底杜绝控制台黑框闪烁。
    """
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
        si.wShowWindow = 0  # SW_HIDE
        return si
    return None
# 新装工具的可发现性 ----
# 本进程的 PATH 是启动时的快照：env-setup 技能用 winget 等装完工具后，新命令
# 不在快照里，run_command 会误报「命令不存在」。三招兜底：
# 1) 现读注册表用户/系统 PATH（Windows）：技能用 setx / SetEnvironmentVariable
#    (…,"User") 注册后，下一条命令立即可见，无需重启看板（ZCode 的 login-shell
#    环境捕获在 Windows 的等价物——GUI 进程的 PATH 不经过 shell 初始化）；
# 2) 常见安装目录（下表）每次调用现查，装到这些位置的工具立即可用；
# 3) 绝对路径调用按 basename（去 .exe/.cmd/.bat 后缀）过白名单，basename
#    在名单内即放行（如 D:\...\go.exe 等价于 go）。
_TOOL_PATH_DIRS = (
    r"%ProgramFiles%\Go\bin", r"%ProgramFiles%\nodejs", r"%ProgramFiles%\CMake\bin",
    r"%LOCALAPPDATA%\Programs\Go\bin", r"%LOCALAPPDATA%\Programs\Python",
    r"%LOCALAPPDATA%\Microsoft\WinGet\Links",   # winget 的命令符号链接目录
    r"%LOCALAPPDATA%\Microsoft\WindowsApps",
    r"%ProgramFiles%\Eclipse Adoptium",         # Temurin JDK（winget 装的 JDK 家）
    r"%ProgramFiles%\Java",                     # Oracle/Zulu 等其它 JDK
    r"~\.cargo\bin", r"~\go\bin", r"~\scoop\shims", r"~\.local\bin",
    "/usr/local/bin", "/usr/local/go/bin", "/opt/homebrew/bin",
)
_EXE_SUFFIX_RE = re.compile(r"\.(exe|cmd|bat)$", re.IGNORECASE)
# Windows 注册表 PATH 的两个来源：用户级（HKCU\Environment，setx 与
# [Environment]::SetEnvironmentVariable(…,"User") 写这里）与系统级
REG_PATH_KEYS = (
    ("HKEY_CURRENT_USER", r"Environment"),
    ("HKEY_LOCAL_MACHINE",
     r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
)
def _registry_path_entries() -> list[str]:
    """现读注册表里的用户/系统 PATH 目录（仅 Windows；失败静默返回空）。

    进程 PATH 是启动快照，Agent 装完工具注册新用户级 PATH 后看不到——这里
    每次调用现读（注册表查询开销可忽略），让新目录下一条命令即生效。
    REG_EXPAND_SZ 里的 %VAR% 用 expandvars 展开；跳过空串与未展开残留。
    """
    # 兼容桥：tests/test_env_setup.py 以 `T._registry_path_entries = ...`
    # 打桩 orcsy.tools 命名空间——还原到本模块实现时经此感知，行为与重构前一致
    tools_mod = sys.modules.get("orcsy.tools")
    if tools_mod is not None:
        patched = getattr(tools_mod, "_registry_path_entries", None)
        if patched is not None and patched is not _registry_path_entries:
            return patched()
    if os.name != "nt":
        return []
    try:
        import winreg
    except ImportError:  # pragma: no cover - 非 Windows 平台
        return []
    out: list[str] = []
    for hive_name, subkey in REG_PATH_KEYS:
        try:
            with winreg.OpenKey(getattr(winreg, hive_name), subkey) as key:
                raw, _ = winreg.QueryValueEx(key, "Path")
        except OSError:
            continue
        for entry in str(raw).split(os.pathsep):
            p = os.path.expandvars(entry.strip().strip('"'))
            if p and "%" not in p:
                out.append(p)
    return out
def _path_key(p: str) -> str:
    """PATH 目录去重键（Windows 大小写不敏感，尾部分隔符归一）。"""
    p = p.rstrip("/\\")
    return p.lower() if os.name == "nt" else p
def _tool_path_dirs() -> list[str]:
    """子进程 PATH 需要追加的目录：注册表最新 PATH + 常见安装目录（每次现查）。

    已在本进程 PATH 里的目录不重复追加；只保留真实存在的（目录可能刚被装出来，
    也可能卸载后残留注册表项）。注册表目录在前——用户真实 PATH 的优先级高于
    硬编码兜底目录。
    """
    # 兼容桥：tests/test_env_setup.py 以 `T._TOOL_PATH_DIRS = ...` 打桩
    tools_mod = sys.modules.get("orcsy.tools")
    tool_dirs = _TOOL_PATH_DIRS
    if tools_mod is not None:
        patched_dirs = getattr(tools_mod, "_TOOL_PATH_DIRS", None)
        if patched_dirs is not None and patched_dirs is not _TOOL_PATH_DIRS:
            tool_dirs = patched_dirs
    seen = {_path_key(p) for p in os.environ.get("PATH", "").split(os.pathsep)
            if p.strip()}
    out: list[str] = []
    candidates = _registry_path_entries() + [
        os.path.expandvars(os.path.expanduser(raw)) for raw in tool_dirs]
    for p in candidates:
        key = _path_key(p)
        if key in seen or not os.path.isdir(p):
            continue
        seen.add(key)
        out.append(p)
    return out
def _augmented_env(ctx: ToolContext | None = None) -> dict[str, str]:
    """子进程环境：PATH 追加常见安装目录 + 注入配置的自定义变量（代理/镜像等）。

    最小权限执行层（exec_sandbox）启用时先移除敏感环境变量（KEY/TOKEN/
    SECRET/PASSWORD/CREDENTIAL/AUTH），保留系统必需变量与显式 env.vars。
    """
    env = dict(os.environ)
    extra = os.pathsep.join(_tool_path_dirs())
    if extra:
        env["PATH"] = env.get("PATH", "") + os.pathsep + extra
    sandbox = getattr(ctx, "sandbox", None) if ctx is not None else None
    if sandbox is not None and getattr(sandbox, "enabled", False) and getattr(
            sandbox, "scrub_env", False):
        removed = _scrub_sensitive_env(env, sandbox)
        if removed and ctx is not None and getattr(ctx, "run_recorder", None) is not None:
            try:
                ctx.run_recorder.event("security_event", action="env_scrub",
                                       removed=removed[:20])
            except Exception:  # noqa: BLE001 — 台账旁路
                pass
    if ctx is not None and ctx.extra_env:
        env.update(ctx.extra_env)  # 用户显式配置优先于默认
    return env
# 系统必需变量：即使命中敏感词也不能删（否则 Windows 子进程直接起不来）
_ENV_KEEP = frozenset({
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP",
    "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
    "PROGRAMFILES", "PROGRAMFILES(X86)", "COMMONPROGRAMFILES", "OS",
    "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "USERNAME", "USERDOMAIN",
    "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TERM", "SHELL", "PWD", "HOSTNAME",
})
def _scrub_sensitive_env(env: dict[str, str], sandbox: object) -> list[str]:
    """按 glob 移除敏感环境变量；返回被移除的变量名。"""
    allow = {str(x).upper() for x in (getattr(sandbox, "env_allow", None) or [])}
    patterns = [str(x) for x in (getattr(sandbox, "env_deny_patterns", None) or [])]
    removed: list[str] = []
    for key in list(env):
        upper = key.upper()
        if upper in _ENV_KEEP or upper in allow:
            continue
        if any(fnmatch.fnmatch(upper, pattern.upper()) for pattern in patterns):
            env.pop(key, None)
            removed.append(key)
    return removed
def apply_command_sandbox(ctx: ToolContext, command: list[str]) -> list[str]:
    """给 Agent 命令套最小权限前缀（bwrap/firejail 等）；未配置则原样返回。"""
    sandbox = getattr(ctx, "sandbox", None)
    if sandbox is None or not getattr(sandbox, "enabled", False):
        return command
    prefix = list(getattr(sandbox, "command_prefix", None) or [])
    if not prefix:
        return command
    if ctx.run_recorder is not None:
        try:
            ctx.run_recorder.event("security_event", action="sandbox_prefix",
                                   prefix=" ".join(prefix)[:300])
        except Exception:  # noqa: BLE001 — 台账旁路
            pass
    return prefix + list(command)
def windows_sandbox_enabled(sandbox: object | None) -> bool:
    """SEC-06：Windows 原生 AppContainer 沙箱是否生效（Runner 优先，另行判断）。"""
    if os.name != "nt" or sandbox is None or not getattr(sandbox, "enabled", False):
        return False
    win = getattr(sandbox, "windows", None)
    return bool(win is not None and getattr(win, "enabled", False))
def _resolve_new_install(command: list[str]) -> list[str]:
    """命令在本进程 PATH 找不到时，到常见安装目录里找（裸名与 .exe/.cmd/.bat）。

    PATH 里已能解析的命令绝不改写（shutil.which 优先）——WindowsApps 的 0 字节
    执行别名等坑不碰；本目录候选也跳过 0 字节文件（同款别名陷阱）。
    """
    exe = command[0]
    if os.sep in exe or "/" in exe or Path(exe).anchor:
        return command  # 已是路径形态，交给 Popen
    if shutil.which(exe):
        return command  # 进程 PATH（含父进程注入的部分）能找到：保持原样
    suffixes = ("", ".exe", ".cmd", ".bat") if os.name == "nt" else ("",)
    for d in _tool_path_dirs():
        if "windowsapps" in d.lower():
            continue  # Microsoft Store 执行别名目录：0 字节占位，调了必 9009
        for suffix in suffixes:
            cand = Path(d) / (exe + suffix)
            if cand.is_file() and cand.stat().st_size > 0:
                return [str(cand), *command[1:]]
    return command
# 常见开发命令：启动项目时逐个解析，结果作为「本机工具」节注入系统提示词。
# 教训：npm 装在 %ProgramFiles%\nodejs 但看板进程 PATH 快照里没有，Agent
# 只能自己一轮轮探测绝对路径——扫描 + 提示词把这条路彻底省掉
_KNOWN_TOOLS = (
    "node", "npm", "npx", "pnpm", "yarn", "deno", "bun",
    "python", "pip", "uv", "poetry",
    "git", "go", "cargo", "rustc", "java", "javac", "dotnet", "cmake",
)
def scan_tool_env() -> dict:
    """扫描本机常用开发命令的绝对路径与需注入会话的目录（每次调用现查）。

    which 在扩充 PATH 的语义下解析（注册表最新 PATH + 常见安装目录，与
    run_command 实际用的 env 一致）；不跑 --version 子进程（太重）。
    返回 {tools: {命令: 绝对路径}, extra_dirs: [本次会话注入的目录]}。
    """
    path_value = _augmented_env().get("PATH", "")
    tools: dict[str, str] = {}
    for name in _KNOWN_TOOLS:
        found = shutil.which(name, path=path_value)
        if found:
            tools[name] = found
    return {"tools": tools, "extra_dirs": _tool_path_dirs()}
def _broadcast_env_change() -> None:
    """广播 WM_SETTINGCHANGE：让 Explorer 等后续新进程立即看到新用户 PATH。"""
    try:
        import ctypes
        HWND_BROADCAST = 0xFFFF
        SMTO_ABORTIFHUNG = 0x0002
        ctypes.windll.user32.SendMessageTimeoutW(
            HWND_BROADCAST, 0x001A, 0, "Environment", SMTO_ABORTIFHUNG, 2000, None)
    except Exception:  # noqa: BLE001 — 广播失败无碍，新登录会话自然生效
        pass
def persist_path_dirs(dirs: list[str]) -> list[str]:
    """把缺失目录追加写入 HKCU 用户 PATH（等价 setx，无需管理员；只增不删）。

    看板 env.path_autofix 开启时任务启动调用：Agent 会话内可用 ≠ 用户自己的
    终端可用，这里做持久修复。保留原值类型（REG_EXPAND_SZ 的 %VAR% 条目
    原样保留），写回前旧值先打日志（可回滚），写回后广播。幂等：无缺失时
    不写不广播。任何失败记日志返回空，绝不阻断任务启动。
    """
    if os.name != "nt" or not dirs:
        return []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                            winreg.KEY_READ | winreg.KEY_WRITE) as key:
            try:
                raw, vtype = winreg.QueryValueEx(key, "Path")
            except OSError:
                raw, vtype = "", winreg.REG_EXPAND_SZ
            raw_entries = [e for e in str(raw).split(os.pathsep) if e.strip()]
            existing = {_path_key(os.path.expandvars(e)) for e in raw_entries}
            add: list[str] = []
            for d in dirs:
                if _path_key(d) in existing or "windowsapps" in d.lower():
                    continue
                existing.add(_path_key(d))
                add.append(d)
            if not add:
                return []
            log.info("写用户 PATH 前的旧值（可回滚）：%s", raw)
            winreg.SetValueEx(key, "Path", 0,
                              vtype or winreg.REG_EXPAND_SZ,
                              os.pathsep.join(raw_entries + add))
    except OSError as e:
        log.warning("写用户 PATH 失败（不阻断任务）：%s", e)
        return []
    _broadcast_env_change()
    log.info("用户 PATH 已追加 %d 个目录：%s", len(add), ", ".join(add))
    return add


__all__ = [
    "log",
    "_NO_WINDOW",
    "_TOOL_PATH_DIRS",
    "_EXE_SUFFIX_RE",
    "REG_PATH_KEYS",
    "_ENV_KEEP",
    "_KNOWN_TOOLS",
    "_windows_startupinfo",
    "_registry_path_entries",
    "_path_key",
    "_tool_path_dirs",
    "_augmented_env",
    "_scrub_sensitive_env",
    "apply_command_sandbox",
    "windows_sandbox_enabled",
    "_resolve_new_install",
    "scan_tool_env",
    "_broadcast_env_change",
    "persist_path_dirs",
]
