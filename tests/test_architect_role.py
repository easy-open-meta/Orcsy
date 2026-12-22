"""系统架构师（architect）内置角色、空项目检测、PM 冷启动规则与配置/Web API 测试。

运行：uv run python tests/test_architect_role.py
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

import yaml

from orcsy.config import (BUILT_IN_ROLES, VALID_AGENT_ROLES, ProjectConfig,
                          load_config, resolve_team_member, save_config)
from orcsy.executor import TaskExecutor
from orcsy.probe import project_source_state
from orcsy.prompts import build_role_prompt_extra
from orcsy.scheduler import Scheduler
from orcsy.task_model import parse_task_file
from orcsy.tools import ToolContext, dispatch_tool
from orcsy.web import AppState


def _write_task(tasks_dir: Path, stem: str, title: str, *,
                status: str = "open", priority: str = "P1",
                assignee: str = "", body: str = "Build an HR management system.") -> Path:
    tasks_dir.mkdir(parents=True, exist_ok=True)
    fm = ["---", f"title: {title}", f"priority: {priority}", f"status: {status}"]
    if assignee:
        fm.append(f"assignee: {assignee}")
    fm.append("---")
    p = tasks_dir / f"{stem}.md"
    p.write_text("\n".join(fm) + "\n\n" + body + "\n", encoding="utf-8")
    return p


def check_registration() -> None:
    assert "architect" in VALID_AGENT_ROLES
    info = BUILT_IN_ROLES["architect"]
    assert info["label"] == "系统架构师"
    assert info["icon"] == "architecture"
    assert info["description"]
    assert info["produces_code"] is True
    assert info["default_max_turns"] == 40
    assert info["default_prompt_template"], "architect 必须有内置职责模板"
    tools = info["default_tools"]
    assert tools.get("create_tasks") is False
    assert tools.get("reassign_task") is False
    assert tools.get("report_bug") is False
    # 架构师需要真实写骨架/跑测试，不能禁用写文件与命令工具
    assert tools.get("write_file") is not False
    assert tools.get("edit_file") is not False
    assert tools.get("run_command") is not False
    print("ok: architect 角色注册（元数据/模板/默认工具）")


def check_prompts() -> None:
    arch = build_role_prompt_extra("architect", "Architect", None)
    assert "System Architect" in arch
    assert "ARCHITECTURE.md" in arch and "AGENT.md" in arch
    assert "update_architecture" in arch
    assert "runnable" in arch.lower() and "example" in arch.lower()
    assert "test" in arch.lower() and "verify" in arch.lower()
    assert "finish(action=\"completed\"" in arch

    pm = build_role_prompt_extra(
        "pm", "PM",
        {"architect": {"name": "Architect", "role": "architect", "description": "scaffold"},
         "backend": {"name": "Backend", "role": "backend", "description": "api"}},
    )
    assert "architect" in pm
    assert "Project Source State" in pm
    assert "EMPTY" in pm and "EXISTING" in pm
    assert "depends_on_refs" in pm
    assert "role=architect" in pm
    # 中文/非 ASCII 不应出现在内置提示词中
    assert not any("\u4e00" <= ch <= "\u9fff" for ch in arch)
    assert not any("\u4e00" <= ch <= "\u9fff" for ch in pm)
    print("ok: architect / PM 提示词（空项目规则、架构子任务与依赖）")


def check_project_source_state() -> None:
    root = Path(tempfile.mkdtemp(prefix="arch-src-"))
    try:
        # 只有元数据/文档 -> 空项目
        (root / "tasks").mkdir()
        (root / "tasks" / "P1-hr.md").write_text("# task\n", encoding="utf-8")
        (root / "AGENT.md").write_text("# guide\n", encoding="utf-8")
        (root / "README.md").write_text("# readme\n", encoding="utf-8")
        (root / "ARCHITECTURE.md").write_text("# arch\n", encoding="utf-8")
        (root / ".git").mkdir()
        (root / ".gitignore").write_text("tasks/\n", encoding="utf-8")
        st = project_source_state(root)
        assert st["has_source"] is False, st
        # tasks 目录里的代码、node_modules 里的代码都不算项目源码
        (root / "tasks" / "helper.py").write_text("x = 1\n", encoding="utf-8")
        (root / "node_modules" / "pkg").mkdir(parents=True)
        (root / "node_modules" / "pkg" / "index.js").write_text("x\n", encoding="utf-8")
        assert project_source_state(root)["has_source"] is False
        # 加入源码文件 -> 有源码
        (root / "src").mkdir()
        (root / "src" / "main.py").write_text("print('hi')\n", encoding="utf-8")
        st = project_source_state(root)
        assert st["has_source"] is True
        assert any(p == "src/main.py" for p in st["source_files"]), st
        # 只有构建清单也视为有源码
        root2 = Path(tempfile.mkdtemp(prefix="arch-src2-"))
        try:
            (root2 / "package.json").write_text("{}\n", encoding="utf-8")
            st2 = project_source_state(root2)
            assert st2["has_source"] is True and "package.json" in st2["manifests"]
        finally:
            shutil.rmtree(root2, ignore_errors=True)
        print("ok: project_source_state（元数据/tasks/node_modules 忽略；源码/清单命中）")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def check_pm_task_prompt_source_state() -> None:
    root = Path(tempfile.mkdtemp(prefix="arch-prompt-"))
    try:
        tasks_dir = root / "tasks"
        tp = _write_task(tasks_dir, "P1-hr", "开发 HR 管理系统")
        task = parse_task_file(tp)
        (root / "AGENT.md").write_text("# Guide\n", encoding="utf-8")
        proj = ProjectConfig(name="hr", path=root, tasks_dir="tasks", guide_file="AGENT.md")
        ex = TaskExecutor.__new__(TaskExecutor)
        ex.project = proj
        ex.team_role = "pm"
        ex.is_git_repo = True
        ex.gitlinks = []
        prompt = ex._build_task_prompt(task, None)
        assert "## Project Source State" in prompt
        assert "EMPTY" in prompt and "architect" in prompt
        # 非 PM 不注入
        ex.team_role = "backend"
        assert "## Project Source State" not in ex._build_task_prompt(task, None)
        # 有源码后显示 EXISTING
        ex.team_role = "pm"
        (root / "app.py").write_text("print('app')\n", encoding="utf-8")
        prompt2 = ex._build_task_prompt(task, None)
        assert "EXISTING" in prompt2 and "app.py" in prompt2
        print("ok: PM 任务提示注入 Project Source State（EMPTY/EXISTING/非 PM 不注入）")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def check_create_tasks_architect() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="arch-create-"))
    try:
        td = tmp / "tasks"
        root_p = _write_task(td, "P1-hr", "开发 HR 管理系统", assignee="pm")
        root_t = parse_task_file(root_p)
        team_roles = {
            "pm": {"name": "PM", "role": "pm", "produces_code": False},
            "architect": {"name": "系统架构师", "role": "architect", "produces_code": True},
            "backend": {"name": "后端", "role": "backend", "produces_code": True},
            "frontend": {"name": "前端", "role": "frontend", "produces_code": True},
            "qa": {"name": "测试", "role": "qa", "produces_code": False},
        }
        ctx = ToolContext(root=tmp, current_task=root_t, team_roles=team_roles,
                          current_role="pm", max_split_depth=1)
        # 架构师 description 过短被拒
        r_bad = dispatch_tool(ctx, "create_tasks", {"tasks": [
            {"title": "搭架构", "assignee": "architect", "description": "搭一下"},
        ]})
        assert r_bad.startswith("错误") and "architect" in r_bad and "20" in r_bad, r_bad
        # 正常：架构子任务 + 依赖它的后端任务
        r_ok = dispatch_tool(ctx, "create_tasks", {"tasks": [
            {"title": "搭建 HR 系统架构与示例骨架", "assignee": "architect",
             "description": "完成 HR 管理系统的技术选型、ARCHITECTURE.md、可运行前后端骨架、一个员工档案示例功能与测试，并更新 AGENT.md 的运行/测试命令。"},
            {"title": "实现员工档案后端接口", "assignee": "backend", "depends_on_refs": [0],
             "description": "按架构契约实现员工档案 CRUD API 与单元测试。"},
        ]})
        assert "已创建 2 个子任务" in r_ok, r_ok
        t_arch = parse_task_file(td / "P1-搭建-HR-系统架构与示例骨架.md")
        t_be = parse_task_file(td / "P1-实现员工档案后端接口.md")
        assert t_arch.assignee == "architect"
        assert t_be.depends_on == ["P1-搭建-HR-系统架构与示例骨架"]
        print("ok: create_tasks 架构师 assignee/description 校验与 depends_on_refs")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_config_and_web() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="arch-cfg-"))
    try:
        proj_dir = tmp / "proj"
        proj_dir.mkdir()
        cfg_file = tmp / "config.yaml"
        raw = {
            "llm": {"provider": "openai", "api_key": "sk-test",
                    "base_url": "https://api.example.com/v1", "model": "m"},
            "agent_profiles": {
                "architect_default": {
                    "name": "系统架构师", "role": "architect",
                    "max_turns": 40, "produces_code": True,
                },
            },
            "projects": [{
                "name": "hr", "path": str(proj_dir),
                "team": {
                    "enabled": True,
                    "members": [
                        {"id": "pm", "role": "pm", "name": "PM"},
                        {"id": "architect", "profile": "architect_default", "role": "architect"},
                        {"id": "backend", "role": "backend", "name": "后端"},
                    ],
                },
            }],
        }
        cfg_file.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
        cfg = load_config(cfg_file, require_api_key=False)
        team = cfg.projects[0].team
        assert team and any(m.id == "architect" and m.role == "architect" for m in team.members)
        resolved = resolve_team_member(team.members[1], cfg.agent_profiles,
                                       cfg.llm, cfg.tools, cfg.projects[0])
        assert resolved["role"] == "architect"
        assert resolved["produces_code"] is True
        assert resolved["max_turns"] == 40
        # save → load 往返保留 architect 角色/预设
        save_config(cfg)
        cfg2 = load_config(cfg_file, require_api_key=False)
        assert cfg2.agent_profiles["architect_default"].role == "architect"
        assert any(m.role == "architect" for m in cfg2.projects[0].team.members)

        state = AppState(cfg2, Scheduler(cfg2))
        fs = state.full_state()
        assert "architect" in fs["built_in_roles"]
        assert fs["built_in_roles"]["architect"]["label"] == "系统架构师"
        assert fs["projects"][0]["team_members_effective"]
        eff = {m["id"]: m for m in fs["projects"][0]["team_members_effective"]}
        assert eff["architect"]["role"] == "architect" and eff["architect"]["produces_code"] is True
        print("ok: config 往返 / resolve_team_member / full_state 暴露 architect")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    check_registration()
    check_prompts()
    check_project_source_state()
    check_pm_task_prompt_source_state()
    check_create_tasks_architect()
    check_config_and_web()
    print("test_architect_role: all checks passed")


if __name__ == "__main__":
    main()
