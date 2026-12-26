"""命令子进程管理：进程树终止、子进程登记、停止感知等待与输出自适应解码。"""

from __future__ import annotations

import os
import subprocess
import threading
import time
from typing import TYPE_CHECKING

from orcsy.tools.cmd.env import _NO_WINDOW, _windows_startupinfo, log

if TYPE_CHECKING:
    from orcsy.tools import ToolContext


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


__all__ = [
    "_CHILD_PROCS",
    "_CHILD_PROCS_LOCK",
    "_CommandTimeout",
    "TaskStopped",
    "_kill_process_tree",
    "kill_running_children",
    "register_child_proc",
    "unregister_child_proc",
    "_ANSI_CP",
    "_decode_proc_output",
    "_wait_with_stop",
    "_drain_after_kill",
]
