"""Web POST 路由与 JSON/HTML 响应 mixin（从 handler 拆出）。"""

from __future__ import annotations

from http.server import (
    BaseHTTPRequestHandler,
)
from urllib.parse import urlparse

import orcsy.alerts as alerts
from orcsy.git.ops import GitError
from orcsy.tasks.service import TaskConflictError
from orcsy.web.common import (
    AUTH_COOKIE,
)
from orcsy.web.handler_assets import _load_page


class WebPostMixin(BaseHTTPRequestHandler):
    """拆分出的 WebHandler 方法集。"""

    def do_POST(self) -> None:  # noqa: N802
        self._timed_dispatch(self._do_post)

    def _do_post(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        body: dict = {}
        self._last_json_status = 200
        # BaseHTTPRequestHandler 会在同一 keep-alive 连接上复用实例；raw body
        # 缓存必须按请求重置，否则第二个 POST 会读到上一个请求的 body，
        # 剩余字节被当成下一请求行（501 Unsupported method）。
        self._raw_body_bytes = None
        try:
            # 先读净请求体再鉴权：401 拒掉时若留下未读的 body，keep-alive
            # 连接上的下一个请求会把残留字节当请求行解析（协议失步 → 连接重置）
            body = self._read_body()
            self._audit_actor = self._actor_identity()
            # 风险审批回调：免看板登录，但 handler 必须按 Provider 的 HMAC 验签
            risk_callback = path.startswith("/api/risk-approval/callback/")
            # 鉴权守卫：仅登录接口与风险回调放行（401 走 _json，keep-alive 的
            # Content-Length 不缺）
            if path != "/api/login" and not risk_callback and not self._authorized():
                return self._deny()
            if risk_callback:
                self._handle_risk_callback(path.rsplit("/", 1)[-1])
            elif path == "/api/login":
                self._handle_login(body)
            elif path == "/api/logout":
                clear = f"{AUTH_COOKIE}=; HttpOnly; Path=/; Max-Age=0; SameSite=Lax"
                self._json(self.state.logout(self._cookie_token()),
                           extra_headers=[("Set-Cookie", clear)])
            elif path == "/api/scan":
                self._json(self.state.trigger_scan())
            elif path == "/api/eval/run":
                self._json(self.state.eval_run(body))
            elif path == "/api/task":
                self._json(self.state.create_or_update_task(body))
            elif path == "/api/task/batch-create":
                self._json(self.state.batch_create_tasks(body))
            elif path == "/api/task/import-markdown":
                self._json(self.state.import_markdown_tasks(body))
            elif path == "/api/task/status":
                self._json(self.state.set_task_status(body))
            elif path == "/api/task/reorder":
                self._json(self.state.reorder_tasks(body))
            elif path == "/api/task/stop":
                self._json(self.state.stop_task(body))
            elif path == "/api/task/rollback":
                self._json(self.state.rollback_task_transaction(
                    body, actor=getattr(self, "_audit_actor", "")))
            elif path == "/api/exec-sandbox/cleanup":
                self._json(self.state.cleanup_windows_sandbox(
                    body, actor=getattr(self, "_audit_actor", "")))
            elif path == "/api/task/review/disposition":
                self._json(self.state.review_issue_disposition(
                    body, actor=getattr(self, "_audit_actor", "")))
            elif path == "/api/task/delete-batch":
                self._json(self.state.delete_tasks_batch(body))
            elif path == "/api/task/clear":
                self._json(self.state.clear_tasks(body))
            elif path == "/api/task/delete":
                self._json(self.state.delete_task(body))
            elif path == "/api/task/comments":
                self._json(self.state.add_task_comment(
                    body, actor=getattr(self, "_audit_actor", "")))
            elif path == "/api/task/approval/request":
                self._json(self.state.task_approval_request(
                    body, actor=getattr(self, "_audit_actor", "")))
            elif path == "/api/task/approval":
                self._json(self.state.task_approval_respond(
                    body, actor=getattr(self, "_audit_actor", "")))
            elif path == "/api/task/adopt-comments":
                self._json(self.state.adopt_comments(body))
            elif path == "/api/project/chat":
                self._json(self.state.project_chat_send(
                    body, actor=getattr(self, "_audit_actor", "")))
            elif path == "/api/models":
                try:
                    self._json(self.state.fetch_models(body))
                except (ValueError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/llm/test":
                try:
                    self._json(self.state.test_model(body))
                except (ValueError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/commit-message":
                try:
                    self._json(self.state.generate_commit_message(body))
                except (ValueError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/debug/browser-test":
                try:
                    self._json(self.state.test_browser_api(body))
                except (ValueError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/browse":
                self._json(self.state.browse_dir(body))
            elif path == "/api/probe":
                self._json(self.state.probe_project_api(body))
            elif path == "/api/mkdir":
                try:
                    self._json(self.state.make_dir(body))
                except (ValueError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/project":
                self._json(self.state.save_project(body))
            elif path == "/api/project/delete":
                self._json(self.state.delete_project(body))
            elif path == "/api/project/open-folder":
                self._json(self.state.open_project_folder(body))
            elif path == "/api/project/commit":
                try:
                    self._json(self.state.manual_commit_project(body))
                except (ValueError, GitError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/project/resume":
                try:
                    self._json(self.state.resume_project(body))
                except (ValueError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/project/diff":
                try:
                    self._json(self.state.project_file_diff(body))
                except (ValueError, GitError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/project/discard":
                try:
                    self._json(self.state.discard_project_files(body))
                except (ValueError, GitError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/project/git-init":
                try:
                    self._json(self.state.git_init_project(body))
                except (ValueError, GitError, OSError) as e:
                    self._json({"ok": False, "message": str(e)}, 400)
            elif path == "/api/project/issues-sync":
                self._json(self.state.sync_project_issues(body))
            elif path == "/api/project/task-sources/test":
                self._json(self.state.task_sources_test(body))
            elif path == "/api/project/task-sources/scopes":
                self._json(self.state.task_sources_scopes(body))
            elif path == "/api/project/task-sources/sync":
                self._json(self.state.task_sources_sync(body))
            elif path == "/api/budget/exchange-rate/refresh":
                self._json(self.state.refresh_exchange_rate())
            elif path == "/api/guide":
                self._json(self.state.save_guide(body))
            elif path == "/api/skill":
                self._json(self.state.save_skill(body))
            elif path == "/api/skill/remove":
                self._json(self.state.remove_skills_api(body))
            elif path == "/api/skill/enabled":
                self._json(self.state.set_skill_enabled(body))
            elif path == "/api/skill/import":
                self._json(self.state.import_skill_api(body))
            elif path == "/api/skill/import-batch":
                self._json(self.state.import_skills_batch(body))
            elif path == "/api/skill/open-folder":
                self._json(self.state.open_skill_folder(body))
            elif path == "/api/app-autostart":
                self._json(self.state.set_app_autostart(body))
            elif path == "/api/app-restart":
                self._json(self.state.restart_app())
            elif path == "/api/approval":
                self._json(self.state.approval_respond(body))
            elif path == "/api/risk-approval":
                self._json(self.state.risk_approval_respond(
                    body, actor=getattr(self, "_audit_actor", ""),
                    ip=self._client_ip()))
            elif path == "/api/mirror/test":
                self._json(self.state.mirror_test(body))
            elif path == "/api/mirror/apply":
                self._json(self.state.mirror_apply(body))
            elif path == "/api/update/check":
                self._json(self.state.update_check(body))
            elif path == "/api/update/apply":
                self._json(self.state.update_apply(body))
            elif path == "/api/update/install":
                self._json(self.state.update_install(body))
            elif path == "/api/backup":
                self._json(self.state.backup_config_now(body))
            elif path == "/api/archive":
                self._json(self.state.archive_project_now(body))
            elif path == "/api/storage/probe":
                self._json(self.state.storage_probe(body))
            elif path in ("/api/config", "/api/settings"):
                self._json(self.state.save_settings(body))
            elif path == "/api/settings/apply-profile":
                from orcsy.web.settings_service.service import apply_settings_profile
                self._json(apply_settings_profile(
                    self.state, str(body.get("profile") or ""),
                    actor=getattr(self, "_audit_actor", ""), ip=self._client_ip()))
            elif path == "/api/alerts/test":
                self._json(alerts.test_channel(
                    self.state.config, str(body.get("channel") or "")))
            elif path == "/api/runlog/migration/retry":
                self._json(self.state.retry_runlog_migration())
            else:
                self._json({"error": "not found"}, 404)
        except TaskConflictError as e:
            # 乐观锁命中（移动端远程编辑防脏写）：409 Conflict + 最新任务内容，
            # 前端弹「保留我的修改 / 采用最新状态」冲突解决交互
            self._json({"ok": False, "conflict": True, "message": str(e),
                        "latest_task": e.latest_task}, 409)
        except (ValueError, OSError) as e:
            self._json({"ok": False, "message": str(e)}, 400)
        finally:
            self._audit_post(path, body)

    def _html(self) -> None:
        body = _load_page().encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
