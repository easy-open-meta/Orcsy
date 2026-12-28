"""测试网络辅助：统一使用系统分配的临时端口，避免固定端口并行冲突。

测试里的 HTTP/Mock 服务器一律绑定 `port=0`（或直接 `port=0` 的 make_server），
再用 `server_port(server)` 读取内核分配的实际端口；确实需要预先知道端口的
极少数场景可用 `pick_free_port()`（注意：取到端口到真正绑定之间仍有极小竞态，
优先让服务端自己绑定 0）。
"""

from __future__ import annotations

import socket
from typing import Any


def pick_free_port(host: str = "127.0.0.1") -> int:
    """向内核申请一个当前空闲的回环端口并立即释放。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def server_port(server: Any) -> int:
    """返回已绑定服务器（HTTPServer / RunnerServer 等）实际监听的端口。"""
    addr = getattr(server, "server_address", None)
    if isinstance(addr, tuple) and len(addr) >= 2:
        return int(addr[1])
    port = getattr(server, "server_port", None)
    if port is not None:
        return int(port)
    raise AttributeError(f"无法从 {type(server).__name__} 获取监听端口")


__all__ = ["pick_free_port", "server_port"]
