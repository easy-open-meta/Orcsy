"""tasks 领域 AppState mixin（从 web_state.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

import re
import threading
from pathlib import Path

from orcsy.runlog import get_run_store
from orcsy.runtime.audit import get_audit_log
from orcsy.runtime.resilience import get_resilience_store
from orcsy.runtime.usage import get_usage_store
from orcsy.security.egress import snapshot as egress_snapshot
from orcsy.tasks.service import auto_task_id as _svc_auto_task_id
from orcsy.tasks.service import clear_tasks as _svc_clear_tasks
from orcsy.tasks.service import create_or_update_task as _svc_create_or_update_task
from orcsy.tasks.service import delete_task as _svc_delete_task
from orcsy.tasks.service import delete_tasks_batch as _svc_delete_tasks_batch
from orcsy.tasks.service import get_task as _svc_get_task
from orcsy.tasks.service import next_task_order as _svc_next_task_order
from orcsy.tasks.service import reorder_tasks as _svc_reorder_tasks
from orcsy.tasks.service import set_task_status as _svc_set_task_status
from orcsy.tasks.service import task_path as _svc_task_path
from orcsy.web.common import log


class WebStateTasksMixin:
    """AppState 的 tasks 领域方法集；由 web_state.AppState 继承组合。"""

    def trigger_scan(self) -> dict:
        """后台线程触发一轮扫描，立即返回。"""
        if self.scheduler.is_running:
            return {"ok": False, "message": "上一轮扫描尚未结束"}
        threading.Thread(target=self.scheduler.run_cycle,
                         name="manual-scan", daemon=True).start()
        return {"ok": True, "message": "已触发一轮扫描"}

    def _task_path(self, project: str, task_id: str) -> Path:
        return _svc_task_path(self.agents, project, task_id)

    def create_or_update_task(self, data: dict) -> dict:
        """创建/更新任务文件（业务实现在 task_service，校验优先级与消息逐字不变）。"""
        return _svc_create_or_update_task(self.agents, data)

    def batch_create_tasks(self, data: dict) -> dict:
        """批量添加任务（任务源 M1）：逐行解析、去重、可选 dry_run。"""
        from orcsy.tasks.batch import batch_create
        return batch_create(self.agents, data)

    def import_markdown_tasks(self, data: dict) -> dict:
        """导入一个或多个 Markdown 文档为任务（标题/正文自动识别）。"""
        from orcsy.tasks.batch import import_markdown
        return import_markdown(self.agents, data)

    def _next_task_order(self, project: str) -> int:
        """新建任务的手动序号：项目内已有 order 的最大值 +1（无则 1）。"""
        return _svc_next_task_order(self.agents, project)

    def reorder_tasks(self, data: dict) -> dict:
        """看板拖拽排序落盘（业务实现在 task_service）。"""
        return _svc_reorder_tasks(self.agents, data)

    def _auto_task_id(self, project: str, priority: str, title: str) -> str:
        """从优先级 + 标题生成唯一任务 ID：P2-修复登录超时 / P1-fix-login。"""
        return _svc_auto_task_id(self.agents, project, priority, title)

    def set_task_status(self, data: dict) -> dict:
        return _svc_set_task_status(self.agents, data)

    def delete_task(self, data: dict) -> dict:
        return _svc_delete_task(self.agents, data)

    def delete_tasks_batch(self, data: dict) -> dict:
        """批量删除任务（业务实现在 task_service）。"""
        return _svc_delete_tasks_batch(self.agents, data)

    def clear_tasks(self, data: dict) -> dict:
        """一键清空项目任务（业务实现在 task_service）。"""
        return _svc_clear_tasks(self.agents, data)

    def get_task(self, params: dict) -> dict:
        """读取单个任务的完整内容（业务实现在 task_service）。"""
        return _svc_get_task(self.agents, params)

    def list_runs(self, params: dict) -> dict:
        """run 列表（摘要）。project 缺省 = 全部项目；agent 为名称子串过滤。"""
        project = str(params.get("project") or "").strip()
        task_id = str(params.get("task_id") or "").strip()
        agent = str(params.get("agent") or "").strip()
        try:
            limit = int(params.get("limit") or 50)
        except (TypeError, ValueError):
            limit = 50
        runs = get_run_store().list_runs(project or None, task_id, limit, agent)
        return {"ok": True, "runs": runs}

    def usage_role_entries(self, params: dict) -> dict:
        """某角色的用量明细（看板角色行展开用）：与 summary 的角色聚合同源同口径。

        不能复用 /api/runs：runlog 台账的 role 只有 ''/pm/backend/...，没有
        review 这个值，按 review 过滤必然为空（历史 bug）。
        """
        role = str(params.get("role") or "").strip()
        if not role:
            raise ValueError("role 不能为空")
        try:
            limit = int(params.get("limit") or 30)
        except (TypeError, ValueError):
            limit = 30
        return {"ok": True, "role": role,
                "entries": get_usage_store().role_entries(role, limit)}

    def get_run(self, params: dict) -> dict:
        """单个 run 的 meta + 事件分页 + 工件清单。"""
        project = str(params.get("project") or "").strip()
        run_id = str(params.get("run_id") or "").strip()
        if not project or not run_id:
            raise ValueError("project 与 run_id 不能为空")
        try:
            offset = int(params.get("offset") or 0)
            limit = int(params.get("limit") or 2000)
        except (TypeError, ValueError):
            offset, limit = 0, 2000
        out = get_run_store().load_run(
            project, run_id, offset=offset, limit=limit,
            agent=str(params.get("agent") or ""))
        return {"ok": True, **out}

    def run_artifact(self, params: dict) -> tuple[bytes, str]:
        project = str(params.get("project") or "").strip()
        run_id = str(params.get("run_id") or "").strip()
        name = str(params.get("name") or "").strip()
        if not project or not run_id or not name:
            raise ValueError("project / run_id / name 不能为空")
        return get_run_store().read_artifact(project, run_id, name)

    def runlog_migration_status(self) -> dict:
        return {"ok": True, "migration": get_run_store().migration_status()}

    def egress_status(self) -> dict:
        """出网白名单当前策略与运行计数（只读，不含密钥）。"""
        return {"ok": True, "egress": egress_snapshot()}

    def retry_runlog_migration(self) -> dict:
        try:
            state = get_run_store().retry_migration(background=True)
        except (ValueError, RuntimeError, OSError) as e:
            raise ValueError(str(e)) from e
        return {"ok": True, "migration": state}

    def resume_project(self, data: dict) -> dict:
        """人工恢复熔断暂停的项目（V1-R4）。"""
        name = str(data.get("project") or "").strip()
        if not name:
            raise ValueError("project 不能为空")
        if name not in self.agents:
            raise ValueError(f"项目不存在：{name}")
        st = get_resilience_store().resume(name, by="manual")
        log.warning("项目 %s 已由看板人工恢复熔断", name)
        return {"ok": True, "health": st}

    def audit_list(self, params: dict) -> dict:
        """写操作审计（V1-R5）：只读最近记录，支持 action/actor 过滤。"""
        try:
            limit = int(params.get("limit") or 200)
        except (TypeError, ValueError):
            limit = 200
        entries = get_audit_log().tail(
            limit=limit, action=str(params.get("action") or ""),
            actor=str(params.get("actor") or ""))
        return {"ok": True, "entries": entries}

    def make_dir(self, data: dict) -> dict:
        """在指定位置创建新文件夹（目录选择器「新建项目」流程用）。"""
        path = str(data.get("path", "")).strip().strip('"')
        if not path:
            raise ValueError("路径不能为空")
        p = Path(path)
        if p.parent == p or not p.parent.is_dir():
            raise ValueError(f"父目录不存在：{p.parent}")
        name = p.name
        if not name or re.search(r'[\\/:*?"<>|]', name):
            raise ValueError(f"文件夹名不合法：{name!r}（不能包含 \\/:*?\"<>|）")
        try:
            p.mkdir(parents=False, exist_ok=False)
        except FileExistsError:
            raise ValueError(f"文件夹已存在：{path}")  # noqa: B904 — 消息直出，链路无需保留
        except OSError as e:
            raise ValueError(f"创建失败：{e}")  # noqa: B904 — 消息直出，链路无需保留
        log.info("Web 创建目录 %s", p)
        return {"ok": True, "path": str(p)}
