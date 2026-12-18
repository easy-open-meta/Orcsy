"""ORC-02 候选补丁与单写协调器测试：候选留痕、来源校验、串行写与决策账本。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.candidates import (
    MergeCoordinator, load_candidate, record_decision, register_candidate,
)
from orcsy.config import LLMConfig, ProjectConfig
from orcsy.executor import TaskExecutor, TaskResult
from orcsy.git_ops import Git
from orcsy.task_model import Task


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.org")
    (repo / "base.txt").write_text("base\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")


def _branch_change(repo: Path, branch: str, filename: str, content: str) -> str:
    _git(repo, "checkout", "-B", branch, "main")
    (repo / filename).write_text(content, encoding="utf-8")
    _git(repo, "add", filename)
    _git(repo, "commit", "-m", f"change {filename}")
    sha = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "main")
    return sha


def check_candidate_registration() -> None:
    with tempfile.TemporaryDirectory() as td:
        tasks = Path(td) / "tasks"
        c1 = register_candidate(
            tasks, "T-A", branch="orcsy/task/p/T-A", base_branch="main",
            base_sha="b" * 40, head_sha="a" * 40, files=["a.py", "b.py"],
            role="backend", agent_name="后端", run_id="run1",
            parallel_group="wave-1", source="worktree")
        assert c1["revision"] == 1 and c1["status"] == "pending"
        assert c1["file_count"] == 2 and c1["parallel_group"] == "wave-1"
        # 同候选新 WIP 提交更新 head 且保留历史决策
        record_decision(tasks, "T-A", decision="blocked", target="main",
                        reason="premerge_test_failed")
        c2 = register_candidate(
            tasks, "T-A", branch="orcsy/task/p/T-A", base_branch="main",
            base_sha="b" * 40, head_sha="c" * 40, files=["a.py"],
            role="backend", agent_name="后端", run_id="run2",
            parallel_group="wave-1", source="worktree")
        assert c2["revision"] == 3
        assert c2["status"] == "pending" and c2["head_sha"] == "c" * 40
        assert len(c2["decisions"]) == 1 and c2["run_id"] == "run2"
        print("ok: 候选登记/更新字段/保留历史决策")


def check_single_writer_serial_and_ledger() -> None:
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "repo"
        tasks = repo / "tasks"
        _init_repo(repo)
        head_a = _branch_change(repo, "taskA", "a.txt", "a\n")
        head_b = _branch_change(repo, "taskB", "b.txt", "b\n")
        register_candidate(tasks, "T-A", branch="taskA", base_branch="main",
                           head_sha=head_a, files=["a.txt"], role="backend",
                           agent_name="A", parallel_group="wave-1")
        register_candidate(tasks, "T-B", branch="taskB", base_branch="main",
                           head_sha=head_b, files=["b.txt"], role="frontend",
                           agent_name="B", parallel_group="wave-1")
        lock = threading.Lock()
        coord = MergeCoordinator(tasks, lock=lock)
        coord._target_head = lambda b: Git(repo).rev_parse(b)  # type: ignore[attr-defined]
        active = 0
        max_active = 0
        guard = threading.Lock()

        def apply(branch: str):
            nonlocal active, max_active
            with guard:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.05)
            try:
                git = Git(repo)
                ok = git.run("merge", "--no-ff", "-m", f"merge {branch}", branch,
                             check=False)
                with guard:
                    active -= 1
                return ok.strip() != ""
            except Exception:
                with guard:
                    active -= 1
                raise

        task_a = Task(id="T-A", path=tasks / "T-A.md", title="A")
        task_b = Task(id="T-B", path=tasks / "T-B.md", title="B")
        res_a = TaskResult(task_id="T-A", outcome="done", wip_commit=head_a[:7], run_id="rA")
        res_b = TaskResult(task_id="T-B", outcome="done", wip_commit=head_b[:7], run_id="rB")
        out: dict[str, object] = {}

        def run_one(tid: str, task: Task, res: TaskResult, branch: str):
            out[tid] = coord.execute(
                task, res, branch, target_branch="main",
                apply_fn=lambda branch=branch: apply(branch),
                role=res.role, agent_name=res.agent_name)

        th1 = threading.Thread(target=run_one,
                               args=("T-A", task_a, res_a, "taskA"))
        th2 = threading.Thread(target=run_one,
                               args=("T-B", task_b, res_b, "taskB"))
        th1.start(); th2.start(); th1.join(); th2.join()
        assert max_active == 1, f"shared branch had concurrent writers: {max_active}"
        assert out == {"T-A": True, "T-B": True}, out
        ca = load_candidate(tasks, "T-A")
        cb = load_candidate(tasks, "T-B")
        assert ca["status"] == "merged" and cb["status"] == "merged"
        assert ca["parallel_group"] == "wave-1"
        ledger = (tasks / ".candidates" / "decisions.jsonl").read_text(encoding="utf-8")
        lines = [json.loads(x) for x in ledger.splitlines() if x.strip()]
        assert len(lines) == 2
        assert sorted(x["coordinator_step"] for x in lines) == [1, 2]
        assert all(x["target"] == "main" and x["decision"] == "merged" for x in lines)
        assert all(x["target_head"] for x in lines), lines
        print("ok: 单写串行合入（max_active=1）/ 两条合并决策按步可追溯")


def check_provenance_and_conflict_decisions() -> None:
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "repo"
        tasks = repo / "tasks"
        _init_repo(repo)
        head_c = _branch_change(repo, "taskC", "x.txt", "x\n")
        register_candidate(tasks, "T-C", branch="taskC", base_branch="main",
                           head_sha=head_c, files=["x.txt"])
        coord = MergeCoordinator(tasks)
        called: list[bool] = []
        task = Task(id="T-C", path=tasks / "T-C.md", title="C")
        res = TaskResult(task_id="T-C", outcome="done", wip_commit=head_c[:7])
        got = coord.execute(task, res, "wrong-branch", target_branch="main",
                            apply_fn=lambda: called.append(True) or True)
        assert got is None and not called
        assert res.block_reason == "candidate_mismatch"
        cand = load_candidate(tasks, "T-C")
        assert cand["status"] == "rejected"
        assert cand["decisions"][-1]["reason"] == "candidate_branch_mismatch"

        # 冲突：apply_fn 返回 False → conflict 决策且候选状态 conflict
        register_candidate(tasks, "T-D", branch="taskD", base_branch="main",
                           head_sha="d" * 40, files=["x.txt"])
        res_d = TaskResult(task_id="T-D", outcome="done", wip_commit="d" * 7)
        res_d.notes = "merge conflict"
        coord2 = MergeCoordinator(tasks)
        got2 = coord2.execute(
            Task(id="T-D", path=tasks / "T-D.md", title="D"), res_d, "taskD",
            target_branch="main", apply_fn=lambda: False)
        assert got2 is False
        cd = load_candidate(tasks, "T-D")
        assert cd["status"] == "conflict"
        assert cd["decisions"][-1]["decision"] == "conflict"
        assert "merge conflict" in cd["decisions"][-1]["reason"]

        # 异常：apply_fn 抛异常也落 error 决策后再上抛
        register_candidate(tasks, "T-E", branch="taskE", base_branch="main",
                           head_sha="e" * 40)
        coord3 = MergeCoordinator(tasks)

        def boom():
            raise RuntimeError("boom")

        try:
            coord3.execute(
                Task(id="T-E", path=tasks / "T-E.md", title="E"),
                TaskResult(task_id="T-E", outcome="done", wip_commit="e" * 7),
                "taskE", target_branch="main", apply_fn=boom)
            raise AssertionError("exception must propagate")
        except RuntimeError:
            pass
        ce = load_candidate(tasks, "T-E")
        assert ce["status"] == "error"
        assert "RuntimeError: boom" in ce["decisions"][-1]["reason"]
        print("ok: 来源不符拒绝 / 冲突与异常都落决策账本")


def check_executor_records_candidate() -> None:
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "repo"
        _init_repo(repo)
        tasks = repo / "tasks"
        branch = "orcsy/task/p/T-1"
        _git(repo, "checkout", "-B", branch, "main")
        (repo / "new.py").write_text("print('x')" + chr(10), encoding="utf-8")
        _git(repo, "add", "new.py")
        _git(repo, "commit", "-m", "change new.py")
        head = _git(repo, "rev-parse", "HEAD")
        project = ProjectConfig(name="p", path=repo)
        ex = TaskExecutor(project, LLMConfig(api_key="k", model="m"),
                          commit_and_merge=False, worktree_isolation=True,
                          per_task_worktree=True, produces_code=True)
        task = Task(id="T-1", path=tasks / "T-1.md", title="test")
        task._parallel_group = "wave-9"  # type: ignore[attr-defined]
        res = TaskResult(task_id="T-1", outcome="done", wip_commit=head[:7])
        ex._record_commit_artifact(task, res, Git(repo), "main")
        cand = load_candidate(tasks, "T-1")
        assert cand and cand["branch"] == branch
        assert cand["head_sha"] == head and cand["base_branch"] == "main"
        assert "new.py" in cand["files"] and cand["parallel_group"] == "wave-9"
        print("ok: TaskExecutor 提交后登记候选（head/base/files/parallel_group）")


def main() -> int:
    check_candidate_registration()
    check_single_writer_serial_and_ledger()
    check_provenance_and_conflict_decisions()
    check_executor_records_candidate()
    print("\nORC-02 候选补丁与单写协调器测试全部通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
