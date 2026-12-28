"""web accept 循环存活自检：单条连接的资源性异常不能杀死整个监听循环。

背景（用户实测）：长任务跑几十上百轮命令后线程/句柄资源紧张，偶发
ERR_CONNECTION_TIMED_OUT——浏览器 TCP 握手能完成但永远没有响应，进程与
托盘看着都"活着"。根因链：

  ThreadingHTTPServer.process_request 里 Thread.start() 失败（或 accept/
  selector 瞬时异常）→ 异常沿 serve_forever 上抛 → accept 循环整体退出
  → 监听 socket 仍在（内核继续完成握手）但永远没人取连接处理。

修复两层：
  1. process_request 捕获线程创建失败：丢弃该连接、留证据、继续监听；
  2. serve_forever 包一层自愈循环：任何 Exception 短歇后重启监听循环。

本自检用 monkeypatch 模拟两类异常，先制造失败再恢复正常请求：
  - 线程创建失败 ×3 → 客户端重试期内恢复 → 后续请求全部成功；
  - get_request 抛 RuntimeError → 自愈后后续请求全部成功。
旧实现（异常上抛杀死循环）在本自检下必挂：后续请求全部超时。

运行：uv run python tests/test_web_accept_survival.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _net_helpers import server_port  # noqa: E402

from orcsy.config import AppConfig, LLMConfig, WebConfig
from orcsy.runtime.scheduler import Scheduler
from orcsy.web import AppState, make_server


def req(port: int, path: str) -> tuple[int, dict]:
    """GET 并返回 (状态码, JSON 体)；回环抖动/服务端关连接重试兜底。

    服务端线程创建失败时会直接关闭连接：客户端读到空响应抛
    RemoteDisconnected（ConnectionResetError 子类）→ 一并重试。
    """
    last_err: Exception | None = None
    for _attempt in range(10):
        r = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                   headers={"Connection": "close"})
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())
        except OSError as e:  # 含 RemoteDisconnected/连接拒绝/超时
            last_err = e
            time.sleep(0.3)
    raise last_err  # type: ignore[misc]


def make_state(tmp: Path) -> AppState:
    cfg_file = tmp / "config.yaml"
    cfg_file.write_text("llm: {}\n", encoding="utf-8")
    cfg = AppConfig(
        llm=LLMConfig(api_key="k", base_url="http://localhost:9", model="fake"),
        web=WebConfig(host="127.0.0.1", port=0, open_browser=False),
        source_path=cfg_file,
    )
    return AppState(cfg, Scheduler(cfg))


def start(state: AppState):
    server = make_server(state, "127.0.0.1", 0)
    state.config.web.port = server_port(server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def check_thread_start_failure(tmp: Path) -> None:
    server = start(make_state(tmp))
    port = server_port(server)
    # 模拟资源紧张：前 3 条连接的处理线程创建失败
    real_start = threading.Thread.start
    counter = {"n": 0}

    def flaky_start(self):  # noqa: ANN001
        counter["n"] += 1
        if counter["n"] <= 3:
            raise RuntimeError("模拟线程创建失败（资源紧张）")
        return real_start(self)

    threading.Thread.start = flaky_start  # type: ignore[method-assign]
    try:
        # 客户端重试期内应撑过失败窗口拿到响应（服务端不再死亡）
        code, body = req(port, "/api/logs")
        assert code == 200 and body.get("ok") is True, (code, body)
    finally:
        threading.Thread.start = real_start  # type: ignore[method-assign]
    assert counter["n"] >= 3, counter
    # 失败窗口过后连续请求全部成功：accept 循环没有死
    for _ in range(5):
        code, body = req(port, "/api/logs")
        assert code == 200 and body.get("ok") is True, (code, body)
    print(f"ok: 线程创建失败 ×{counter['n']} 后服务存活，后续请求全部 200")


def check_get_request_failure(tmp: Path) -> None:
    server = start(make_state(tmp))
    port = server_port(server)
    orig_get = server.get_request
    counter = {"n": 0}

    def flaky_get():  # noqa: ANN202
        counter["n"] += 1
        if counter["n"] == 1:
            raise RuntimeError("模拟 accept/selector 瞬时异常")
        return orig_get()

    server.get_request = flaky_get  # type: ignore[method-assign]
    try:
        code, body = req(port, "/api/logs")
        assert code == 200 and body.get("ok") is True, (code, body)
    finally:
        server.get_request = orig_get  # type: ignore[method-assign]
    assert counter["n"] >= 1, counter
    for _ in range(5):
        code, body = req(port, "/api/logs")
        assert code == 200 and body.get("ok") is True, (code, body)
    print("ok: accept 瞬时异常后监听循环自愈，后续请求全部 200")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="accept-survival-"))
    try:
        check_thread_start_failure(tmp)
        check_get_request_failure(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\naccept 循环存活自检全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
