"""人工逐条接受/驳回审查意见：review.json 回写、事件、审计与守卫。

运行：uv run python tests/test_review_disposition_api.py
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
from orcsy.runlog import get_run_store
from orcsy.runtime.audit import get_audit_log
from orcsy.runtime.scheduler import Scheduler
from orcsy.tasks.control import get_task_controls
from orcsy.tasks.model import parse_task_file
from orcsy.web import AppState, make_server

ISSUE_ID = "aa11bb22"


def _env() -> tuple[Path, AppState]:
    tmp = Path(tempfile.mkdtemp(prefix="review-disposition-"))
    proj = tmp / "proj"
    proj.mkdir(parents=True)
    (proj / "AGENT.md").write_text("# Guide\n", encoding="utf-8")
    (proj / "tasks").mkdir()
    cfg_file = tmp / "config.yaml"
    cfg_file.write_text(
        "llm:\n  provider: openai\n  api_key: sk-test\n  model: test\n"
        f"projects:\n  - name: proj\n    path: {proj.as_posix()}\n",
        encoding="utf-8")
    cfg = load_config(cfg_file, require_api_key=False)
    return tmp, AppState(cfg, Scheduler(cfg))


def _prepare(state: AppState) -> tuple[Path, str]:
    task_id = "P1-review"
    path = state.agents["proj"].tasks_dir / f"{task_id}.md"
    path.write_text(
        "---\ntitle: 审查裁决\npriority: P1\nstatus: blocked\n---\n\n正文\n",
        encoding="utf-8")
    rec = get_run_store().new_run("proj", task_id)
    assert rec is not None
    rec.artifact("review.json", json.dumps({
        "verdict": "fail", "source": "review", "summary": "实现有问题",
        "issues": [
            {"file": "app.py", "line": 3, "severity": "blocker",
             "message": "空名字仍崩溃", "issue_id": ISSUE_ID,
             "fingerprint": "app.py|3|blocker", "verified": True,
             "criterion": "空名字不崩溃", "evidence": "app.py:3 直接 upper()",
             "disposition": ""},
            {"file": "app.py", "line": 5, "severity": "minor",
             "message": "命名建议", "issue_id": "cc33dd44",
             "fingerprint": "app.py|5|minor", "verified": True,
             "disposition": ""},
        ],
    }, ensure_ascii=False, indent=2))
    rec.finish("blocked", "review_fail")
    return path, rec.run_id


def _post(port: int, path: str, body: dict) -> dict:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("POST", path, body=json.dumps(body),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        return json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


def check_guards(state: AppState) -> None:
    body = {"project": "proj", "id": "P1-review", "run_id": "x",
            "issue_id": ISSUE_ID, "action": "reject", "reason": "误报"}
    try:
        state.review_issue_disposition(body, actor="api_key:demo")
        raise AssertionError("API Key 应被拒绝")
    except ValueError as e:
        assert "API Key" in str(e)
    try:
        state.review_issue_disposition(
            {**body, "run_id": _run_id(state), "reason": ""}, actor="user")
        raise AssertionError("驳回未填理由应被拒绝")
    except ValueError as e:
        assert "理由" in str(e)
    ev = get_task_controls().begin("proj", "P1-review")
    try:
        try:
            state.review_issue_disposition(
                {**body, "run_id": _run_id(state), "reason": "误报"}, actor="user")
            raise AssertionError("执行中应被拒绝")
        except ValueError as e:
            assert "正在执行" in str(e)
    finally:
        get_task_controls().end("proj", "P1-review")
        ev.set()
    print("① 守卫：API Key / 缺理由 / 执行中均拒绝 ✅")


def _run_id(state: AppState) -> str:
    runs = get_run_store().list_runs(project="proj", task_id="P1-review", limit=1)
    assert runs, "应存在 run"
    return str(runs[0]["run_id"])


def check_accept_reject_and_audit(tmp: Path, state: AppState, task_path: Path,
                                  run_id: str) -> None:
    issue = get_run_store().review_issues_for_task("proj", "P1-review")[0]
    assert issue["issue_id"] == ISSUE_ID and issue["disposition"] == ""

    acc = state.review_issue_disposition({
        "project": "proj", "id": "P1-review", "run_id": run_id,
        "issue_id": ISSUE_ID, "action": "accept"}, actor="user")
    assert acc["issue"]["disposition"] == "accepted"
    assert acc["blocking_remaining"] == 1

    server = make_server(state, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        r = _post(port, "/api/task/review/disposition", {
            "project": "proj", "id": "P1-review", "run_id": run_id,
            "issue_id": ISSUE_ID, "action": "reject",
            "reason": "人工确认这是需求要求的既有行为"})
        assert r["ok"] and r["issue"]["disposition"] == "rejected", r
        assert r["blocking_remaining"] == 0 and r["all_blocking_rejected"] is True
        r2 = _post(port, "/api/task/review/disposition", {
            "project": "proj", "id": "P1-review", "run_id": run_id,
            "issue_id": ISSUE_ID, "action": "reject", "reason": ""})
        assert r2.get("ok") is not True
    finally:
        server.shutdown()

    updated = get_run_store().load_run("proj", run_id, limit=2000)
    issues = updated["review_issues"]
    target = next(i for i in issues if i["issue_id"] == ISSUE_ID)
    assert target["disposition"] == "rejected"
    assert "既有行为" in target["disposition_reason"]
    assert updated["review_verdict"] == "fail"
    stats = get_run_store().review_issue_stats("proj", run_id)
    assert stats["rejected"] == 1 and stats["accepted"] == 0, stats
    assert stats["verified"] == 2 and stats["unverified"] == 0, stats

    events = [e for e in updated["events"]
              if e["type"] == "review_issue_disposition"]
    assert events and events[-1]["data"]["action"] == "reject", events

    body = task_path.read_text(encoding="utf-8")
    assert "## 人工审查裁决" in body and "既有行为" in body
    assert "人工驳回审查意见" in body
    assert parse_task_file(task_path).status == "blocked"

    audit = get_audit_log().tail(action="task.review_disposition", limit=10)
    assert audit, "应写入审计"
    assert audit[-1]["result"] in ("ok", "error")
    print("② 接受/驳回回写 review.json + 事件 + 任务进度 + 审计 ✅")


def main() -> int:
    tmp, state = _env()
    try:
        task_path, run_id = _prepare(state)
        check_guards(state)
        check_accept_reject_and_audit(tmp, state, task_path, run_id)
        print("\n人工审查裁决 API 自检全部通过 ✅")
        return 0
    finally:
        try:
            get_run_store().close()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())
