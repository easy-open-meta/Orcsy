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
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from orcsy.runtime.runner import RunnerError, RunnerUnavailable, get_runner
from orcsy.runtime.tool_specs import DEFAULT_ALLOWED_COMMANDS
from orcsy.tools.cmd.env import _ENV_KEEP as _ENV_KEEP
from orcsy.tools.cmd.env import _EXE_SUFFIX_RE as _EXE_SUFFIX_RE
from orcsy.tools.cmd.env import _KNOWN_TOOLS as _KNOWN_TOOLS
from orcsy.tools.cmd.env import _NO_WINDOW as _NO_WINDOW
from orcsy.tools.cmd.env import _TOOL_PATH_DIRS as _TOOL_PATH_DIRS
from orcsy.tools.cmd.env import REG_PATH_KEYS as REG_PATH_KEYS
from orcsy.tools.cmd.env import _augmented_env as _augmented_env
from orcsy.tools.cmd.env import _broadcast_env_change as _broadcast_env_change
from orcsy.tools.cmd.env import _path_key as _path_key
from orcsy.tools.cmd.env import _registry_path_entries as _registry_path_entries
from orcsy.tools.cmd.env import _resolve_new_install as _resolve_new_install
from orcsy.tools.cmd.env import _scrub_sensitive_env as _scrub_sensitive_env
from orcsy.tools.cmd.env import _tool_path_dirs as _tool_path_dirs
from orcsy.tools.cmd.env import _windows_startupinfo as _windows_startupinfo
from orcsy.tools.cmd.env import apply_command_sandbox as apply_command_sandbox
from orcsy.tools.cmd.env import log as log
from orcsy.tools.cmd.env import persist_path_dirs as persist_path_dirs
from orcsy.tools.cmd.env import scan_tool_env as scan_tool_env
from orcsy.tools.cmd.env import windows_sandbox_enabled as windows_sandbox_enabled
from orcsy.tools.cmd.proc import _ANSI_CP as _ANSI_CP
from orcsy.tools.cmd.proc import _CHILD_PROCS as _CHILD_PROCS
from orcsy.tools.cmd.proc import _CHILD_PROCS_LOCK as _CHILD_PROCS_LOCK
from orcsy.tools.cmd.proc import TaskStopped as TaskStopped
from orcsy.tools.cmd.proc import _CommandTimeout as _CommandTimeout
from orcsy.tools.cmd.proc import _decode_proc_output as _decode_proc_output
from orcsy.tools.cmd.proc import _drain_after_kill as _drain_after_kill
from orcsy.tools.cmd.proc import _kill_process_tree as _kill_process_tree
from orcsy.tools.cmd.proc import _wait_with_stop as _wait_with_stop
from orcsy.tools.cmd.proc import kill_running_children as kill_running_children
from orcsy.tools.cmd.proc import register_child_proc as register_child_proc
from orcsy.tools.cmd.proc import unregister_child_proc as unregister_child_proc

if TYPE_CHECKING:
    from orcsy.tools import ToolContext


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
# 依赖拉取类网络失败的常见特征（用于给出镜像/代理提示，而不是让模型瞎重试）
_NETWORK_FAIL_RE = re.compile(
    r"unexpected EOF|i/o timeout|connection reset|connection refused|"
    r"TLS handshake|proxyconnect|dial tcp|no such host|temporary failure|"
    r"ETIMEDOUT|ECONNRESET|ECONNREFUSED|network is unreachable|"
    r"Failed to establish a new connection|Read timed out|"
    r"could not fetch|cannot download|连接被重置|连接超时|网络不可达",
    re.IGNORECASE,
)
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
    from orcsy.security.windows_sandbox import run_as_appcontainer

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
