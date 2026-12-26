"""Web 层共享应用状态 AppState：按领域拆分的 mixin 组合（P1 巨石文件拆分）。

对外仍经 `orcsy.web` 导入（`AppState` 名字不变）。"""

from __future__ import annotations

from orcsy.web.state_app import WebStateAppMixin
from orcsy.web.state_auth import WebStateAuthMixin
from orcsy.web.state_core import WebStateCoreMixin
from orcsy.web.state_models import WebStateModelsMixin
from orcsy.web.state_ops import WebStateOpsMixin
from orcsy.web.state_projects import WebStateProjectsMixin
from orcsy.web.state_serializers import WebStateSerializersMixin
from orcsy.web.state_tasks import WebStateTasksMixin


class AppState(WebStateAuthMixin, WebStateCoreMixin, WebStateSerializersMixin, WebStateOpsMixin, WebStateTasksMixin, WebStateModelsMixin, WebStateProjectsMixin, WebStateAppMixin):
    """Web 层共享的应用状态与操作；方法按领域拆在 web/state_*.py。"""


__all__ = ["AppState"]
