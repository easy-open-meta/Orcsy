"""看板设置保存服务包（兼容门面）。

实现拆入 service / runtime_sections / review_section / misc_sections / profile_sections。
"""

from __future__ import annotations

from orcsy.web.settings_service.service import save_settings as save_settings

__all__ = [
    "save_settings",
]
