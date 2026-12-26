"""原始需求透传、QA 子任务守卫、PM/架构师提示词与 Runner 依赖环境测试。

运行：uv run python tests/test_requirement_handoff.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.config import BUILT_IN_ROLES, ProjectConfig
from orcsy.executor import TaskExecutor
from orcsy.runtime.prompts import build_review_prompt, build_role_prompt_extra
from orcsy.runtime.tool_specs import DEFAULT_OFF_TOOLS, TOOL_CATEGORIES
from orcsy.tasks.comments import read_comments
from orcsy.tasks.model import extract_original_requirement, parse_task_file, task_original_requirement
from orcsy.tools import TOOLS, ToolContext, dispatch_tool
from orcsy.tools.cmd import _runner_command_env


def _write_task(tasks_dir: Path, stem: str, title: str, *,
                status: str = "open", assignee: str = "", parent_id: str = "",
                body: str = "") -> Path:
    tasks_dir.mkdir(parents=True, exist_ok=True)
    fm = ["---", f"title: {title}", "priority: P1", f"status: {status}"]
    if assignee:
        fm.append(f"assignee: {assignee}")
    if parent_id:
        fm.append(f"parent_id: {parent_id}")
    fm.append("---")
    p = tasks_dir / f"{stem}.md"
    p.write_text("\n".join(fm) + "\n\n" + body + "\n", encoding="utf-8")
    return p


def check_original_requirement_extraction() -> None:
    raw = (
        "开发 HR 管理系统，优先 Python 标准库，避免联网安装；最后必须有 QA 验证。\n\n"
        "## 执行进度\n- 2026-12-22 开始执行\n"
        "\n## 审查结果\n通过\n"
        "\n## 安全审查结果\n通过\n"
        "\n## 风险审批\n已批准\n"
        "\n<!-- orcsy:agent-result:start -->\n结果\n<!-- orcsy:agent-result:end -->\n"
    )
    got = extract_original_requirement(raw)
    assert got == "开发 HR 管理系统，优先 Python 标准库，避免联网安装；最后必须有 QA 验证。", repr(got)
    assert extract_original_requirement("") == ""
    assert extract_original_requirement(None) == ""  # type: ignore[arg-type]
    print("ok: extract_original_requirement 剥离运行期追加段")


def check_original_requirement_hierarchy() -> None:
    root = Path(tempfile.mkdtemp(prefix="req-hier-"))
    try:
        td = root / "tasks"
        req = "开发一个最小 HR 系统；优先 Python 标准库，避免联网安装；必须包含 QA 验证。"
        root_body = req + "\n\n## 执行进度\n- 第1轮 list_dir\n"
        root_p = _write_task(td, "P1-hr", "开发 HR 系统", assignee="pm", body=root_body)
        child_p = _write_task(td, "P1-arch", "架构骨架", assignee="architect",
                              parent_id="P1-hr", body="Setup scaffold.")
        grand_p = _write_task(td, "P1-api", "实现 API", assignee="backend",
                              parent_id="P1-arch", body="Implement API.")
        root_t = parse_task_file(root_p)
        child_t = parse_task_file(child_p)
        grand_t = parse_task_file(grand_p)
        assert task_original_requirement(root_t) == ""
        assert task_original_requirement(child_t) == req
        assert task_original_requirement(grand_t) == req
        # 根任务归档到 done/ 后仍能沿父链解析
        done = td / "done"
        done.mkdir(exist_ok=True)
        shutil.move(str(root_p), str(done / root_p.name))
        assert task_original_requirement(child_t) == req
        assert task_original_requirement(grand_t) == req
        print("ok: task_original_requirement 沿父链追溯根任务并在归档后可用")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def check_executor_and_review_prompt_injection() -> None:
    root = Path(tempfile.mkdtemp(prefix="req-prompt-"))
    try:
        td = root / "tasks"
        req = (
            "从零开发 HR 员工管理系统。优先使用 Python 标准库，避免依赖需要联网安装的第三方包；"
            "最后必须由 QA 运行完整 pytest 验证。"
        )
        root_p = _write_task(td, "P1-hr", "开发 HR 系统", assignee="pm",
                             body=req + "\n\n## 执行进度\n- 已拆分\n")
        child_p = _write_task(td, "P1-arch", "架构与骨架", assignee="architect",
                              parent_id="P1-hr", body="Use FastAPI to build a scaffold.")
        child_t = parse_task_file(child_p)
        (root / "AGENT.md").write_text("# Guide\n", encoding="utf-8")
        proj = ProjectConfig(name="hr", path=root, tasks_dir="tasks", guide_file="AGENT.md")
        ex = TaskExecutor.__new__(TaskExecutor)
        ex.project = proj
        ex.team_role = "architect"
        ex.is_git_repo = True
        ex.gitlinks = []
        child_prompt = ex._build_task_prompt(child_t, None)
        assert "## Original User Requirement (authoritative)" in child_prompt
        assert "优先使用 Python 标准库" in child_prompt
        assert "the original requirement wins" in child_prompt
        # 即使子任务描述被 PM 改写为 FastAPI，原始需求仍原样出现
        assert "Use FastAPI to build a scaffold." in child_prompt
        # 根任务不重复注入
        ex.team_role = "pm"
        root_prompt = ex._build_task_prompt(parse_task_file(root_p), None)
        assert "## Original User Requirement (authoritative)" not in root_prompt

        review_with = build_review_prompt(
            child_t, "done", "", "diff --git a/x b/x", original_requirement=req)
        assert "## Original User Requirement (authoritative)" in review_with
        assert "优先使用 Python 标准库" in review_with
        assert "Flag substantive omissions" in review_with
        review_without = build_review_prompt(child_t, "done", "", "diff")
        assert "## Original User Requirement (authoritative)" not in review_without
        assert "Flag substantive omissions" not in review_without
        print("ok: 子任务执行提示与审查提示均透传原始用户需求")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def check_prompt_hardening() -> None:
    team_roles = {
        "architect": {"name": "Architect", "role": "architect", "description": "scaffold"},
        "backend": {"name": "Backend", "role": "backend", "description": "api"},
        "qa": {"name": "QA", "role": "qa", "description": "verify"},
    }
    pm = build_role_prompt_extra("pm", "PM", team_roles)
    assert "Preserve user constraints" in pm
    assert "verbatim" in pm
    assert "QA/verification subtask" in pm
    assert "skip_qa_reason" in pm
    ar = build_role_prompt_extra("architect", "Architect", None)
    for needle in (
        "prefer the standard library",
        "already available in the runtime",
        "absolute interpreter paths",
        "requirements.txt",
        "python -m pytest",
        "PROJECT_NOTES.md",
        "finish(action=\"blocked\")",
        "Evaluate fixed requirements first",
        "Human approval needed",
        "post_task_comment",
        "task comments and requeue",
    ):
        assert needle in ar, f"architect prompt missing: {needle}"
    assert "Preserve user constraints" in BUILT_IN_ROLES["pm"]["default_prompt_template"]
    assert "skip_qa_reason" in BUILT_IN_ROLES["pm"]["default_prompt_template"]
    assert "Dependency & environment discipline" in BUILT_IN_ROLES["architect"]["default_prompt_template"]
    assert "extra third-party installs" in BUILT_IN_ROLES["architect"]["default_prompt_template"]
    assert "Evaluate fixed requirements first" in BUILT_IN_ROLES["architect"]["default_prompt_template"]
    assert "Human approval needed" in BUILT_IN_ROLES["architect"]["default_prompt_template"]
    assert "post_task_comment" in BUILT_IN_ROLES["architect"]["default_prompt_template"]
    print("ok: PM/架构师内置提示词与角色模板已强化约束继承、QA 与依赖纪律")


def _run_split_case(body: str, tasks: list[dict], *, team_roles: dict,
                    extra_args: dict | None = None) -> tuple[str, Path, tempfile.TemporaryDirectory]:
    tmp = tempfile.TemporaryDirectory(prefix="qa-guard-")
    root = Path(tmp.name)
    td = root / "tasks"
    p = _write_task(td, "P1-req", "原始需求", assignee="pm", body=body)
    task = parse_task_file(p)
    ctx = ToolContext(root=root, current_task=task, team_roles=team_roles,
                      current_role="pm", max_split_depth=1)
    args = {"tasks": tasks}
    if extra_args:
        args.update(extra_args)
    res = dispatch_tool(ctx, "create_tasks", args)
    return res, td, tmp


def check_qa_guard() -> None:
    team_roles = {
        "pm": {"name": "PM", "role": "pm", "produces_code": False},
        "backend": {"name": "Backend", "role": "backend", "produces_code": True},
        "qa": {"name": "QA", "role": "qa", "produces_code": False},
    }
    backend_task = {"title": "实现登录接口", "assignee": "backend",
                    "description": "实现登录接口。"}
    qa_task = {"title": "QA 验证登录接口", "assignee": "qa", "depends_on_refs": [0],
               "description": "运行完整 pytest 验证登录接口并记录结果。"}

    # 1) 原始需求要求 QA，但拆分漏掉 QA → 拦截且不落盘
    res, td, tmp = _run_split_case(
        "开发系统并完成 QA 测试验证。", [dict(backend_task)], team_roles=team_roles)
    try:
        assert res.startswith("错误") and "QA" in res and "skip_qa_reason" in res, res
        assert sorted(p.name for p in td.glob("*.md")) == ["P1-req.md"]
    finally:
        tmp.cleanup()

    # 2) 带 QA 子任务 → 通过
    res, td, tmp = _run_split_case(
        "开发系统并完成 QA 测试验证。", [dict(backend_task), dict(qa_task)], team_roles=team_roles)
    try:
        assert "已创建 2 个子任务" in res, res
        qa_t = parse_task_file(td / "P1-QA-验证登录接口.md")
        assert qa_t.assignee == "qa"
        assert qa_t.depends_on == ["P1-实现登录接口"]
    finally:
        tmp.cleanup()

    # 3) skip_qa_reason 显式豁免 → 通过
    res, _td, tmp = _run_split_case(
        "开发系统并完成 QA 测试验证。", [dict(backend_task)], team_roles=team_roles,
        extra_args={"skip_qa_reason": "Single backend fix; existing tests already cover it."})
    try:
        assert "已创建 1 个子任务" in res, res
    finally:
        tmp.cleanup()

    # 4) 名册没有 QA 角色 → 不触发守卫
    no_qa_roles = {"pm": team_roles["pm"], "backend": team_roles["backend"]}
    res, _td, tmp = _run_split_case(
        "开发系统并完成 QA 测试验证。", [dict(backend_task)], team_roles=no_qa_roles)
    try:
        assert "已创建 1 个子任务" in res, res
    finally:
        tmp.cleanup()

    # 5) 原始需求没有 QA 意图 → 不触发守卫
    res, _td, tmp = _run_split_case("实现登录接口并更新文档。", [dict(backend_task)], team_roles=team_roles)
    try:
        assert "已创建 1 个子任务" in res, res
    finally:
        tmp.cleanup()

    # 6) 已有 open 的 QA 任务 → 不重复要求
    tmp = tempfile.TemporaryDirectory(prefix="qa-guard-existing-")
    try:
        root = Path(tmp.name)
        td = root / "tasks"
        p = _write_task(td, "P1-req", "原始需求", assignee="pm", body="开发系统并完成 QA 测试验证。")
        _write_task(td, "P1-qa-existing", "已有 QA 任务", assignee="qa", body="验证现有功能。")
        ctx = ToolContext(root=root, current_task=parse_task_file(p), team_roles=team_roles,
                          current_role="pm", max_split_depth=1)
        res = dispatch_tool(ctx, "create_tasks", {"tasks": [dict(backend_task)]})
        assert "已创建 1 个子任务" in res, res
    finally:
        tmp.cleanup()
    print("ok: create_tasks QA 意图守卫（拦截/QA 任务通过/豁免/无 QA 角色/无 QA 需求/已有 QA 任务）")


def check_agent_comment_tool() -> None:
    assert "post_task_comment" in TOOLS
    assert "post_task_comment" not in DEFAULT_OFF_TOOLS
    assert any("post_task_comment" in c["tools"] for c in TOOL_CATEGORIES if c["key"] == "task_collab")
    desc, schema, _ = TOOLS["post_task_comment"]
    assert "body" in schema["properties"] and schema["required"] == ["body"]
    assert not any("\u4e00" <= ch <= "\u9fff" for ch in desc)
    tmp = tempfile.TemporaryDirectory(prefix="agent-comment-")
    try:
        root = Path(tmp.name)
        td = root / "tasks"
        task_path = _write_task(td, "P1-comment", "任务评论", assignee="architect", body="需求正文")
        task = parse_task_file(task_path)
        team_roles = {"architect": {"name": "Architect", "role": "architect"}}
        ctx = ToolContext(root=root, current_task=task, team_roles=team_roles,
                          current_role="architect", project_name="demo")
        res = dispatch_tool(ctx, "post_task_comment", {
            "body": "Human approval needed: fixed stdlib-only constraint conflicts with Flask choice. Options: stdlib server (recommended) or allow Flask.",
        })
        assert "Comment posted" in res and "P1-comment" in res, res
        comments = read_comments(td, task.id)
        assert len(comments) == 1, comments
        rec = comments[0]
        assert rec["kind"] == "comment"
        assert rec["author"] == {"type": "agent", "id": "architect", "name": "Architect"}
        assert rec["body"].startswith("Human approval needed:")
        assert rec["mentions"] == []
        # 评论不改变任务状态
        assert parse_task_file(task_path).status == "open"

        # 空正文 / 超长正文 / 无任务 / 已终态任务均拒绝
        assert dispatch_tool(ctx, "post_task_comment", {"body": "   "}).startswith("Error:")
        assert dispatch_tool(ctx, "post_task_comment", {"body": "x" * 4001}).startswith("Error:")
        no_task = ToolContext(root=root, project_name="demo")
        assert dispatch_tool(no_task, "post_task_comment", {"body": "hi"}).startswith("Error:")
        done_path = _write_task(td, "P1-done", "已完成", status="done", body="已完成")
        done_ctx = ToolContext(root=root, current_task=parse_task_file(done_path),
                               team_roles=team_roles, current_role="architect", project_name="demo")
        assert dispatch_tool(done_ctx, "post_task_comment", {"body": "late"}).startswith("Error:")
        assert len(read_comments(td, "P1-done")) == 0
        print("ok: post_task_comment Agent 评论工具（写入评论区/作者/不改变状态/参数守卫）")
    finally:
        tmp.cleanup()


def check_runner_command_env() -> None:
    keys = ("ORCSY_RUNNER_PYDEPS", "ORCSY_RUNNER_OS")
    saved = {k: os.environ.get(k) for k in keys}
    try:
        os.environ["ORCSY_RUNNER_PYDEPS"] = "/opt/orcsy/pydeps"
        os.environ["ORCSY_RUNNER_OS"] = "linux"
        ctx = ToolContext(root=Path("."), extra_env={"PYTHONPATH": "/custom/lib"})
        env = _runner_command_env(ctx)
        assert env["PIP_TARGET"] == "/opt/orcsy/pydeps"
        assert env["PIP_BREAK_SYSTEM_PACKAGES"] == "1"
        assert env["PYTHONPATH"] == "/opt/orcsy/pydeps:/custom/lib"
        ctx2 = ToolContext(root=Path("."), extra_env={})
        assert _runner_command_env(ctx2)["PYTHONPATH"] == "/opt/orcsy/pydeps"
        # 未配置时保持原 extra_env（不凭空注入）
        os.environ.pop("ORCSY_RUNNER_PYDEPS", None)
        assert _runner_command_env(ctx) == {"PYTHONPATH": "/custom/lib"}
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    print("ok: Runner 子命令环境注入 PIP_TARGET/PYTHONPATH/break-system-packages")


def main() -> None:
    check_original_requirement_extraction()
    check_original_requirement_hierarchy()
    check_executor_and_review_prompt_injection()
    check_prompt_hardening()
    check_qa_guard()
    check_agent_comment_tool()
    check_runner_command_env()
    print("test_requirement_handoff: all checks passed")


if __name__ == "__main__":
    main()
