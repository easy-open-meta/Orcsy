"""SEC-01 人工回滚：事务预览、回滚、审计与守卫。

运行：uv run python tests/test_task_rollback.py
"""

from __future__ import annotations

import http.client
import json
import shutil
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.config import load_config
from orcsy.git.ops import Git
from orcsy.runlog import get_run_store
from orcsy.runtime.audit import get_audit_log
from orcsy.runtime.scheduler import Scheduler
from orcsy.tasks.control import get_task_controls
from orcsy.tasks.model import parse_task_file
from orcsy.tasks.transaction import TaskTransaction
from orcsy.web import AppState, make_server


def _env() -> tuple[Path, AppState]:
    tmp = Path(tempfile.mkdtemp(prefix="sec01-rollback-"))
    proj = tmp / "proj"
    proj.mkdir(parents=True)
    (proj / "app.py").write_text("BASE = 1\n", encoding="utf-8")
    (proj / "AGENT.md").write_text("# Guide\n", encoding="utf-8")
    (proj / "tasks").mkdir()
    git = Git(proj)
    git.init()
    git.run("add", ".")
    git.run("commit", "-m", "base")
    cfg_file = tmp / "config.yaml"
    cfg_file.write_text(
        "llm:\n  provider: openai\n  api_key: sk-test\n  model: test\n"
        f"projects:\n  - name: proj\n    path: {proj.as_posix()}\n",
        encoding="utf-8")
    cfg = load_config(cfg_file, require_api_key=False)
    return tmp, AppState(cfg, Scheduler(cfg))


def _task(state: AppState, task_id: str, title: str):
    path = state.agents["proj"].tasks_dir / f"{task_id}.md"
    path.write_text(
        f"---\ntitle: {title}\npriority: P1\nstatus: blocked\n---\n\n正文\n",
        encoding="utf-8")
    return path, parse_task_file(path)


def _prepare(state: AppState, task_id: str, title: str) -> tuple[Path, Path]:
    """建任务 + worktree + 一条带 transaction.json 的 run；返回 (task_path, worktree)。"""
    agent = state.agents["proj"]
    task_path, task = _task(state, task_id, title)
    wt = agent.executor._task_worktree(task)
    branch = agent.executor._task_branch(task)
    agent.executor.worktree_mgr.setup(task, branch, wt,
                                      tasks_dir="tasks", guide_file="AGENT.md")
    (wt / "app.py").write_text("BASE = 2\n", encoding="utf-8")
    (wt / "new.txt").write_text("created\n", encoding="utf-8")
    tx = TaskTransaction.start(wt, project="proj", task_id=task_id,
                               branch=branch, isolation="worktree")
    assert tx is not None
    rec = get_run_store().new_run("proj", task_id)
    assert rec is not None
    rec.artifact("transaction.json",
                 json.dumps(tx.to_record("committed"), ensure_ascii=False, indent=2))
    rec.finish("blocked", "review_fail")
    return task_path, wt


def _post(port: int, path: str, body: dict) -> dict:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("POST", path, body=json.dumps(body),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        return json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


def check_rollback_and_audit(tmp: Path, state: AppState) -> None:
    task_path, wt = _prepare(state, "P1-tx", "人工回滚")
    info = state.task_transaction({"project": "proj", "id": "P1-tx"})
    assert info["exists"] and info["rollbackable"] and info["worktree_exists"], info

    server = make_server(state, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        body = _post(server.server_address[1], "/api/task/rollback",
                     {"project": "proj", "id": "P1-tx"})
    finally:
        server.shutdown()
        server.server_close()
    assert body.get("ok") is True, body
    assert body["transaction"]["restored_files"] == 1, body
    assert body["transaction"]["removed_files"] == 1, body
    assert (wt / "app.py").read_text(encoding="utf-8") == "BASE = 1\n"
    assert not (wt / "new.txt").exists()
    assert "人工回滚事务" in task_path.read_text(encoding="utf-8")

    audit = get_audit_log().tail(action="task.rollback")
    assert audit, "人工回滚必须写审计"
    assert audit[0]["target"] == "proj/P1-tx", audit[0]

    # 已回滚：预览不可再点，再次回滚被拒绝
    info2 = state.task_transaction({"project": "proj", "id": "P1-tx"})
    assert info2["status"] == "rolled_back" and not info2["rollbackable"], info2
    try:
        state.rollback_task_transaction({"project": "proj", "id": "P1-tx"},
                                        actor="user")
    except ValueError as e:
        assert "已经回滚" in str(e), e
    else:
        raise AssertionError("重复回滚应被拒绝")
    print("① HTTP 人工回滚：文件恢复/未跟踪删除/审计/重复回滚拒绝 ✅")


def check_guards(tmp: Path, state: AppState) -> None:
    _prepare(state, "P1-guard", "守卫")
    try:
        state.rollback_task_transaction({"project": "proj", "id": "P1-guard"},
                                        actor="api_key:demo")
    except ValueError as e:
        assert "API Key" in str(e), e
    else:
        raise AssertionError("API Key 不得代操作人工回滚")

    get_task_controls().begin("proj", "P1-guard")
    try:
        state.rollback_task_transaction({"project": "proj", "id": "P1-guard"},
                                        actor="user")
    except ValueError as e:
        assert "正在执行" in str(e), e
    else:
        raise AssertionError("执行中的任务不得回滚")
    finally:
        get_task_controls().end("proj", "P1-guard")

    # worktree 不存在：明确提示无法回滚
    _task_path, wt = _prepare(state, "P1-gone", "worktree 已删")
    shutil.rmtree(wt, ignore_errors=True)
    info = state.task_transaction({"project": "proj", "id": "P1-gone"})
    assert info["exists"] and not info["rollbackable"], info
    assert "worktree 已不存在" in info["reason"], info
    try:
        state.rollback_task_transaction({"project": "proj", "id": "P1-gone"},
                                        actor="user")
    except ValueError as e:
        assert "worktree 已不存在" in str(e), e
    else:
        raise AssertionError("worktree 缺失时必须拒绝回滚")
    print("② 守卫：API Key 拒绝 / 执行中拒绝 / worktree 缺失拒绝 ✅")


def main() -> int:
    tmp, state = _env()
    try:
        check_rollback_and_audit(tmp, state)
        check_guards(tmp, state)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\nSEC-01 人工回滚自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
