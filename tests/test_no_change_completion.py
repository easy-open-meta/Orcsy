"""无文件改动的完成语义：显式只读任务直接 done，声明改动却无实际改动仍 blocked。

运行：uv run python tests/test_no_change_completion.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.config import LLMConfig, ProjectConfig
from orcsy.executor import TaskExecutor
from orcsy.git.ops import Git
from orcsy.llm import LLMClient
from orcsy.tasks.model import parse_task_file
from orcsy.tools import dispatch_tool


class _ScriptedLLM(LLMClient):
    script: list[tuple[str, dict]] = []

    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.messages: list[dict] = []
        self.usage = {"turns": 0, "prompt_tokens": 0, "completion_tokens": 0}

    def reset(self, system_prompt: str) -> None:
        self.messages = [{"role": "system", "content": system_prompt}]

    def run_task_loop(self, user_prompt: str, ctx, *, max_turns=40, on_progress=None):
        from orcsy.llm import finish_response
        for name, args in self.script:
            self.usage["turns"] += 1
            if name == "finish":
                return finish_response(args)
            dispatch_tool(ctx, name, args)
        return finish_response({"action": "blocked", "summary": "script exhausted"})


def _make_project(tmp: Path, name: str) -> tuple[ProjectConfig, LLMConfig, Path]:
    proj_dir = tmp / name
    proj_dir.mkdir()
    g = Git(proj_dir)
    g.init()
    g.run("config", "user.email", "test@example.com")
    g.run("config", "user.name", "test")
    (proj_dir / "README.md").write_text("# Demo\n", encoding="utf-8")
    (proj_dir / "AGENT.md").write_text("# Guide\n", encoding="utf-8")
    g.ensure_gitignore(["tasks/", "AGENT.md", ".worktree-arranger/"])
    g.add_all()
    g.commit("chore: init")
    proj = ProjectConfig(name=name, path=proj_dir)
    return proj, LLMConfig(api_key="fake", base_url="http://localhost:9", model="fake-m"), proj_dir


def _write_task(proj_dir: Path, stem: str) -> Path:
    tasks_dir = proj_dir / "tasks"
    tasks_dir.mkdir(parents=True, exist_ok=True)
    path = tasks_dir / f"{stem}.md"
    path.write_text(
        "---\ntitle: 只读冒烟检查\npriority: P1\nstatus: open\n---\n\n"
        "只运行一条命令并汇报结果，不修改任何文件。\n",
        encoding="utf-8",
    )
    return path


def _run(proj: ProjectConfig, llm: LLMConfig, task_path: Path):
    import orcsy.executor as ex_mod
    orig = ex_mod.LLMClient
    ex_mod.LLMClient = _ScriptedLLM
    try:
        ex = TaskExecutor(
            proj, llm, commit_and_merge=False,
            worktree_isolation=True, per_task_worktree=True,
            produces_code=True, team_role="backend",
        )
        return ex.run_task(parse_task_file(task_path), "# Guide")
    finally:
        ex_mod.LLMClient = orig


def check_no_change_is_done() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="m1-nochange-"))
    try:
        proj, llm, proj_dir = _make_project(tmp, "nochange")
        task_path = _write_task(proj_dir, "P1-smoke")
        _ScriptedLLM.script = [
            ("finish", {"action": "completed",
                        "summary": "RUNNER_LIVE_OK", "files_changed": [],
                        "commit_message": ""}),
        ]
        res = _run(proj, llm, task_path)
        assert res.outcome == "done", res.notes
        assert "按只读/验证任务直接完成" in res.notes, res.notes
        assert res.files_changed == []
        print("① 代码角色显式无文件改动：直接 done ✅")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_claimed_but_unchanged_is_blocked() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="m1-claim-"))
    try:
        proj, llm, proj_dir = _make_project(tmp, "claimed")
        task_path = _write_task(proj_dir, "P1-fake-done")
        _ScriptedLLM.script = [
            ("finish", {"action": "completed",
                        "summary": "假装改了", "files_changed": ["calc.py"],
                        "commit_message": "fix: fake"}),
        ]
        res = _run(proj, llm, task_path)
        assert res.outcome == "blocked", res.outcome
        assert "声明了文件改动但 worktree 无实际改动" in res.notes, res.notes
        print("② 声明改动但实际无改动：仍 blocked ✅")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    check_no_change_is_done()
    check_claimed_but_unchanged_is_blocked()
    print("\n无文件改动完成语义自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
