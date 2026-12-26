"""开机自启动平台守卫自检（非 Windows 禁用 + 明确拒绝）。"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import orcsy.app.autostart as autostart
from orcsy.web import AppState


def check_linux_unsupported() -> None:
    with mock.patch.object(autostart.sys, "platform", "linux"):
        assert autostart.is_supported() is False
        assert autostart.is_enabled() is False
        assert autostart.enable() is False
        assert autostart.disable() is False
        st = AppState.__new__(AppState)
        assert st.app_autostart_status() == {
            "ok": True, "enabled": False, "supported": False,
        }
        try:
            st.set_app_autostart({"enabled": True})
            raise AssertionError("Linux 开启自启应明确报错")
        except ValueError as exc:
            assert "仅 Windows" in str(exc), exc
        try:
            st.set_app_autostart({"enabled": False})
            raise AssertionError("Linux 关闭自启也应明确报错（无状态可改）")
        except ValueError as exc:
            assert "仅 Windows" in str(exc), exc
    print("ok: Linux/Docker 非 Windows：supported=false，开关无副作用且 API 明确 ValueError")


def check_windows_contract() -> None:
    st = AppState.__new__(AppState)
    with mock.patch.object(autostart, "is_supported", return_value=True), \
            mock.patch.object(autostart, "enable", return_value=True), \
            mock.patch.object(autostart, "is_enabled", return_value=True):
        res = st.set_app_autostart({"enabled": True})
        assert res["ok"] is True and res["enabled"] is True and res["supported"] is True
        assert res["message"] == "开机自启动已开启", res
    with mock.patch.object(autostart, "is_supported", return_value=True), \
            mock.patch.object(autostart, "disable", return_value=False), \
            mock.patch.object(autostart, "is_enabled", return_value=False):
        res = st.set_app_autostart({"enabled": False})
        assert res["enabled"] is False and res["message"] == "设置未变化", res
    print("ok: Windows 路径仍按实际状态返回 enabled/supported/message")


def main() -> int:
    check_linux_unsupported()
    check_windows_contract()
    print("\n开机自启动平台守卫测试全部通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
