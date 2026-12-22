"""终端命令执行、子进程生命周期管控与本机开发工具链环境探测。

从原 orcsy/tools.py 逐字拆分（Phase 3 渐进式重构 Stage 1）：
- run_command 工具执行；Windows 窗口隐藏、子进程树安全终止与强制停止信号响应；
- PATH 注册表现读与环境自适应补全；UTF-8 / ANSI (GBK) 跨平台编码自适应容错解码。
唯一有意增量：`_registry_path_entries` / `_TOOL_PATH_DIRS` 的测试打桩感知桥
（保持 `orcsy.tools` 命名空间 monkeypatch 行为与重构前逐字节一致）。
"""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from .logging_setup import get_logger
from .runner import RunnerError, RunnerUnavailable, get_runner
from .tool_specs import DEFAULT_ALLOWED_COMMANDS

if TYPE_CHECKING:
    from .tools import ToolContext

log = get_logger("tools.cmd")

MAX_OUTPUT_CHARS = 6000

# 终端控制序列/不可见字符：防止命令输出里的颜色码、退格、零宽字符被模型
# 原样抄进源码。只清终端噪声，不改变正常换行/制表符。
_ANSI_ESCAPE_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_INVISIBLE_CHAR_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
# shell 运算符作为独立 argv 时几乎一定是把 shell 语法误塞进 shell=False 的工具
_SHELL_OPERATOR_ARGS = frozenset({
    "&&", "||", ";", "|", ">", ">>", "<", "2>", "2>&1",
})


def _clean_terminal_output(text: str) -> str:
    """清理终端 ANSI/控制字符，统一换行，避免污染源码。"""
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _ANSI_ESCAPE_RE.sub("", text)
    text = _CONTROL_CHAR_RE.sub("", text)
    return _INVISIBLE_CHAR_RE.sub("", text)


def _platform_command_hint() -> str:
    if os.name == "nt":
        return ("当前是 Windows：先用 where / Get-Command 确认命令是否存在，"
                "再改用 PowerShell/cmd 或原生 .exe；不要继续尝试 Unix 专用命令"
                "（ls/cat/grep/export/rm 等）。")
    return ("当前是 Unix/Linux：先用 which 确认命令是否存在，再改用 sh/bash "
            "等价命令；不要继续尝试 PowerShell/cmd/Windows 盘符路径。")

# 验证类命令分类（完成证据）：只认测试/构建/静态检查的常见入口，避免把
# `cat`/`ls` 之类的普通命令算成「已运行验证」。返回 test/build/lint/typecheck/空。
_TEST_CMD_RE = re.compile(
    r"\b(?:pytest|py\.test|unittest|jest|vitest|mocha|playwright|cypress|ctest)\b"
    r"|\b(?:python[0-9.]*)\s+-m\s+(?:pytest|unittest)\b"
    r"|\b(?:go|cargo|dotnet|mvn|gradle|gradlew)\b\s+(?:test|verify)\b"
    r"|\b(?:npm|yarn|pnpm|bun)\b\s+(?:run\s+)?test\b",
    re.IGNORECASE)
_TYPECHECK_CMD_RE = re.compile(
    r"\b(?:tsc|mypy|pyright)\b", re.IGNORECASE)
_LINT_CMD_RE = re.compile(
    r"\b(?:ruff|eslint|flake8|pylint|golangci-lint|stylelint)\b", re.IGNORECASE)
_BUILD_CMD_RE = re.compile(
    r"\b(?:cargo|go|dotnet)\b\s+build\b"
    r"|\b(?:mvn|gradle|gradlew)\b\s+(?:package|build|install)\b"
    r"|\b(?:npm|yarn|pnpm|bun)\b\s+(?:run\s+)?build\b"
    r"|\b(?:cmake)\b\s+--build\b|\bmake\b",
    re.IGNORECASE)


def classify_verification(command: list[str]) -> str:
    """把命令归类为 test/build/lint/typecheck；空串 = 非验证类命令。"""
    if not command:
        return ""
    # 只看版本/帮助/仅收集不执行，不算验证证据
    if any(str(c).lower() in ("--version", "--help", "-h",
                              "--collect-only", "--co") for c in command[1:]):
        return ""
    joined = " ".join(Path(str(c)).name.lower().removesuffix(".exe")
                      for c in command)
    for pattern, kind in ((_TEST_CMD_RE, "test"), (_TYPECHECK_CMD_RE, "typecheck"),
                          (_LINT_CMD_RE, "lint"), (_BUILD_CMD_RE, "build")):
        if pattern.search(joined):
            return kind
    return ""


def _record_verification(ctx: ToolContext, kind: str, tool_name: str,
                         exit_code: int) -> None:
    """把验证命令结果记入完成证据（只存类别/退出码/工具名，不存命令参数）。"""
    if not kind:
        return
    entries = ctx.evidence.setdefault("verification", [])
    if len(entries) >= 20:
        return
    entries.append({"kind": kind, "exit_code": int(exit_code),
                    "tool": str(tool_name or "")[:40]})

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

# 依赖拉取类网络失败的常见特征（用于给出镜像/代理提示，而不是让模型瞎重试）
_NETWORK_FAIL_RE = re.compile(
    r"unexpected EOF|i/o timeout|connection reset|connection refused|"
    r"TLS handshake|proxyconnect|dial tcp|no such host|temporary failure|"
    r"ETIMEDOUT|ECONNRESET|ECONNREFUSED|network is unreachable|"
    r"Failed to establish a new connection|Read timed out|"
    r"could not fetch|cannot download|连接被重置|连接超时|网络不可达",
    re.IGNORECASE,
)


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


# ---- 任务启动扫描：本机工具地图（进系统提示词）+ 可选写用户 PATH ----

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


# 正在运行的 Agent 子进程（git/pytest/npm 等），程序退出时统一终止，避免孤儿进程
_CHILD_PROCS: set = set()
_CHILD_PROCS_LOCK = threading.Lock()


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """终止子进程及其整棵进程树。

    proc.kill() 只杀直接子进程：Windows 上孙进程（如 powershell 里 Start-Job
    拉起的服务器）继承 stdout/stderr 管道句柄，仍握着管道就等不到 EOF，
    调用方随后的 communicate() 会永久挂起。taskkill /T 按父子关系整树终止，
    管道句柄随之释放；POSIX 在 run_command 启动时已 `start_new_session=True`，
    这里按进程组 killpg 才能覆盖孙进程（仅对独立进程组生效，避免误杀 App 组）。
    """
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            startupinfo=_windows_startupinfo(),
            creationflags=_NO_WINDOW,
        )
        if proc.poll() is None:  # taskkill 失败（如权限）：兜底直杀
            proc.kill()
        return
    try:
        pgid = os.getpgid(proc.pid)
        if pgid != os.getpgrp():
            os.killpg(pgid, 9)
            return
    except (OSError, ProcessLookupError):
        pass
    proc.kill()


def kill_running_children() -> int:
    """终止所有仍在运行的 Agent 子进程，返回终止数量。供程序退出时调用。"""
    killed = 0
    with _CHILD_PROCS_LOCK:
        procs = list(_CHILD_PROCS)
        _CHILD_PROCS.clear()
    for proc in procs:
        try:
            _kill_process_tree(proc)
            killed += 1
        except Exception:  # noqa: BLE001 — 退出清理尽力而为
            pass
    return killed


def register_child_proc(proc: subprocess.Popen) -> None:
    """注册一个运行中的子进程，供程序退出时统一杀灭。"""
    with _CHILD_PROCS_LOCK:
        _CHILD_PROCS.add(proc)


def unregister_child_proc(proc: subprocess.Popen) -> None:
    """注销已结束的子进程。"""
    with _CHILD_PROCS_LOCK:
        _CHILD_PROCS.discard(proc)


def check_command_allowed(command: list[str],
                          allowed: list[str] | None = None) -> tuple[bool, str]:
    """校验命令是否符合白名单约束（run_command 与 dev_server_start 共用）。"""
    if not command:
        return False, "错误：command 不能为空"
    exe = _EXE_SUFFIX_RE.sub("", Path(command[0]).name.lower())
    eff_allowed = allowed if allowed is not None else DEFAULT_ALLOWED_COMMANDS
    if not any(fnmatch.fnmatch(exe, pat.lower()) for pat in eff_allowed):
        return False, f"错误：命令 {exe} 不在白名单内（{', '.join(eff_allowed)}），如需放开请修改配置 allowed_commands"
    return True, ""


# 子进程输出乱码自愈：utf-8 优先，疑似乱码过多时回退系统 ANSI 代码页。
# 背景：Windows 原生命令（cmd/findstr/dir）按 ANSI 代码页输出（简中系统为
# cp936/GBK），用 utf-8 强解会把中文路径打成「乱码」。改为拿原始字节
# 自适应解码——utf-8 解出连续 U+FFFD 时按 ANSI 重解，两边都保真。
_ANSI_CP = "mbcs" if os.name == "nt" else "utf-8"


def _decode_proc_output(raw: bytes) -> str:
    """自适应解码子进程输出：utf-8 优先，出现 GBK 乱码时回退 ANSI 代码页。

    判定用「连续 U+FFFD」而不是「乱码占比」：长输出里只夹一段中文路径时，
    中文路径只占全文极小比例，按比例会漏判（实际日志踩坑）；而 GBK 的一个
    汉字至少产生 2 个连续 U+FFFD，utf-8 流里偶发损坏通常只有 1 个孤立字节。
    因此 bad >= 2 且 ANSI 解出的 U+FFFD 更少时才回退。UTF-16 BOM 单独处理。
    """
    if not raw:
        return ""
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le", errors="replace")
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    text = raw.decode("utf-8", errors="replace")
    if os.name != "nt":
        return text
    bad = text.count("\ufffd")
    if bad >= 2:
        try:
            alt = raw.decode(_ANSI_CP, errors="replace")
            # 回退解码的乱码更少才算改善（避免把真 utf-8 输出解坏）
            if alt.count("\ufffd") < bad:
                return alt
        except (LookupError, UnicodeDecodeError):
            pass
    return text


def tool_run_command(ctx: ToolContext, args: dict) -> str:
    command = [str(c) for c in args.get("command", [])]
    bad_ops = [arg for arg in command[1:] if arg in _SHELL_OPERATOR_ARGS]
    if bad_ops:
        return ("错误：run_command 直接执行 argv（shell=False），检测到 shell 运算符 "
                f"{', '.join(repr(x) for x in bad_ops)}。请拆成多次调用，或显式调用"
                "当前系统 shell（Windows：powershell/cmd；Unix：sh/bash）并把完整"
                "命令作为一个参数传入。")
    ok, err = check_command_allowed(command, ctx.allowed_commands)
    if not ok:
        return err
    verification_kind = classify_verification(command)
    tool_name = Path(command[0]).name if command else ""
    timeout = min(int(args.get("timeout_seconds", 120)), 600)
    # 配置了 Runner 时必须走 Runner；连接失败 fail closed，不回退本地执行。
    if get_runner() is not None:
        return _run_command_via_runner(
            ctx, command, timeout, verification_kind, tool_name)
    # 新装工具（本进程 PATH 快照里没有）自动到常见安装目录解析
    command = _resolve_new_install(command)
    original_cmd0 = Path(command[0]).name if command else ""
    # SEC-06：Windows 原生无 Runner 时用 AppContainer；失败必须 fail closed。
    if windows_sandbox_enabled(getattr(ctx, "sandbox", None)):
        return _run_command_via_windows_sandbox(
            ctx, command, timeout, verification_kind, tool_name)
    command = apply_command_sandbox(ctx, command)
    log.debug("run_command: %s (cwd=%s)", command, ctx.root)
    try:
        # Windows 上用任务对象/进程树终止；POSIX 建独立进程组，超时/停止时可
        # killpg 覆盖孙进程（否则 nohup/shell 派生的后台进程会逃逸）。
        # env 带上扩充 PATH：go 等工具派生子进程（编译器/链接器）时也能找到兄弟工具。
        # 输出按字节捕获后自适应解码（utf-8 → ANSI 回退）：原生命令（cmd/findstr）
        # 按 ANSI 代码页输出中文路径，utf-8 强解会打成乱码
        proc = subprocess.Popen(
            command, cwd=str(ctx.root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=False, shell=False,
            env=_augmented_env(ctx),
            startupinfo=_windows_startupinfo(),
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | _NO_WINDOW,
            start_new_session=(os.name == "posix"),
        )
    except FileNotFoundError:
        # 给可行动指引：模型常据此判断工具链缺失并转 blocked/调整方案，
        # 而不是反复盲试同一条命令浪费轮次
        return (f"错误：命令 {command[0]} 不存在（未安装或不在 PATH）。"
                + _platform_command_hint()
                + " 若是刚通过包管理器安装的工具，用绝对路径调用（如 "
                "\"C:\\Program Files\\Go\\bin\\go.exe\" version，白名单按文件名匹配）；"
                "若确认未安装，按 env-setup 技能安装；该项目若无法安装此工具链，"
                "不要反复重试，调用 finish（action=blocked）说明缺少的环境。")
    register_child_proc(proc)
    transaction = getattr(ctx, "transaction", None)
    if transaction is not None:
        try:
            pgid = os.getpgid(proc.pid) if os.name == "posix" else proc.pid
            transaction.note_process(proc.pid, pgid=pgid, cmd0=original_cmd0)
        except Exception:  # noqa: BLE001 — 事务台账旁路
            log.debug("登记 run_command 进程失败（忽略）", exc_info=True)
    try:
        stdout, stderr = _wait_with_stop(ctx, proc, timeout)
        code = proc.returncode
        _record_verification(ctx, verification_kind, tool_name, code)
    except _CommandTimeout as e:
        _record_verification(ctx, verification_kind, tool_name, -1)
        return f"错误：命令超时（>{timeout}s）\n{e.out[:MAX_OUTPUT_CHARS]}"
    finally:
        unregister_child_proc(proc)
        if transaction is not None:
            try:
                transaction.prune_dead_processes()
            except Exception:  # noqa: BLE001 — 事务台账旁路
                pass
    return _format_command_output(
        code, _decode_proc_output(stdout), _decode_proc_output(stderr))


def _format_command_output(code: int, stdout_text: str, stderr_text: str) -> str:
    """统一 run_command 的本地/Runner 输出格式（清理控制字符 + 截断 + 网络提示）。"""
    stdout_text = _clean_terminal_output(stdout_text)
    stderr_text = _clean_terminal_output(stderr_text)
    out = (stdout_text or "") + (("\n[stderr]\n" + stderr_text) if stderr_text else "")
    if len(out) > MAX_OUTPUT_CHARS:
        # 头尾保留：命令回显/进度在头部，报错摘要多在尾部
        out = out[:4000] + "\n…（中间输出过长，已省略）\n" + out[-2000:] + \
            f"\n…（输出过长，截断，退出码 {code}）"
    # 网络类失败（模块/依赖拉取 EOF、超时）：提示国内镜像与代理，别反复重试
    if code != 0 and _NETWORK_FAIL_RE.search(out):
        out += ("\n\n[环境提示] 该失败疑似网络问题（依赖拉取中断/超时）。"
                "国内网络建议在 config.yaml 的 env.vars 配置：\n"
                "  GOPROXY: https://goproxy.cn,direct   # Go 模块镜像\n"
                "  HTTP_PROXY / HTTPS_PROXY: http://127.0.0.1:<port>   # 有代理时\n"
                "Node 可用 npm config set registry https://registry.npmmirror.com；"
                "Python 可用 PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple。"
                "若是安装包本身下载失败（winget/官网不可达），按 env-setup 技能"
                "阶段二B 改国内镜像直下（如 Go 用 https://golang.google.cn/dl/，"
                "无需代理）。改配置后重试即可，不要盲目重复同一条命令。")
    return f"退出码 {code}\n{out or '（无输出）'}"


def _run_command_via_windows_sandbox(
    ctx: ToolContext, command: list[str], timeout: int,
    verification_kind: str, tool_name: str,
) -> str:
    """SEC-06：Windows 沙箱执行分支；不可用时 fail closed，绝不回退本地执行。"""
    from .windows_sandbox import run_as_appcontainer

    sandbox = getattr(ctx, "sandbox", None)
    win_cfg = getattr(sandbox, "windows", None)
    result = run_as_appcontainer(
        command,
        cwd=ctx.root,
        env=_augmented_env(ctx),
        timeout=timeout,
        stop_event=getattr(ctx, "stop_event", None),
        config=win_cfg,
    )
    if ctx.run_recorder is not None:
        try:
            ctx.run_recorder.event(
                "security_event", action="windows_sandbox",
                profile=str(getattr(win_cfg, "profile", "") or "OrcsySandbox"),
                mode=str(getattr(win_cfg, "mode", "appcontainer") or "appcontainer"),
                network=str(getattr(win_cfg, "network_mode", "off") or "off"),
                pid=int(result.pid or 0), ok=not bool(result.error))
        except Exception:  # noqa: BLE001 — 台账旁路
            pass
    if result.error:
        _record_verification(ctx, verification_kind, tool_name, -1)
        return ("错误：Windows 沙箱不可用（" + result.error
                + "）。已启用 Windows 沙箱，本次命令未执行；为避免静默降级为"
                "同用户执行，请修复沙箱配置/以管理员权限运行 Orcsy，或改用 Runner。")
    if result.cancelled:
        _record_verification(ctx, verification_kind, tool_name, -1)
        raise TaskStopped()
    if result.timed_out:
        _record_verification(ctx, verification_kind, tool_name, -1)
        out = result.stdout + (("\n[stderr]\n" + result.stderr) if result.stderr else "")
        return f"错误：命令超时（>{timeout}s）\n{out[:MAX_OUTPUT_CHARS]}"
    _record_verification(ctx, verification_kind, tool_name, result.code)
    return _format_command_output(result.code, result.stdout, result.stderr)


def _runner_command_env(ctx: ToolContext) -> dict[str, str]:
    """Runner 子命令环境：注入持久依赖目录（PIP_TARGET/PYTHONPATH），不影响 App 自身进程。"""
    env = dict(ctx.extra_env or {})
    deps_dir = os.environ.get("ORCSY_RUNNER_PYDEPS", "").strip()
    if deps_dir:
        env.setdefault("PIP_TARGET", deps_dir)
        env.setdefault("PIP_BREAK_SYSTEM_PACKAGES", "1")
        runner_os = os.environ.get("ORCSY_RUNNER_OS", "linux").strip().lower()
        sep = ";" if runner_os.startswith("win") else ":"
        existing = str(env.get("PYTHONPATH") or "").strip()
        env["PYTHONPATH"] = f"{deps_dir}{sep}{existing}" if existing else deps_dir
    return env


def _run_command_via_runner(ctx: ToolContext, command: list[str], timeout: int,
                            verification_kind: str, tool_name: str) -> str:
    """Runner 执行分支：外部容器只挂项目盘，失败时绝不回退本地。"""
    runner = get_runner()
    if runner is None:  # 理论上调用方已判断；防御式兜底
        return "错误：Runner 配置异常"
    transaction = getattr(ctx, "transaction", None)
    if transaction is not None:
        try:
            transaction.runner_used = True
        except Exception:  # noqa: BLE001 — 事务台账旁路
            pass
    try:
        result = runner.run(
            command,
            cwd=ctx.root,
            timeout=timeout,
            env=_runner_command_env(ctx),
            allowed_commands=ctx.allowed_commands,
            stop_event=ctx.stop_event,
            transaction_id=getattr(getattr(ctx, "transaction", None),
                                   "transaction_id", ""),
        )
    except RunnerUnavailable as e:
        return ("错误：Runner 不可用（"
                f"{e}）。已配置 Runner，但当前无法连接；为避免静默降级到不安全"
                "的本地执行，本次命令未执行。请检查 orcsy-runner 服务与 "
                "ORCSY_RUNNER_SOCKET 挂载。")
    except RunnerError as e:
        return f"错误：Runner 执行失败：{e}"

    if result.cancelled:
        _record_verification(ctx, verification_kind, tool_name, -1)
        raise TaskStopped()
    if result.timed_out:
        _record_verification(ctx, verification_kind, tool_name, -1)
        out = (result.stdout
               + (("\n[stderr]\n" + result.stderr) if result.stderr else ""))
        return f"错误：命令超时（>{timeout}s）\n{out[:MAX_OUTPUT_CHARS]}"
    if result.error:
        _record_verification(ctx, verification_kind, tool_name, -1)
        hint = ""
        if "不存在" in result.error or "not found" in result.error.lower():
            target = os.environ.get("ORCSY_RUNNER_OS", "linux").strip().lower()
            if target.startswith("win"):
                platform_hint = "Runner 目标是 Windows：用 where/Get-Command 与 PowerShell/cmd。"
            else:
                platform_hint = "Runner 目标是 Linux：用 which 与 sh/bash，勿用 PowerShell/cmd。"
            hint = ("。若是刚安装的工具，确认 Runner 镜像内已安装并在 PATH；"
                    "Runner 与 App 的 PATH 不共享。" + platform_hint)
        return f"错误：{result.error}{hint}"
    _record_verification(ctx, verification_kind, tool_name, result.code)
    return _format_command_output(result.code, result.stdout, result.stderr)


class _CommandTimeout(Exception):
    """run_command 超时的内部控制流异常（携带已捕获输出，由调用方转错误文本）。"""

    def __init__(self, out: str, timeout: int) -> None:
        self.out = out
        super().__init__(f"命令超时（>{timeout}s）")


def _wait_with_stop(ctx: ToolContext, proc: subprocess.Popen,
                    timeout: int) -> tuple[bytes, bytes]:
    """等待子进程结束，期间按 0.2s 切片检查强制停止信号。

    置位即整树杀进程并抛 TaskStopped（让工具循环立刻收尾，而不是等命令
    跑完）；超时仍返回 (b"", b"") 并让调用方按超时错误回报——回滚语义与
    旧版一致。两处收尾都必须用带超时的 communicate：杀进程树后若仍有
    句柄遗留（如孙进程未被 taskkill 覆盖的边角情况），无界 communicate
    会把执行线程永久挂住，停止信号也就再无人检查。
    输出按原始字节返回，由调用方 _decode_proc_output 自适应解码
    （utf-8 → ANSI 回退），兼顾跨平台编码差异。
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            return proc.communicate(timeout=0.2)
        except subprocess.TimeoutExpired:
            if ctx.stop_event is not None and ctx.stop_event.is_set():
                _kill_process_tree(proc)
                _drain_after_kill(proc)
                log.info("任务被用户强制停止：已终止子进程 %s", proc.args)
                raise TaskStopped() from None
            if time.monotonic() >= deadline:
                _kill_process_tree(proc)
                stdout, stderr = _drain_after_kill(proc)
                out = _decode_proc_output(stdout) + \
                    (("\n[stderr]\n" + _decode_proc_output(stderr)) if stderr else "")
                raise _CommandTimeout(out, timeout)  # noqa: B904 — 与原实现逐字一致


def _drain_after_kill(proc: subprocess.Popen,
                      grace: float = 5.0) -> tuple[bytes, bytes]:
    """杀掉进程树后回收管道内容；EOF 仍不来的话到点放弃并返回空。"""
    try:
        return proc.communicate(timeout=grace)
    except subprocess.TimeoutExpired:
        return b"", b""


class TaskStopped(Exception):
    """用户在看板强制停止任务：循环在轮次/工具边界抛出，执行器按 cancelled 收尾。

    不放在 dispatch_tool 的兜底 except 里吞掉——必须一路冒到执行器。
    """


CMD_TOOLS: dict[str, tuple[str, dict, object]] = {
    "run_command": (
        "Run a whitelisted command at the project root (tests/build/lint etc.) and return exit code and output.",
        {
            "type": "object",
            "properties": {
                "command": {"type": "array", "items": {"type": "string"},
                            "description": "argv list, e.g. [\"pytest\", \"-x\"]"},
                "timeout_seconds": {"type": "integer", "description": "Timeout seconds, default 120, max 600"},
            },
            "required": ["command"],
        },
        tool_run_command,
    ),
}

__all__ = [
    "CMD_TOOLS",
    "MAX_OUTPUT_CHARS",
    "REG_PATH_KEYS",
    "TaskStopped",
    "_CHILD_PROCS",
    "_NO_WINDOW",
    "_TOOL_PATH_DIRS",
    "_augmented_env",
    "_decode_proc_output",
    "_drain_after_kill",
    "_kill_process_tree",
    "_path_key",
    "_registry_path_entries",
    "_resolve_new_install",
    "_tool_path_dirs",
    "_wait_with_stop",
    "_windows_startupinfo",
    "check_command_allowed",
    "kill_running_children",
    "persist_path_dirs",
    "register_child_proc",
    "scan_tool_env",
    "tool_run_command",
    "unregister_child_proc",
    "windows_sandbox_enabled",
]
