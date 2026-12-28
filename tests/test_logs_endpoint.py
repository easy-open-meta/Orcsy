"""轻量日志端点自检：GET /api/logs 只回 60KB 日志尾部。

背景：移动端摘要轮询（summary=true）省略 log_tail 省流量，日志区展开期间
改用 /api/logs 单独实时拉取。本自检覆盖：
  1. 未开鉴权：/api/logs 回 ok + log_tail（文件尾部内容）；
  2. 开鉴权：未登录 401，登录后 200；
  3. 日志文件不存在时回空串（不 500）。

运行：uv run python tests/test_logs_endpoint.py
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


def req(port: int, path: str, body: dict | None = None,
        cookie: str | None = None) -> tuple[int, object, dict]:
    """返回 (状态码, 响应头, JSON 体)；HTTPError（401/400）也解析成三元组。

    Windows 本机回环偶发 ConnectionResetError（快速连断竞态，环境抖动），
    与 e2e_auth 同款重试兜底。
    """
    last_err: Exception | None = None
    for _attempt in range(8):
        headers = {"Connection": "close", "Content-Type": "application/json"}
        if cookie:
            headers["Cookie"] = cookie
        r = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                   data=json.dumps(body).encode() if body is not None else None,
                                   headers=headers,
                                   method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(r, timeout=15) as resp:
                return resp.status, resp.headers, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, e.headers, json.loads(e.read().decode())
        except (ConnectionResetError, TimeoutError, OSError) as e:
            last_err = e
            time.sleep(0.4)  # 回环劫持是阵发的：间隔重试等它过去
    raise last_err  # type: ignore[misc]


def make_state(tmp: Path, auth_password: str, log_file: Path | None) -> AppState:
    cfg_file = tmp / "config.yaml"
    cfg_file.write_text("llm: {}\n", encoding="utf-8")
    cfg = AppConfig(
        llm=LLMConfig(api_key="k", base_url="http://localhost:9", model="fake"),
        web=WebConfig(host="127.0.0.1", port=0, open_browser=False,
                      auth_password=auth_password),
        source_path=cfg_file,
    )
    return AppState(cfg, Scheduler(cfg),
                    log_path=str(log_file) if log_file else None)


def start(state: AppState) -> int:
    server = make_server(state, "127.0.0.1", 0)
    port = server_port(server)
    state.config.web.port = port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return port


def check_unauth(tmp: Path, log_file: Path) -> None:
    log_file.write_text("第一行\n第二行 LOG-MARKER-42\n", encoding="utf-8")
    port = start(make_state(tmp, "", log_file))
    code, _, body = req(port, "/api/logs")
    assert code == 200 and body.get("ok") is True, (code, body)
    assert "LOG-MARKER-42" in body.get("log_tail", ""), body.get("log_tail", "")[:120]
    print("ok: /api/logs 回日志尾部（含最新标记）")


def check_auth(tmp: Path) -> None:
    port = start(make_state(tmp, "pw-logs", None))
    code, headers, _ = req(port, "/api/logs")
    assert code == 401, (code, headers)
    code, h, body = req(port, "/api/login", {"password": "pw-logs"})
    assert code == 200 and body.get("ok") is True, (code, body)
    ck = (h.get("Set-Cookie") or "").split(";")[0]
    code, _, body = req(port, "/api/logs", cookie=ck)
    assert code == 200 and body.get("ok") is True, (code, body)
    print("ok: 开鉴权时 /api/logs 未登录 401、登录后 200")


def check_missing_file(tmp: Path) -> None:
    sub = tmp / "noauth2"
    sub.mkdir(parents=True, exist_ok=True)
    # 显式指定一个不存在的日志路径：不能依赖进程级 logger/配置目录里是否恰好
    # 有历史 logs/orcsy.log，否则在开发机上会读到旧日志导致误报。
    port = start(make_state(sub, "", sub / "missing.log"))
    code, _, body = req(port, "/api/logs")
    assert code == 200 and body.get("ok") is True and body.get("log_tail") == "", (code, body)
    print("ok: 日志文件不存在 → 空串不报错")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="logs-ept-"))
    try:
        check_unauth(tmp, tmp / "app.log")
        check_auth(tmp)
        check_missing_file(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n日志端点自检全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
