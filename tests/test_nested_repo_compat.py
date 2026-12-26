"""caresy 类特殊仓库兼容：含 gitlink/嵌套 Git 仓库时自动回退主工作区模式。"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.config import LLMConfig, ProjectConfig, ReviewConfig
from orcsy.executor import TaskExecutor
from orcsy.runtime.prompts import build_review_system_prompt, build_system_prompt
from orcsy.tasks.model import parse_task_file


def _git(cwd: Path, *args: str) -> str:
    p = subprocess.run(["git", "-C", str(cwd), *args],
                       capture_output=True, text=True)
    assert p.returncode == 0, (args, p.stdout, p.stderr)
    return p.stdout.strip()


def _make_repo_with_gitlink(root: Path) -> tuple[Path, Path]:
    parent = root / "caresy"
    parent.mkdir()
    nested = parent / "caresy-api"
    nested.mkdir()
    _git(nested, "init", "-q")
    _git(nested, "config", "user.email", "t@t")
    _git(nested, "config", "user.name", "t")
    (nested / "Program.cs").write_text("class A {}\n", encoding="utf-8")
    _git(nested, "add", "-A")
    _git(nested, "commit", "-qm", "init")
    nested_sha = _git(nested, "rev-parse", "HEAD")

    _git(parent, "init", "-q")
    _git(parent, "config", "user.email", "t@t")
    _git(parent, "config", "user.name", "t")
    _git(parent, "checkout", "-b", "main")
    _git(parent, "update-index", "--add", "--cacheinfo",
         f"160000,{nested_sha},caresy-api")
    _git(parent, "commit", "-qm", "add nested repo")
    return parent, nested


def test_gitlink_detection_and_workspace_fallback() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="nested-repo-"))
    try:
        parent, nested = _make_repo_with_gitlink(tmp)
        project = ProjectConfig(name="caresy", path=parent)
        ex = TaskExecutor(project, LLMConfig(
            api_key="k", base_url="http://localhost:9", model="m"))
        assert ex.is_git_repo is True
        assert ex.gitlinks == ["caresy-api"], ex.gitlinks
        assert ex.worktree_isolation is False, "含 gitlink 应回退主工作区模式"
        assert ex.per_task_worktree is False
        assert ex.worktree_mgr.worktree_isolation is False

        prompt = build_system_prompt(project, "# guide", True,
                                     nested_repos=ex.gitlinks)
        assert "Nested Git Repositories" in prompt and "caresy-api" in prompt
        assert "no worktree isolation" in prompt

        # 嵌套仓库改动能被工作区 diff 收集（父仓库 git diff 看不到这些文件）
        (nested / "Program.cs").write_text("class A { int x; }\n", encoding="utf-8")
        diff = ex._workspace_diff()
        assert "nested repo: caresy-api" in diff, diff[:500]
        assert "int x" in diff, diff[:500]
        print("ok: gitlink 检测 / 主工作区回退 / 嵌套 diff / 提示词")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class _ScriptedReviewLLM:
    """补审用替身：先对审查根执行 list_dir('.') 验证根真实存在，再 finish pass。"""

    system_prompts: list[str] = []

    def __init__(self, cfg) -> None:
        self.usage: dict = {}

    def reset(self, system_prompt: str) -> None:
        type(self).system_prompts.append(system_prompt)

    def run_task_loop(self, task_prompt, ctx, max_turns=10, on_progress=None):
        from orcsy.tools import FinishSignal, dispatch_tool
        out = dispatch_tool(ctx, "list_dir", json.dumps({"path": "."}))
        assert not out.startswith("错误"), f"审查根不可读：{out}"
        raise FinishSignal({"action": "completed", "summary": "补审通过",
                            "files_changed": [], "notes": "", "issues": []})


class _BoomReviewLLM:
    """根不存在时不应启动模型循环。"""

    def __init__(self, cfg) -> None:
        raise AssertionError("审查根不存在时不应调用大模型")


def test_pending_review_root_and_env_guard() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="nested-review-"))
    try:
        parent, nested = _make_repo_with_gitlink(tmp)
        (parent / "AGENT.md").write_text("# guide\n", encoding="utf-8")
        (parent / "tasks").mkdir()
        task_path = parent / "tasks" / "P1-fix-quartz.md"
        task_path.write_text(
            "---\ntitle: 修复嵌套仓库任务\npriority: P1\nstatus: open\n"
            "review_pending: true\n---\n\n## 验收标准\n- 修复生效\n",
            encoding="utf-8")
        task = parse_task_file(task_path)
        (nested / "Program.cs").write_text("class A { int fixed; }\n", encoding="utf-8")

        project = ProjectConfig(name="caresy", path=parent)
        review_cfg = ReviewConfig(llm=LLMConfig(
            api_key="r", base_url="http://localhost:9", model="reviewer-x"))
        task_llm = LLMConfig(api_key="k", base_url="http://localhost:9",
                             model="worker-y")
        ex = TaskExecutor(project, task_llm, review_cfg=review_cfg,
                          review_llm=review_cfg.llm)
        assert ex.uses_isolated_worktree() is False
        assert ex.review_work_root(task) == parent, "工作区模式审查根应为主项目目录"

        # 提示词：环境故障止损（工具整体不可读时不要穷举路径、不要判代码问题）
        prompt = build_review_system_prompt(project, parent, "# guide")
        assert "Environment Failures" in prompt and "cannot_do" in prompt, prompt[:300]
        assert "WinError 267" in prompt and "nested repo" in prompt

        # 根不存在：快速失败为 error（保持待补审），不启动模型循环
        import orcsy.runtime.review as review_mod
        from orcsy.runtime.review import review_task
        old_cls = review_mod.LLMClient
        review_mod.LLMClient = _BoomReviewLLM
        try:
            missing = review_task(project, task, parent / ".worktree-arranger",
                                  "", "", "", review_cfg.llm)
        finally:
            review_mod.LLMClient = old_cls
        assert missing.verdict == "error", missing
        assert "不存在" in missing.error, missing.error
        assert missing.turns == 0

        # 补审扫描：gitlink 项目应走工作区审查（root=project.path），通过后归档
        from orcsy.agent import ProjectAgent
        review_mod.LLMClient = _ScriptedReviewLLM
        try:
            agent = ProjectAgent(project, task_llm, review_cfg=review_cfg,
                                 state_dir=tmp / "state")
            results = agent._rescan_pending_reviews()
        finally:
            review_mod.LLMClient = old_cls
        assert len(results) == 1 and results[0].outcome == "done", results
        result = results[0]
        assert result.review is not None and result.review.verdict == "pass"
        assert str(parent) in _ScriptedReviewLLM.system_prompts[-1], \
            "审查根提示词应是项目主目录"
        assert not (parent / ".worktree-arranger").exists()

        archived = parent / "tasks" / "done" / task_path.name
        assert archived.exists(), "工作区补审通过后应归档"
        assert parse_task_file(archived).review_pending is False
        print("ok: 嵌套仓库补审根 / 缺根快速失败 / 环境故障提示词")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    test_gitlink_detection_and_workspace_fallback()
    test_pending_review_root_and_env_guard()
    print("\n嵌套 Git 仓库兼容自检通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
