"""任务源 M1 Web API：Markdown 文档导入（预览/落盘/去重/审计）。

运行：uv run python tests/test_task_import_web.py
"""

from __future__ import annotations

import http.client
import json
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.config import load_config
from orcsy.runtime.audit import get_audit_log
from orcsy.runtime.scheduler import Scheduler
from orcsy.tasks.model import parse_task_file
from orcsy.web import AppState, make_server


def _env() -> tuple[Path, AppState]:
    tmp = Path(tempfile.mkdtemp(prefix="task-import-web-"))
    proj = tmp / "proj"
    (proj / "tasks").mkdir(parents=True)
    (proj / "AGENT.md").write_text("# Guide\n", encoding="utf-8")
    cfg_file = tmp / "config.yaml"
    cfg_file.write_text(
        "llm:\n  provider: openai\n  api_key: sk-test\n  model: test\n"
        f"projects:\n  - name: proj\n    path: {proj.as_posix()}\n",
        encoding="utf-8")
    cfg = load_config(cfg_file, require_api_key=False)
    return tmp, AppState(cfg, Scheduler(cfg))


def _post(port: int, path: str, body: dict) -> dict:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("POST", path, body=json.dumps(body),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        return json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


def main() -> int:
    _tmp, state = _env()
    tasks = state.agents["proj"].tasks_dir
    server = make_server(state, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        files = [
            {"name": "login.md", "content": "# 文档任务 A\n\n正文 A\n\n## 验收\n- 可用"},
            {"name": "export.md", "content": "---\ntitle: 文档任务 B\npriority: P1\n---\n\n正文 B"},
        ]
        preview = _post(port, "/api/task/import-markdown", {
            "project": "proj", "files": files, "dry_run": True,
        })
        assert preview["ok"] and preview["dry_run"] is True, preview
        assert preview["created_count"] == 0 and preview["total"] == 2
        assert preview["items"][0]["description"].startswith("正文 A")
        assert preview["items"][1]["source"] == "export.md"
        assert list(tasks.glob("*.md")) == [], "dry_run 不得写盘"

        created = _post(port, "/api/task/import-markdown", {
            "project": "proj", "files": files,
        })
        assert created["created_count"] == 2, created
        bodies = [parse_task_file(p) for p in tasks.glob("*.md")]
        by_title = {t.title: t for t in bodies}
        assert by_title["文档任务 A"].description.startswith("正文 A")
        assert "## 验收" in by_title["文档任务 A"].description
        assert by_title["文档任务 B"].priority == "P1"
        assert by_title["文档任务 B"].description == "正文 B"

        again = _post(port, "/api/task/import-markdown", {
            "project": "proj", "files": [{"name": "again.md",
                                          "content": "# 文档任务 A\n\n重复"}],
        })
        assert again["created_count"] == 0 and again["skipped_count"] == 1, again

        partial = _post(port, "/api/task/import-markdown", {
            "project": "proj",
            "files": [
                {"name": "ok.md", "content": "# 部分成功\n\n正文"},
                {"name": "bad.txt", "content": "# 不支持"},
            ],
        })
        assert partial["created_count"] == 1 and partial["error_count"] == 1, partial

        audit = get_audit_log().tail(action="task.markdown_import", limit=10)
        assert audit, "Markdown 导入应写审计"
        all_details = " ".join(str(e.get("detail") or "") for e in audit)
        assert "文档任务" not in all_details and "正文" not in all_details, all_details
        assert "login.md" not in all_details, "审计不得记录文件名"
        detail_objs = [json.loads(e["detail"]) for e in audit]
        assert any(d.get("files") == 2 and d.get("dry_run") is False
                   for d in detail_objs), detail_objs
        print("Markdown 导入 Web API：预览 / 落盘正文 / 去重 / 部分失败 / 审计 ✅")
        return 0
    finally:
        server.shutdown()


if __name__ == "__main__":
    sys.exit(main())
