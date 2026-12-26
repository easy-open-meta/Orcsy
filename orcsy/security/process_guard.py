"""任务级进程/端口事务原语（SEC-01）。

职责边界：
- 只服务本机可信 CLI/命令的**清理**，不是 OS 沙箱；强隔离仍由 Runner 容器或
  `exec_sandbox.command_prefix` 提供。
- 记录进程组（POSIX）或根进程（Windows）的身份信息，回滚/收口时终止并校验
  端口释放；PID 复用通过 POSIX starttime/pgrp 校验，Windows 为 best effort。
- 端口探测为 best effort：Linux 读 `/proc/net/tcp{,6}` + `/proc/<pid>/fd`，
  Windows 解析 `netstat -ano`；无法探测时返回空并如实记录 0。

所有函数都不抛异常给任务主链路：清理失败只返回计数/空列表，调用方继续文件回滚。
"""

from __future__ import annotations

import os
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def isolation_level(exec_sandbox: object | None = None) -> str:
    """本次任务的隔离级别：runner / appcontainer / localuser / command_prefix / worktree。"""
    try:
        from orcsy.runtime.runner import get_runner

        if get_runner() is not None:
            return "runner"
    except Exception:  # noqa: BLE001 — 隔离级别探测不能阻断任务
        pass
    if (os.name == "nt" and exec_sandbox is not None
            and getattr(exec_sandbox, "enabled", False)):
        windows = getattr(exec_sandbox, "windows", None)
        if windows is not None and getattr(windows, "enabled", False):
            return ("localuser" if str(getattr(windows, "mode", "appcontainer"))
                    == "localuser" else "appcontainer")
    if (exec_sandbox is not None
            and getattr(exec_sandbox, "enabled", False)
            and getattr(exec_sandbox, "command_prefix", None)):
        return "command_prefix"
    return "worktree"


# ---------------------------------------------------------------- POSIX 进程信息

def _posix_stat(pid: int) -> dict[str, Any] | None:
    """读取 /proc/<pid>/stat 的关键字段；进程不存在/无权限返回 None。"""
    try:
        raw = Path(f"/proc/{int(pid)}/stat").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    # comm 可能包含空格/括号：从最后一个 ')' 之后切分
    rest = raw[raw.rfind(")") + 2:].split()
    if len(rest) < 20:
        return None
    try:
        return {
            "state": rest[0],
            "ppid": int(rest[1]),
            "pgrp": int(rest[2]),
            "start_id": rest[19],
        }
    except (IndexError, ValueError):
        return None


def _posix_cmd0(pid: int) -> str:
    try:
        raw = Path(f"/proc/{int(pid)}/cmdline").read_bytes()
    except OSError:
        return ""
    first = raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
    return Path(first).name[:120] if first else ""


def _group_pids(pgid: int) -> list[int]:
    """当前仍属于该进程组的所有 pid（Linux/POSIX /proc 扫描）。"""
    out: list[int] = []
    if not Path("/proc").is_dir() or not pgid:
        return out
    try:
        entries = list(Path("/proc").iterdir())
    except OSError:
        return out
    for entry in entries:
        if not entry.name.isdigit():
            continue
        stat = _posix_stat(int(entry.name))
        if stat is not None and stat["pgrp"] == int(pgid):
            out.append(int(entry.name))
    return out


# ---------------------------------------------------------------- Windows 进程信息

def _tasklist_alive(pid: int) -> bool:
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", f"PID eq {int(pid)}", "/NH"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=8, check=False,
            creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return False
    return str(int(pid)) in (proc.stdout or "")


def _windows_process_table() -> dict[int, int]:
    """{pid: ppid}；优先 PowerShell，失败返回空表（best effort）。"""
    script = ("Get-CimInstance Win32_Process | "
              "Select-Object ProcessId,ParentProcessId | ConvertTo-Json -Compress")
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=12, check=False, creationflags=_NO_WINDOW)
        import json
        data = json.loads((proc.stdout or "").strip() or "[]")
        rows = data if isinstance(data, list) else [data]
        table: dict[int, int] = {}
        for row in rows:
            if isinstance(row, dict):
                pid = int(row.get("ProcessId") or 0)
                ppid = int(row.get("ParentProcessId") or 0)
                if pid > 0:
                    table[pid] = ppid
        return table
    except Exception:  # noqa: BLE001 — 进程表探测失败按空表处理
        return {}


def _windows_descendants(roots: set[int]) -> set[int]:
    """沿父子链展开 root 的后代（PowerShell 不可用时只剩 root）。"""
    table = _windows_process_table()
    if not table:
        return set(roots)
    children: dict[int, list[int]] = {}
    for pid, ppid in table.items():
        children.setdefault(ppid, []).append(pid)
    out: set[int] = set()
    stack = [pid for pid in roots if pid > 0]
    while stack:
        pid = stack.pop()
        if pid in out:
            continue
        out.add(pid)
        stack.extend(children.get(pid, []))
    return out


# ---------------------------------------------------------------- 记录与清理

def make_record(pid: int, *, kind: str = "command", pgid: int | None = None,
                cmd0: str = "") -> dict[str, Any] | None:
    """生成一条进程记录；进程已退出/不可见返回 None。"""
    pid = int(pid or 0)
    if pid <= 0 or pid == os.getpid():
        return None
    if os.name == "posix":
        stat = _posix_stat(pid)
        if stat is None:
            return None
        group = int(pgid or stat["pgrp"])
        # 命令未建独立进程组（pgid == App 组）时，退化为按裸 pid 记录，
        # 绝不能把 App 自身进程组当作可杀目标。
        shared_group = group == os.getpgrp()
        if shared_group:
            group = pid
        return {
            "pid": pid,
            "pgid": group,
            "kind": str(kind or "command")[:20],
            "start_id": stat["start_id"],
            "cmd0": (cmd0 or _posix_cmd0(pid))[:120],
            "shared_group": shared_group,
        }
    if not _tasklist_alive(pid):
        return None
    return {
        "pid": pid,
        "pgid": int(pgid or pid),
        "kind": str(kind or "command")[:20],
        "start_id": "",
        "cmd0": (cmd0 or "")[:120],
    }


def _posix_record_alive(record: dict) -> bool:
    pgid = int(record.get("pgid") or record.get("pid") or 0)
    pid = int(record.get("pid") or 0)
    start_id = str(record.get("start_id") or "")
    # 退化记录（与 App 共享进程组）：只能按 pid 校验
    if record.get("shared_group"):
        stat = _posix_stat(pid)
        return bool(stat and (not start_id or stat["start_id"] == start_id))
    members = _group_pids(pgid)
    if not members:
        return False
    if pid and start_id:
        stat = _posix_stat(pid)
        # 组长还活着时必须 starttime 一致；组长已退出、组内仍有成员也算存活
        if stat is not None and stat["start_id"] != start_id:
            return False
    return True


def record_alive(record: dict) -> bool:
    if not isinstance(record, dict):
        return False
    if os.name == "posix":
        return _posix_record_alive(record)
    pid = int(record.get("pid") or 0)
    return pid > 0 and _tasklist_alive(pid)


def kill_records(records: list[dict]) -> int:
    """终止记录中的进程组/进程树，返回终止前仍存活的进程数（best effort）。"""
    alive = [r for r in records if record_alive(r)]
    if not alive:
        return 0
    if os.name == "posix":
        own = os.getpgrp()
        groups = {int(r.get("pgid") or r.get("pid")) for r in alive}
        groups.discard(own)
        count = 0
        for record in alive:
            pgid = int(record.get("pgid") or record.get("pid"))
            if record.get("shared_group"):
                count += 1  # 共享 App 组：只能按裸 pid 计数
            else:
                count += len(_group_pids(pgid))
        for pgid in groups:
            try:
                os.killpg(pgid, 9)
            except (OSError, ProcessLookupError):
                try:
                    os.kill(pgid, 9)
                except OSError:
                    pass
        return count
    killed = 0
    for record in alive:
        pid = int(record.get("pid") or 0)
        if pid <= 0 or pid == os.getpid():
            continue
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdin=subprocess.DEVNULL, capture_output=True,
                timeout=10, check=False, creationflags=_NO_WINDOW)
            killed += 1
        except (OSError, subprocess.SubprocessError):
            pass
    return killed


# ---------------------------------------------------------------- 端口探测

def _linux_socket_inodes(pids: set[int]) -> set[int]:
    inodes: set[int] = set()
    for pid in pids:
        fd_dir = Path(f"/proc/{int(pid)}/fd")
        try:
            fds = list(fd_dir.iterdir())
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if target.startswith("socket:["):
                try:
                    inodes.add(int(target[8:-1]))
                except ValueError:
                    pass
    return inodes


def _linux_ports_for_inodes(inodes: set[int]) -> set[int]:
    ports: set[int] = set()
    if not inodes:
        return ports
    for name in ("tcp", "tcp6"):
        path = Path(f"/proc/net/{name}")
        try:
            lines = path.read_text(encoding="utf-8").splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            fields = line.split()
            if len(fields) < 10 or fields[3] != "0A":  # 0A = LISTEN
                continue
            try:
                inode = int(fields[9])
                port = int(fields[1].rsplit(":", 1)[1], 16)
            except (ValueError, IndexError):
                continue
            if inode in inodes and port > 0:
                ports.add(port)
    return ports


def _windows_ports_for_pids(pids: set[int]) -> set[int]:
    if not pids:
        return set()
    try:
        proc = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=12, check=False, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return set()
    ports: set[int] = set()
    for line in (proc.stdout or "").splitlines():
        fields = line.split()
        if len(fields) < 5 or fields[0].upper() != "TCP":
            continue
        if fields[3].upper() != "LISTENING":
            continue
        try:
            pid = int(fields[4])
            port = int(fields[1].rsplit(":", 1)[1])
        except (ValueError, IndexError):
            continue
        if pid in pids and port > 0:
            ports.add(port)
    return ports


def _record_pids(records: list[dict]) -> set[int]:
    pids: set[int] = set()
    for record in records:
        if not record_alive(record):
            continue
        if os.name == "posix":
            pgid = int(record.get("pgid") or record.get("pid") or 0)
            if record.get("shared_group"):
                pids.add(pgid)
            else:
                pids.update(_group_pids(pgid))
        else:
            pids.add(int(record.get("pid") or 0))
    pids.discard(0)
    pids.discard(os.getpid())
    return pids


def listening_ports(records: list[dict]) -> set[int]:
    """记录中仍存活的进程组当前监听端口（best effort）。"""
    pids = _record_pids(records)
    if not pids:
        return set()
    if os.name == "posix":
        if not Path("/proc/net/tcp").is_file():
            return set()
        return _linux_ports_for_inodes(_linux_socket_inodes(pids))
    expanded = _windows_descendants(pids)
    return _windows_ports_for_pids(expanded)


def port_closed(port: int) -> bool:
    port = int(port or 0)
    if port <= 0:
        return True
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        try:
            sock.connect(("127.0.0.1", port))
            return False
        except OSError:
            return True


def wait_ports_closed(ports: set[int] | list[int], timeout: float = 3.0) -> int:
    """等待端口全部关闭，返回已关闭数量。"""
    pending = {int(p) for p in ports if int(p) > 0}
    total = len(pending)
    if not pending:
        return 0
    deadline = time.monotonic() + max(0.2, float(timeout))
    while pending and time.monotonic() < deadline:
        pending = {p for p in pending if not port_closed(p)}
        if pending:
            time.sleep(0.1)
    return total - len(pending)


def cleanup_records(records: list[dict] | None, ports: list[int] | None = None) -> dict:
    """终止记录中的进程并校验端口释放；返回 {killed, ports_released, ports}。"""
    records = [r for r in (records or []) if isinstance(r, dict)]
    known = {int(p) for p in (ports or []) if int(p) > 0}
    # 只把「清理前确实在监听」的端口计入释放数，避免把早已关闭的登记端口算成成果
    before = {p for p in known if not port_closed(p)} | listening_ports(records)
    killed = kill_records(records)
    released = wait_ports_closed(before, timeout=3.0)
    return {"killed": int(killed), "ports_released": int(released),
            "ports": sorted(before)}


__all__ = [
    "cleanup_records",
    "isolation_level",
    "kill_records",
    "listening_ports",
    "make_record",
    "port_closed",
    "record_alive",
    "wait_ports_closed",
]
