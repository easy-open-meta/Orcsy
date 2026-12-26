"""CTX-03 外化进度状态测试：版本/时间戳、checkpoint 上限、并发写、prompt 摘要与工具。"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.tasks.model import Task
from orcsy.tasks.state import (
    MAX_CHECKPOINTS,
    STATE_VERSION,
    clear_state,
    load_state,
    progress_summary,
    record_progress_line,
    state_path,
    tasks_dir_for_path,
    update_state,
)
from orcsy.tools import ToolContext, dispatch_tool


def check_revision_and_checkpoints() -> None:
    with tempfile.TemporaryDirectory() as td:
        tasks = Path(td) / "tasks"
        s1 = update_state(tasks, "T1", status="in_progress", phase="starting",
                          summary="begin", run_id="run-1", resume=False)
        assert s1["version"] == STATE_VERSION and s1["revision"] == 1
        assert s1["created_at"] and s1["updated_at"]
        assert state_path(tasks, "T1").is_file()
        # 无变化不推进 revision
        s1b = update_state(tasks, "T1", status="in_progress", phase="starting",
                           summary="begin", run_id="run-1", resume=False)
        assert s1b["revision"] == 1
        # 进度更新推进 revision 并记录 checkpoint
        s2 = update_state(tasks, "T1", phase="editing",
                          last_progress="第 2 轮 · edit_file · x.py")
        assert s2["revision"] == 2
        assert s2["checkpoints"][-1]["phase"] == "editing"
        # checkpoint 有界，避免长任务状态文件无限膨胀
        for i in range(MAX_CHECKPOINTS + 8):
            update_state(tasks, "T1", last_progress=f"第 {i + 3} 轮 · run_command · test")
        s3 = load_state(tasks, "T1")
        assert len(s3["checkpoints"]) <= MAX_CHECKPOINTS
        assert s3["revision"] == 2 + MAX_CHECKPOINTS + 8
        # 摘要包含关键字段且长度有界
        text = progress_summary(tasks, "T1", max_chars=600)
        assert "Task state v1 rev" in text and "editing" in text or "testing" in text
        assert len(text) <= 600
        print("ok: 状态版本/时间戳/checkpoint 有界/摘要")


def check_progress_line_phase_and_paths() -> None:
    with tempfile.TemporaryDirectory() as td:
        tasks = Path(td) / "tasks"
        md = tasks / "T2.md"
        md.parent.mkdir(parents=True, exist_ok=True)
        md.write_text("---\ntitle: t\npriority: P2\nstatus: open\n---\n\nbody\n",
                      encoding="utf-8")
        before = md.read_text(encoding="utf-8")
        record_progress_line(md, "第 1 轮 · edit_file · a.py", run_id="r2")
        s = load_state(tasks, "T2")
        assert s["phase"] == "editing" and "edit_file" in s["last_progress"]
        record_progress_line(md, "第 2 轮 · run_command · pytest")
        s2 = load_state(tasks, "T2")
        assert s2["phase"] == "testing" and s2["revision"] > s["revision"]
        # 外化写入不改任务 Markdown（任务正文不随进度单调膨胀）
        assert md.read_text(encoding="utf-8") == before
        # done 归档路径也能推导出任务目录
        assert tasks_dir_for_path(tasks / "done" / "T2.md") == tasks
        clear_state(tasks, "T2")
        assert load_state(tasks, "T2")["revision"] == 0
        print("ok: 进度行映射 phase / 不膨胀任务正文 / 归档路径兼容")


def check_concurrent_writes() -> None:
    with tempfile.TemporaryDirectory() as td:
        tasks = Path(td) / "tasks"
        n_threads, per = 8, 6
        errors: list[Exception] = []

        def worker(idx: int) -> None:
            try:
                for j in range(per):
                    update_state(tasks, "TC", last_progress=f"t{idx}-{j}")
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors, errors
        raw = state_path(tasks, "TC").read_text(encoding="utf-8")
        data = json.loads(raw)
        assert data["revision"] == n_threads * per, data["revision"]
        assert len(data["checkpoints"]) <= MAX_CHECKPOINTS
        print("ok: 并发状态写入无丢更新 / 无损坏 / checkpoint 有界")


def check_read_task_state_tool() -> None:
    with tempfile.TemporaryDirectory() as td:
        tasks = Path(td) / "tasks"
        md = tasks / "T3.md"
        md.parent.mkdir(parents=True, exist_ok=True)
        md.write_text("---\ntitle: t\npriority: P2\nstatus: open\n---\n\nbody\n",
                      encoding="utf-8")
        update_state(tasks, "T3", status="in_progress", phase="exploring",
                     summary="found routes", remaining=["write tests"])
        task = Task(id="T3", path=md, title="t", description="body")
        ctx = ToolContext(root=Path(td), current_task=task)
        out = dispatch_tool(ctx, "read_task_state", {})
        assert "Task state v1" in out and "found routes" in out and "write tests" in out
        empty = ToolContext(root=Path(td))
        out2 = dispatch_tool(empty, "read_task_state", {})
        assert out2.startswith("Error:")
        print("ok: read_task_state 工具按需返回摘要 / 无任务时报错")


def check_prompt_injection_is_bounded() -> None:
    from orcsy.config import ProjectConfig
    from orcsy.executor import TaskExecutor
    with tempfile.TemporaryDirectory() as td:
        tasks = Path(td) / "tasks"
        md = tasks / "T4.md"
        md.parent.mkdir(parents=True, exist_ok=True)
        body = chr(10).join([
            "---", "title: t", "priority: P2", "status: open", "---", "", "body", "",
        ])
        md.write_text(body, encoding="utf-8")
        update_state(tasks, "T4", status="in_progress", phase="editing",
                     summary="prior summary", remaining=["finish test"])
        ex = TaskExecutor.__new__(TaskExecutor)
        ex.project = ProjectConfig(name="p", path=Path(td))
        ex.team_role = ""
        ex.is_git_repo = False
        ex.gitlinks = []
        task = Task(id="T4", path=md, title="t", description="body")
        prompt = ex._build_task_prompt(task, None)
        assert "## Externalized Progress State" in prompt
        assert "prior summary" in prompt and "finish test" in prompt
        assert "read_task_state" in prompt
        assert "Task state v1 rev" in prompt
        print("ok: 断点续跑任务提示词注入紧凑状态摘要且指向按需工具")


def main() -> int:
    check_revision_and_checkpoints()
    check_progress_line_phase_and_paths()
    check_concurrent_writes()
    check_read_task_state_tool()
    check_prompt_injection_is_bounded()
    print("\nCTX-03 进度状态外化测试全部通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
