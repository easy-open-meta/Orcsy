"""English-only prompt audit: built-in model-facing prompt templates must contain no CJK.

User-supplied task text/project docs are not part of this audit; we use ASCII dummy data.
Run: uv run python tests/test_prompt_english.py
"""

from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.config import ProjectConfig
from orcsy.executor import TaskExecutor
from orcsy.llm import _text_protocol_block
from orcsy.runtime.prompts import (
    build_review_prompt,
    build_review_system_prompt,
    build_role_prompt_extra,
    build_system_prompt,
)
from orcsy.runtime.subagent import _SUBAGENT_SYSTEM_PROMPT
from orcsy.tasks.model import parse_task_file
from orcsy.tools import TOOLS

_CJK = re.compile(r"[\u4e00-\u9fff]")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="prompt-en-"))
    proj = ProjectConfig(name="demo", path=tmp)
    task_path = tmp / "T1.md"
    task_path.write_text(
        "---\ntitle: Test task\npriority: P2\nstatus: open\n---\n\nDo the thing.\n",
        encoding="utf-8",
    )
    task = parse_task_file(task_path)
    ex = TaskExecutor.__new__(TaskExecutor)
    ex.project = proj
    ex.team_role = ""
    ex.is_git_repo = True
    ex.gitlinks = []
    ex.review_dispute_section = None

    prompts = {
        "system": build_system_prompt(
            proj, "# Guide\n- run tests", True, permission_mode="ask_on_change",
            architecture="# Arch\n- layer", notes="- note", long_term=True,
            nested_repos=["sub"], tools=frozenset(TOOLS.keys())),
        "review_system": build_review_system_prompt(proj, tmp, "# Guide"),
        "review_prompt": build_review_prompt(
            task, "done", "", "diff --git a/a b/a\n+ok",
            prior_issues=[{"disposition": "rejected", "file": "a", "message": "m"}],
            disputes=[{"issue_id": "1", "reason": "r"}]),
        "subagent_system": _SUBAGENT_SYSTEM_PROMPT,
        "text_protocol": _text_protocol_block("{}"),
        "task_prompt": TaskExecutor._build_task_prompt(ex, task, None),
        "harness_prompt": TaskExecutor._build_harness_prompt(ex, task, "# Guide"),
    }
    for role in ("pm", "architect", "backend", "frontend", "devops", "ui_critic", "security", "qa", "custom"):
        prompts[f"role_{role}"] = build_role_prompt_extra(
            role, "Dev", {"backend": {"name": "Backend", "role": "backend"}})

    for name, text in prompts.items():
        assert not _CJK.search(text), f"CJK found in prompt {name}"
    for name, (desc, schema, _fn) in TOOLS.items():
        assert not _CJK.search(desc or ""), f"CJK found in tool description {name}"
        assert not _CJK.search(str(schema)), f"CJK found in tool schema {name}"
    print("内置模型提示词与工具 schema 全英文 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
