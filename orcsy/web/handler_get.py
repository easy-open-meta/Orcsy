"""Web GET 路由与静态/附件响应 mixin（从 handler 拆出）。"""

from __future__ import annotations

import base64
from http.server import (
    BaseHTTPRequestHandler,
)
from pathlib import Path
from urllib.parse import urlparse

from orcsy.web.common import (
    log,
    qr_svg,
    read_log_tail,
)
from orcsy.web.handler_assets import _APP_ICON_B64, _OFFLINE_HTML, _SW_JS


class WebGetMixin(BaseHTTPRequestHandler):
    """拆分出的 WebHandler 方法集。"""

    def do_GET(self) -> None:  # noqa: N802
        self._timed_dispatch(self._do_get)

    def _do_get(self) -> None:
        path = urlparse(self.path).path
        # 鉴权守卫：SPA 壳（/、/index.html）、PWA 资源、连接向导与 /api/auth 放行，
        # 登录界面由页内接管
        if path not in ("/", "/index.html", "/api/auth", "/api/system/endpoints",
                        "/manifest.webmanifest", "/appicon.png", "/sw.js",
                        "/offline.html") and not self._authorized():
            return self._deny()
        if path == "/" or path == "/index.html":
            self._html()
        elif path == "/api/auth":
            auth_token = self._bearer_token() or self._cookie_token()
            self._json(self.state.auth_status(auth_token, api_key=self._api_key()))
        elif path == "/api/system/endpoints":
            # 免登录连接向导：只回可达地址与鉴权开关，无任何凭据
            self._json(self.state.system_endpoints())
        elif path == "/api/system/qr":
            # 连接二维码（需登录）：把 URL 编成 SVG，前端 <img> 直嵌
            url = self._query_params().get("url", "").strip()
            svg = qr_svg(url)
            if not svg:
                return self._json({"ok": False, "message": "二维码生成失败"}, 500)
            body = svg.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for name, value in self._cors_headers():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)
        elif path == "/manifest.webmanifest":
            self._serve_manifest()
        elif path == "/sw.js":
            body = _SW_JS.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Service-Worker-Allowed", "/")
            self.end_headers()
            self.wfile.write(body)
        elif path == "/offline.html":
            body = _OFFLINE_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)
        elif path == "/appicon.png":
            self._serve_app_icon()
        elif path == "/api/state":
            self._json(self.state.full_state(
                summary=self._query_params().get("summary") in ("1", "true")))
        elif path == "/api/activity":
            # 实时 Agent 行动轨迹（OBS-04）：纯内存快照，无磁盘 I/O
            try:
                q = self._query_params()
                include_recent = str(q.get("include_recent") or "").lower() in (
                    "1", "true", "yes", "on")
                raw_steps = q.get("max_steps")
                if raw_steps in (None, ""):
                    max_steps = 20
                else:
                    try:
                        max_steps = int(raw_steps)
                    except (TypeError, ValueError) as exc:
                        raise ValueError("max_steps 必须是整数") from exc
                from orcsy.activity import get_activity_registry
                self._json(get_activity_registry().snapshot(
                    project=str(q.get("project") or "").strip(),
                    include_recent=include_recent,
                    max_steps=max_steps))
            except ValueError as e:
                self._json({"ok": False, "message": str(e)}, 400)
            except Exception as e:  # noqa: BLE001 — 新端点异常转 JSON 不崩连接
                log.exception("读取 Agent 活动轨迹失败")
                self._json({"ok": False, "message": f"读取活动轨迹失败：{e}"}, 500)
        elif path == "/api/settings/profiles":
            from orcsy.web.settings_service.service import list_settings_profiles
            self._json(list_settings_profiles())
        elif path == "/api/harness/presets":
            self._json(self.state.harness_presets())
        elif path == "/api/lsp/matrix":
            self._json(self.state.lsp_matrix())
        elif path == "/api/logs":
            # 轻量日志尾部：移动端摘要轮询省略 log_tail（省流量），日志区展开期间
            # 用本端点单独拉取（只回 60KB 日志，不带全量 state），实时性不打折
            self._json({"ok": True, "log_tail": read_log_tail(
                self.state.log_path or self.state.config.logging.file)})
        elif path == "/api/metrics":
            try:
                self._json(self.state.metrics(self._query_params()))
            except ValueError as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/replan":
            try:
                self._json(self.state.replan_history(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/eval/template":
            try:
                from orcsy.runtime.templates import load_text
                self._json({"ok": True, "template": load_text("eval.yaml")})
            except (ValueError, OSError, RuntimeError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/eval/preview":
            try:
                self._json(self.state.eval_preview(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/eval/job":
            try:
                self._json(self.state.eval_job(self._query_params()))
            except ValueError as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/eval/export":
            try:
                self._serve_eval_export(self._query_params())
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/guide":
            try:
                self._json(self.state.get_guide(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/task":
            try:
                self._json(self.state.get_task(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/task/transaction":
            try:
                self._json(self.state.task_transaction(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/task/comments":
            try:
                self._json(self.state.task_comments(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/project/chat":
            try:
                self._json(self.state.project_chat(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/skill":
            try:
                self._json(self.state.get_skill(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/skill/scan":
            try:
                self._json(self.state.scan_skill_sources())
            except Exception as e:  # noqa: BLE001 — 探针失败也要回 JSON，不能掐断连接
                log.exception("扫描 AI 工具技能目录失败")
                self._json({"ok": False, "message": f"扫描失败：{e}"}, 500)
        elif path == "/api/app-autostart":
            self._json(self.state.app_autostart_status())
        elif path == "/api/artifact":
            try:
                self._serve_artifact(self._query_params())
            except Exception as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/runs":
            try:
                self._json(self.state.list_runs(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/usage/role":
            try:
                self._json(self.state.usage_role_entries(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/runs/detail":
            try:
                self._json(self.state.get_run(self._query_params()))
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/runs/artifact":
            try:
                self._serve_run_artifact(self._query_params())
            except (ValueError, OSError) as e:
                self._json({"ok": False, "message": str(e)}, 400)
        elif path == "/api/runlog/migration":
            self._json(self.state.runlog_migration_status())
        elif path == "/api/egress":
            self._json(self.state.egress_status())
        elif path == "/api/audit":
            self._json(self.state.audit_list(self._query_params()))
        else:
            self._json({"error": "not found"}, 404)

    def _serve_artifact(self, query: dict) -> None:
        p_raw = str(query.get("path") or "").strip()
        if not p_raw:
            return self._json({"error": "缺少 path 参数"}, 400)
        p = Path(p_raw).resolve()
        if not p.is_file():
            return self._json({"error": "工件文件不存在"}, 404)
        if p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
            return self._json({"error": "仅支持预览图片工件"}, 400)
        data = p.read_bytes()
        mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        for name, value in self._cors_headers():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _serve_eval_export(self, query: dict) -> None:
        """评测工件包下载：zip，附件名由 job id 生成。"""
        data, mime, filename = self.state.eval_export(query)
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Cache-Control", "no-store")
        for name, value in self._cors_headers():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _serve_run_artifact(self, query: dict) -> None:
        """运行台账工件（V1-R1）：名字走白名单，只读，不落缓存。"""
        data, mime = self.state.run_artifact(query)
        self.send_response(200)
        self.send_header("Content-Type", f"{mime}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        for name, value in self._cors_headers():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _query_params(self) -> dict:
        from urllib.parse import parse_qs
        qs = parse_qs(urlparse(self.path).query)
        return {k: v[0] for k, v in qs.items()}

    # ---- PWA 支持（移动端「添加到主屏幕」）----

    def _serve_manifest(self) -> None:
        """PWA manifest：手机浏览器据它提供「添加到主屏幕」与独立窗口体验。"""
        manifest = {
            "name": "Orcsy 任务编排中心",
            "short_name": "Orcsy",
            "description": "Agent 任务编排系统：远程查看、编辑与新建任意项目的任务",
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "orientation": "portrait-primary",
            "background_color": "#0b0f17",
            "theme_color": "#0b0f17",
            "icons": [
                {"src": "/appicon.png?size=192", "sizes": "192x192", "type": "image/png"},
                {"src": "/appicon.png?size=512", "sizes": "512x512", "type": "image/png"},
                {"src": "/appicon.png", "sizes": "1024x1024", "type": "image/png",
                 "purpose": "any maskable"},
            ],
        }
        self._json(manifest)

    def _serve_app_icon(self) -> None:
        """应用图标（PWA manifest 引用）：内置 base64 解码，size 查询参数可缩放。"""
        try:
            data = base64.b64decode(_APP_ICON_B64)
        except Exception:  # noqa: BLE001 — 图标损坏按 404 处理，不影响主流程
            return self._json({"error": "icon unavailable"}, 404)
        size = self._query_params().get("size", "").strip()
        if size.isdigit() and int(size) in (192, 512) and int(size) != 1024:
            try:
                from io import BytesIO

                from PIL import Image

                im = Image.open(BytesIO(data)).convert("RGBA")
                im = im.resize((int(size), int(size)), Image.LANCZOS)
                buf = BytesIO()
                im.save(buf, format="PNG")
                data = buf.getvalue()
            except Exception:  # noqa: BLE001 — 缩放失败回退原图
                pass
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=86400")
        for name, value in self._cors_headers():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)
