"""HTTP 处理器与服务器（从 orcsy/web.py 拆出，P1 巨石文件拆分）。

包含 `WebHandler`、`OrcsyHTTPServer`、`make_server`、页面加载与 PWA 静态资源；
对外仍经 `orcsy.web` 导入。"""

from __future__ import annotations

import socket
import threading
import time
from http.server import (
    BaseHTTPRequestHandler,
    ThreadingHTTPServer,
)

from orcsy.web.common import (
    log,
)
from orcsy.web.handler_assets import _APP_ICON_B64 as _APP_ICON_B64
from orcsy.web.handler_assets import _OFFLINE_HTML as _OFFLINE_HTML
from orcsy.web.handler_assets import _PAGE_CACHE as _PAGE_CACHE
from orcsy.web.handler_assets import _SW_JS as _SW_JS
from orcsy.web.handler_assets import _load_page as _load_page
from orcsy.web.handler_get import WebGetMixin
from orcsy.web.handler_post import WebPostMixin
from orcsy.web.handler_request import WebRequestMixin
from orcsy.web.state import AppState


class WebHandler(WebRequestMixin, WebGetMixin, WebPostMixin, BaseHTTPRequestHandler):
    state: AppState  # 由 make_server 注入
    # HTTP/1.1：启用 keep-alive（看板 5s 轮询少建连），前提是所有响应都带
    # Content-Length —— _json/_html 均已设置
    protocol_version = "HTTP/1.1"
    # 空闲 keep-alive 连接 75s 自动断（http.server 默认无超时，客户端不复用
    # 连接时服务端线程会无限堆积：e2e 连发压测下线程耗尽 → 新连接被 reset）
    timeout = 75

    # ---- 基础设施 ----


class OrcsyHTTPServer(ThreadingHTTPServer):
    """带活动连接跟踪的 ThreadingHTTPServer。

    HTTP/1.1 keep-alive 下，浏览器会保留长连接；只关闭监听 socket 时，
    这些已建立的连接仍可由请求线程继续服务，表现为「托盘已退出、页面还能
    操作」。退出时主动 shutdown/close 所有活动连接，确保看板立刻不可用，
    也避免请求线程拖住进程收尾。
    """

    daemon_threads = True
    # 默认 listen backlog 只有 5：e2e/移动端弱网重试等短时并发连发会溢出
    # accept 队列，Windows 下表现为 ConnectionReset(10054)/拒连。128 是
    # http.server 高并发场景的常规取值，listen 开销可忽略。
    request_queue_size = 128

    def __init__(self, server_address, handler_cls):  # type: ignore[no-untyped-def]
        super().__init__(server_address, handler_cls)
        self._active_lock = threading.Lock()
        self._active_sockets: set[socket.socket] = set()

    def process_request(self, request, client_address):  # type: ignore[no-untyped-def]
        with self._active_lock:
            self._active_sockets.add(request)
        try:
            super().process_request(request, client_address)
        except Exception:
            # 线程创建失败等资源性异常（长任务后期线程/句柄紧张时高发）：
            # 放任上抛会让基类 serve_forever 的 accept 循环整个死亡——监听
            # socket 还开着、TCP 握手照常完成，但永远没人取连接处理，浏览器
            # 表现为 ERR_CONNECTION_TIMED_OUT（进程与托盘看着都"活着"）。
            # 这里丢弃该连接、留证据、继续监听；BaseException 仍照常穿透。
            with self._active_lock:
                self._active_sockets.discard(request)
            log.exception("为 %s 创建处理线程失败（资源紧张），已丢弃该连接",
                          client_address)
            self.shutdown_request(request)

    def shutdown_request(self, request):  # type: ignore[no-untyped-def]
        try:
            super().shutdown_request(request)
        finally:
            with self._active_lock:
                self._active_sockets.discard(request)

    def close_active_connections(self) -> int:
        """强制断开所有已建立的连接（含 keep-alive 空闲连接），返回数量。"""
        with self._active_lock:
            sockets = list(self._active_sockets)
            self._active_sockets.clear()
        for sock in sockets:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        return len(sockets)

    def serve_forever(self, poll_interval: float = 0.5) -> None:  # type: ignore[override]
        """带自愈的 accept 循环。

        基类 serve_forever 循环里任何一处异常（线程创建失败、selector 瞬时
        抖动、service_actions 抛错）都会让 accept 循环整体退出：监听 socket
        仍在，TCP 握手照常完成，但永远没人取连接——浏览器全部表现为
        ERR_CONNECTION_TIMED_OUT，进程/托盘看着都"活着"，极难排查。长任务
        跑几十上百轮命令后线程/句柄资源紧张，正是这类异常的高发期。
        这里逐次吞掉 Exception 并短歇重试，让监听循环不因单条连接的意外
        而死亡；shutdown()（托盘退出/收尾）仍正常返回，Ctrl+C 照常穿透。
        """
        while True:
            try:
                super().serve_forever(poll_interval)
                return  # shutdown() 被调用 → 正常退出
            except KeyboardInterrupt:
                raise
            except Exception:
                log.exception("web accept 循环异常退出，1s 后自愈重启监听循环")
                time.sleep(1.0)

    def server_close(self) -> None:
        try:
            super().server_close()
        finally:
            self.close_active_connections()


def make_server(state: AppState, host: str, port: int) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (WebHandler,), {"state": state})
    server = OrcsyHTTPServer((host, port), handler)
    # 绑定成功写回实际监听地址：连接向导按它（而非可能已被看板保存热更的
    # config.web.host）报告可达性
    state.bound_host = host
    return server




# 看板单页：无外部依赖，5 秒自动刷新 + 手动操作

__all__ = [
    "OrcsyHTTPServer",
    "WebHandler",
    "_APP_ICON_B64",
    "_OFFLINE_HTML",
    "_PAGE_CACHE",
    "_SW_JS",
    "_load_page",
    "make_server",
]
