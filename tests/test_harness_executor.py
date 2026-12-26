"""Harness M1 执行器集成自检：外部 CLI 改工作区 → Orcsy 提交/落地/证据。

运行：uv run python tests/test_harness_executor.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.config import LLMConfig, ProjectConfig, ReviewConfig
from orcsy.executor import TaskExecutor
from orcsy.git.ops import Git
from orcsy.integrations.harness import HarnessSpec
from orcsy.tasks.model import parse_task_file

FAKE = r'''
import json
from pathlib import Path
print(json.dumps({"type": "progress", "message": "coding"}), flush=True)
Path("app.py").write_text(
    "def greet(name):\n    return 'Hi ' + (name or 'there')\n",
    encoding="utf-8")
print(json.dumps({"type": "result", "status": "completed",
                  "summary": "外部 Harness 修复完成",
                  "usage": {"prompt_tokens": 12, "completion_tokens": 4}}),
      flush=True)
'''


def make_project(tmp: Path) -> ProjectConfig:
    root = tmp / "app"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        '[project]\nname="app"\ndependencies=[]\n', encoding="utf-8")
    (root / "app.py").write_text(
        "def greet(name):\n    return 'Hi ' + name\n", encoding="utf-8")
    (root / "tasks").mkdir()
    (root / "AGENT.md").write_text("## 项目指引\n", encoding="utf-8")
    git = Git(root)
    git.init()
    git.run("add", ".")
    git.run("commit", "-m", "init")
    return ProjectConfig(name="app", path=root, tasks_dir="tasks",
                         guide_file="AGENT.md", runner="external",
                         harness="fake")


def make_task(proj: ProjectConfig) -> object:
    path = proj.path / "tasks" / "P1-harness.md"
    path.write_text(
        "---\ntitle: 修复 greet\npriority: P1\nstatus: open\n---\n\n"
        "## 验收标准\n- [ ] 名字为空时返回问候语\n", encoding="utf-8")
    return parse_task_file(path)


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        script = tmp / "fake_harness.py"
        script.write_text(FAKE, encoding="utf-8")
        proj = make_project(tmp)
        task = make_task(proj)
        llm = LLMConfig(api_key="f", base_url="http://localhost:9", model="fake")
        spec = HarnessSpec(executable=sys.executable, args=[str(script)],
                           reports_usage=True, model_identity="fake-model")
        ex = TaskExecutor(
            proj, llm,
            review_cfg=ReviewConfig(enabled=False), review_llm=None,
            worktree_isolation=True, per_task_worktree=True,
            runner="external", harness_spec=spec, harness_id="fake")
        assert ex.runner_key().startswith("external:fake:")

        result = ex.run_task(task, guide_content="## 项目指引\n")
        assert result.outcome == "done", (result.outcome, result.notes)
        assert result.evidence["harness"]["status"] == "completed", result.evidence
        assert "[完成证据]" in result.notes and "外部 Harness completed" in result.notes
        body = (proj.path / "app.py").read_text(encoding="utf-8")
        assert "name or 'there'" in body, body
        assert result.wip_commit, "应产生 WIP 提交"
    print("Harness M1：外部 CLI → 工作区改动 → 提交/落地 → 完成证据 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
