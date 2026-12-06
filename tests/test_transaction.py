"""SEC-01 事务沙盒自检：worktree 文件回滚 / 保留成果 / 任务取消集成。

运行：uv run python tests/test_transaction.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from orcsy.config import (
    LLMConfig,
    ProjectConfig,
    ReviewConfig,
    TransactionalSandboxConfig,
    validate_transactional_sandbox,
)
from orcsy.executor import TaskExecutor
from orcsy.git_ops import Git
from orcsy.task_model import parse_task_file
from orcsy.tools import TaskStopped, dispatch_tool
from orcsy.transaction import TaskTransaction


def _repo(root: Path) -> Git:
    root.mkdir(parents=True)
    (root / "app.py").write_text("BASE = 1\n", encoding="utf-8")
    git = Git(root)
    git.init()
    git.run("add", ".")
    git.run("commit", "-m", "base")
    return git


def check_transaction_module() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "repo"
        git = _repo(root)
        base = git.run("rev-parse", "HEAD").strip()
        tx = TaskTransaction.start(root, run_id="run-1")
        assert tx is not None and tx.base_commit == base
        (root / "app.py").write_text("BASE = 2\n", encoding="utf-8")
        (root / "new.txt").write_text("created\n", encoding="utf-8")
        tx.note_services([{"name": "web", "port": 8000, "pid": 123}])
        result = tx.rollback("cancelled")
        assert result.status == "rolled_back", result.to_dict()
        assert result.restored_files == 1
        assert result.removed_files == 1
        assert result.services_stopped == 1
        assert (root / "app.py").read_text(encoding="utf-8") == "BASE = 1\n"
        assert not (root / "new.txt").exists()
        assert git.run("status", "--porcelain") == ""
        assert git.run("rev-parse", "HEAD").strip() == base

        # 保留成果（commit）不回滚
        tx2 = TaskTransaction.start(root)
        assert tx2 is not None
        (root / "app.py").write_text("BASE = 3\n", encoding="utf-8")
        assert tx2.commit().status == "committed"
        assert "BASE = 3" in (root / "app.py").read_text(encoding="utf-8")

        # 无提交的仓库不创建事务
        empty = Path(td) / "empty"
        empty.mkdir()
        Git(empty).init()
        assert TaskTransaction.start(empty) is None
    print("① 文件回滚 / 未跟踪清理 / 服务计数 / 提交保留 ✅")


def check_config() -> None:
    cfg = validate_transactional_sandbox({
        "enabled": True, "mode": "worktree",
        "rollback_on": ["cancelled", "cancelled", "execution_error"]})
    assert cfg.enabled and cfg.rollback_on == ["cancelled", "execution_error"]
    assert validate_transactional_sandbox(None).enabled is False
    for raw in ({"mode": "container"}, {"rollback_on": ["review_fail"]},
                {"rollback_on": "cancelled"}):
        try:
            validate_transactional_sandbox(raw)
        except ValueError:
            pass
        else:
            raise AssertionError(f"应拒绝：{raw}")
    print("② 配置校验：worktree / 触发项 / 默认关闭 ✅")


def check_executor_cancel_rollback() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "app"
        git = _repo(root)
        (root / "tasks").mkdir()
        (root / "AGENT.md").write_text("## 指引\n", encoding="utf-8")
        git.run("add", ".")
        git.run("commit", "-m", "tasks")
        task_path = root / "tasks" / "P1-tx.md"
        task_path.write_text(
            "---\ntitle: 事务测试\npriority: P1\nstatus: open\n---\n\n正文\n",
            encoding="utf-8")
        task = parse_task_file(task_path)
        proj = ProjectConfig(name="app", path=root, tasks_dir="tasks",
                             guide_file="AGENT.md")

        class _Client:
            def __init__(self, cfg) -> None:
                self.usage = {"turns": 1, "prompt_tokens": 1,
                              "completion_tokens": 1}

            def reset(self, system_prompt: str) -> None:
                pass

            def run_task_loop(self, task_prompt, ctx, max_turns=40,
                              on_progress=None):
                dispatch_tool(ctx, "write_file", json.dumps({
                    "path": "app.py", "content": "BASE = 99\n"}))
                raise TaskStopped()

        executor_mod = sys.modules["orcsy.executor"]
        original = executor_mod.LLMClient
        executor_mod.LLMClient = _Client
        try:
            ex = TaskExecutor(
                proj, LLMConfig(api_key="f", base_url="http://localhost:9",
                                model="fake"),
                review_cfg=ReviewConfig(enabled=False), review_llm=None,
                worktree_isolation=True, per_task_worktree=True,
                transactional_sandbox=TransactionalSandboxConfig(
                    enabled=True, rollback_on=["cancelled"]))
            result = ex.run_task(task, guide_content="## 指引\n")
        finally:
            executor_mod.LLMClient = original
        assert result.outcome == "cancelled", (result.outcome, result.notes)
        assert result.transaction["status"] == "rolled_back", result.transaction
        assert result.transaction["restored_files"] >= 1, result.transaction
        assert "BASE = 1" in (root / "app.py").read_text(encoding="utf-8")
        assert "[事务回滚]" in result.notes
    print("③ 执行器集成：任务取消 → worktree 回滚、主工作区不变 ✅")


def main() -> int:
    check_transaction_module()
    check_config()
    check_executor_cancel_rollback()
    print("\nSEC-01 事务沙盒自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
