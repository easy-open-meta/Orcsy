"""任务源 M1 Web API 自检：dry_run、批量创建、去重与审计只记计数。

运行：uv run python tests/test_task_batch_web.py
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
from orcsy.web import AppState, make_server

TEXT = "- [P1] 批量登录修复\n- 批量导出说明\n- 批量登录修复\n"


def _env() -> tuple[Path, AppState]:
    tmp = Path(tempfile.mkdtemp(prefix="task-batch-web-"))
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
    tmp, state = _env()
    tasks = state.agents["proj"].tasks_dir
    server = make_server(state, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        preview = _post(port, "/api/task/batch-create", {
            "project": "proj", "text": TEXT, "dry_run": True,
            "defaults": {"priority": "P2", "labels": ["batch"]},
        })
        assert preview["ok"] and preview["dry_run"] is True, preview
        assert preview["created_count"] == 0 and preview["skipped_count"] == 1
        assert list(tasks.glob("*.md")) == [], "dry_run 不得写盘"

        created = _post(port, "/api/task/batch-create", {
            "project": "proj", "text": TEXT,
            "defaults": {"priority": "P2", "labels": ["batch"]},
        })
        assert created["ok"] and created["created_count"] == 2, created
        assert created["skipped_count"] == 1, created
        bodies = [p.read_text(encoding="utf-8") for p in tasks.glob("*.md")]
        assert any("批量登录修复" in b for b in bodies)
        assert any("labels: [batch]" in b for b in bodies)

        again = _post(port, "/api/task/batch-create", {
            "project": "proj", "text": "批量登录修复", "dry_run": False})
        assert again["created_count"] == 0 and again["skipped_count"] == 1, again

        rows = [
            {"title": "逐行任务 A", "priority": "P1"},
            {"title": "", "priority": "P4"},
            {"title": "逐行任务 B", "priority": "P3"},
        ]
        row_preview = _post(port, "/api/task/batch-create", {
            "project": "proj", "items": rows, "dry_run": True})
        assert row_preview["created_count"] == 0, row_preview
        assert [i["line"] for i in row_preview["items"]] == [1, 3], row_preview
        assert [i["priority"] for i in row_preview["items"]] == ["P1", "P3"]
        row_created = _post(port, "/api/task/batch-create", {
            "project": "proj", "items": rows})
        assert row_created["created_count"] == 2, row_created
        assert any("逐行任务 B" in p.read_text(encoding="utf-8")
                   for p in tasks.glob("*.md"))

        audit = get_audit_log().tail(action="task.batch_create", limit=10)
        assert audit, "批量创建应写审计"
        detail = audit[-1]["detail"]
        assert "批量登录修复" not in detail, "审计不得记录任务标题"
        assert "逐行任务" not in detail, "审计不得记录逐行标题"
        detail_obj = json.loads(detail)
        assert detail_obj.get("lines") == 3, detail_obj
        assert "lines" in detail and "skip_duplicates" in detail, detail
        print("批量添加 Web API：text/items、dry_run、去重、创建、审计只记计数 ✅")
        return 0
    finally:
        server.shutdown()


if __name__ == "__main__":
    sys.exit(main())
