"""清除页面密码自动关闭手机远程连接自检。

需求：用户在设置页主动清空看板登录密码（关鉴权）时，若服务仍绑定在非回环
地址（手机远程访问态）且无 api_keys 兜底，自动把 host 收回 127.0.0.1——
无鉴权看板暴露在局域网等于把机器交给同网段任何人。有 api_keys 时远程仍受
API Key 鉴权保护，保留绑定。

运行：uv run python tests/test_remote_autoclose.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.config import AppConfig, LLMConfig, WebConfig
from orcsy.runtime.scheduler import Scheduler
from orcsy.web import AppState
from orcsy.web.settings_service import save_settings


def make_state(tmp: Path, name: str, host: str,
               auth_password: str, api_keys: list[str] | None = None) -> AppState:
    cfg_file = tmp / f"config-{name}.yaml"
    cfg_file.write_text("llm: {}\n", encoding="utf-8")
    cfg = AppConfig(
        llm=LLMConfig(api_key="k", base_url="http://localhost:9", model="fake"),
        web=WebConfig(host=host, port=5231, open_browser=False,
                      auth_password=auth_password, api_keys=api_keys or []),
        source_path=cfg_file,
    )
    return AppState(cfg, Scheduler(cfg))


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="remote-autoclose-"))
    try:
        # 1) 清空密码 + host 0.0.0.0 + 无 api_keys → host 自动收回 127.0.0.1
        st = make_state(tmp, "a", "0.0.0.0", "pw-12345")
        r = save_settings(st, {"web": {"auth_password": ""}})
        assert st.config.web.host == "127.0.0.1", st.config.web.host
        assert st.config.web.auth_password == "", st.config.web.auth_password
        assert "关闭手机远程连接" in r["message"], r["message"]
        print("ok: 清空密码（无 api_keys）→ host 自动收回 127.0.0.1，消息含说明")

        # 2) 清空密码 + 有 api_keys → 远程仍受 API Key 保护，保留绑定
        st = make_state(tmp, "b", "0.0.0.0", "pw-12345", api_keys=["sk-ci-1234567890"])
        r = save_settings(st, {"web": {"auth_password": ""}})
        assert st.config.web.host == "0.0.0.0", st.config.web.host
        assert st.config.web.auth_password == "", st.config.web.auth_password
        assert "关闭手机远程连接" not in r["message"], r["message"]
        print("ok: 清空密码（有 api_keys）→ 远程仍受 API Key 保护，保留绑定")

        # 3) 清空密码 + host 本就是回环 → 无变化、无说明
        st = make_state(tmp, "c", "127.0.0.1", "pw-12345")
        r = save_settings(st, {"web": {"auth_password": ""}})
        assert st.config.web.host == "127.0.0.1", st.config.web.host
        assert "关闭手机远程连接" not in r["message"], r["message"]
        print("ok: 清空密码（本机回环）→ 无需收回，消息不含说明")

        # 4) 设置新密码 + host 0.0.0.0 → 正常保存远程绑定（有鉴权）
        st = make_state(tmp, "d", "0.0.0.0", "")
        r = save_settings(st, {"web": {"auth_password": "new-pw-678"}})
        assert st.config.web.host == "0.0.0.0", st.config.web.host
        assert st.config.web.auth_password, "新密码应落盘"
        assert "关闭手机远程连接" not in r["message"], r["message"]
        print("ok: 设置新密码 + 0.0.0.0 → 远程绑定正常保留")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n清除密码自动关闭远程自检全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
