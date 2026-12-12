"""项目群聊（#13）自检：聊天日志存储、标题抽取、@ 指派（0/1/多）、单兵守卫、
Web 接口。

运行：uv run python tests/test_project_chat.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)  # GBK 控制台打不出 ✅ 等字符
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy import project_chat as pc
from orcsy import task_comments as tc
from orcsy.config import AppConfig, LLMConfig, ProjectConfig, UpdateConfig
from orcsy.scheduler import Scheduler
from orcsy.task_model import append_progress, parse_task_file
from orcsy.web import AppState

LLM_CFG = LLMConfig(api_key="k", base_url="http://localhost:9", model="worker-x")


def _team_agent(tasks_dir: Path) -> SimpleNamespace:
    """小组模式的最小 Agent 形态：members/team_roles_meta/team_enabled/tasks_dir。"""
    members = {
        "pm": {"name": "项目经理 PM", "role": "pm"},
        "backend": {"name": "后端工程师", "role": "backend"},
        "frontend": {"name": "前端工程师", "role": "frontend"},
        "qa": {"name": "测试工程师", "role": "qa"},
    }
    meta = {mid: {"name": m["name"], "role": m["role"], "icon": "code"}
            for mid, m in members.items()}
    return SimpleNamespace(
        project=SimpleNamespace(name="p"),
        tasks_dir=tasks_dir,
        team_enabled=True,
        members=members,
        team_roles_meta=meta,
    )


def _single_agent(tasks_dir: Path) -> SimpleNamespace:
    """单兵模式：members 为空 → 唯一可 @ 候选是「项目 Agent」。"""
    return SimpleNamespace(
        project=SimpleNamespace(name="p"),
        tasks_dir=tasks_dir,
        team_enabled=False,
        members={},
        team_roles_meta={},
    )


def _author() -> dict:
    return {"type": "human", "id": "user", "name": "用户"}


def check_extract_title() -> None:
    assert pc.extract_title("帮我完成任务编辑框的高度优化。@Frontend") == "任务编辑框的高度优化"
    assert pc.extract_title("帮我完成任务编辑框的高度优化") == "任务编辑框的高度优化"
    assert pc.extract_title("请帮我做登录页") == "登录页"
    assert pc.extract_title("修复登录超时") == "修复登录超时"  # 保留正文动词
    assert pc.extract_title("完成登录功能！") == "登录功能"
    assert pc.extract_title("@Frontend") == "@Frontend"  # 去掉 mention 后为空 → 回退整句
    print("ok: 标题抽取（前缀剥离 / 保留动词 / 空回退）")


def check_resolve_assignee() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="pc-assign-"))
    try:
        team = _team_agent(tmp / "tasks")
        solo = _single_agent(tmp / "tasks")
        assert pc.resolve_assignee(team, []) == ""
        assert pc.resolve_assignee(team, ["frontend"]) == "frontend"
        assert pc.resolve_assignee(team, ["pm"]) == "pm"
        assert pc.resolve_assignee(team, ["frontend", "backend"]) == ""  # 多 @ 不指派单一
        assert pc.resolve_assignee(solo, ["agent"]) == ""  # 单兵守卫：恒空串
        assert pc.resolve_assignee(solo, []) == ""
        print("ok: @ 指派解析（0/1/多 + 单兵守卫）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_chat_storage() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="pc-store-"))
    try:
        tasks_dir = tmp / "tasks"
        assert pc.read_chat(tasks_dir) == []
        a = pc.append_chat(tasks_dir, "p", author=_author(), body="第一条")
        b = pc.append_chat(tasks_dir, "p", author=_author(), body="第二条",
                           mentions=["frontend"], kind="message")
        recs = pc.read_chat(tasks_dir)
        assert [r["body"] for r in recs] == ["第一条", "第二条"]
        assert a["id"] != b["id"] and recs[1]["mentions"] == ["frontend"]
        assert pc.chat_file(tasks_dir).name == "project.jsonl"
        assert pc.chat_file(tasks_dir).parent.name == ".chat"
        s = pc.chat_summary(tasks_dir)
        assert s["count"] == 2 and s["last_body"] == "第二条"
        # 损坏行跳过
        with open(pc.chat_file(tasks_dir), "a", encoding="utf-8") as f:
            f.write("{not json}\n")
        assert len(pc.read_chat(tasks_dir)) == 2
        pc.delete_chat(tasks_dir)
        assert pc.read_chat(tasks_dir) == []
        print("ok: 聊天日志存储 / 摘要 / 损坏行容忍 / 删除")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_post_message_team() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="pc-team-"))
    try:
        tasks_dir = tmp / "tasks"
        tasks_dir.mkdir(parents=True)
        agents = {"p": _team_agent(tasks_dir)}

        # 单 @ → 定向指派
        r = pc.post_message(agents, "p", "帮我完成任务编辑框的高度优化。@frontend", _author())
        assert r["assignee"] == "frontend" and r["title"] == "任务编辑框的高度优化"
        t = parse_task_file(tasks_dir / f"{r['id']}.md")
        assert t.assignee == "frontend" and t.status == "open"

        # 不 @ → 无指派（走 PM）
        r = pc.post_message(agents, "p", "帮我完成任务编辑框的高度优化", _author())
        assert r["assignee"] == "" and r["mentions"] == []
        assert parse_task_file(tasks_dir / f"{r['id']}.md").assignee == ""

        # @PM → 指派给 pm（PM 拆单）
        r = pc.post_message(agents, "p", "帮我完成任务编辑框的高度优化。@PM", _author())
        assert r["assignee"] == "pm"

        # 多 @ → 无单一指派 + 逐成员建议桥接（评论落入该任务评论线程）
        r = pc.post_message(agents, "p", "帮我做登录页。@frontend @backend", _author())
        assert r["assignee"] == "" and r["mentions"] == ["frontend", "backend"]
        assert parse_task_file(tasks_dir / f"{r['id']}.md").assignee == ""
        comments = tc.read_comments(tasks_dir, r["id"])
        assert [c["mentions"] for c in comments] == [["frontend", "backend"]]

        # 聊天日志：人类消息 + 系统确认（4 次派单 × 2）
        recs = pc.read_chat(tasks_dir)
        assert len(recs) == 8
        assert recs[0]["kind"] == "message" and recs[1]["kind"] == "task_created"
        assert recs[1]["task_id"] == recs[0]["task_id"] == "" or recs[1]["task_id"]
        print("ok: 群聊建任务（单 @ 指派 / 无 @ / @PM / 多 @ 建议桥接）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_post_message_errors() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="pc-err-"))
    try:
        tasks_dir = tmp / "tasks"
        tasks_dir.mkdir(parents=True)
        agents = {"p": _team_agent(tasks_dir)}

        for bad, needle in (
            ({"project": "nope", "body": "hi"}, "未知项目"),
            ({"project": "p", "body": "   "}, "不能为空"),
            ({"project": "p", "body": "x" * (tc.MAX_BODY_CHARS + 1)}, "过长"),
            ({"project": "p", "body": "@nobody 在吗"}, "未知的被 @ 成员"),
        ):
            try:
                pc.post_message(agents, bad["project"], bad["body"], _author())
                raise AssertionError(f"{needle} 应报错")
            except ValueError as e:
                assert needle in str(e), (needle, e)

        # 未知成员整条拒绝：不落任务、不落聊天
        assert list(tasks_dir.glob("*.md")) == []
        assert pc.read_chat(tasks_dir) == []
        print("ok: 校验（未知项目 / 空 / 过长 / 未知成员不落盘）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_post_message_single_agent() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="pc-solo-"))
    try:
        tasks_dir = tmp / "tasks"
        tasks_dir.mkdir(parents=True)
        agents = {"p": _single_agent(tasks_dir)}
        # 单兵：唯一候选是 @agent，但 assignee 必须落空串（否则单兵路由跳过）
        r = pc.post_message(agents, "p", "帮我做登录页。@agent", _author())
        assert r["assignee"] == "" and r["mentions"] == ["agent"]
        assert parse_task_file(tasks_dir / f"{r['id']}.md").assignee == ""
        print("ok: 单兵模式 @agent → assignee 落空串")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_web_api() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="pc-web-"))
    try:
        proj = ProjectConfig(name="p", path=tmp / "proj")
        (proj.path / "tasks").mkdir(parents=True)
        cfg = AppConfig(llm=LLM_CFG, projects=[proj], source_path=tmp / "config.yaml",
                        update=UpdateConfig(auto_check=False))
        cfg.task_comments.enabled = False  # 关 @Agent 运行，避免真实运行器连模型
        state = AppState(cfg, Scheduler(cfg), log_path=str(tmp / "orcsy.log"))
        # 用小组形态的替身覆盖 agents，专测接口契约
        state.agents = {"p": _team_agent(proj.path / "tasks")}

        r = state.project_chat_send({"project": "p", "body": "帮我做登录页。@frontend"},
                                    actor="user")
        assert r["ok"] and r["assignee"] == "frontend"

        listing = state.project_chat({"project": "p"})
        assert [m["body"] for m in listing["messages"]] == \
            ["帮我做登录页。@frontend", listing["messages"][1]["body"]]
        assert listing["messages"][1]["kind"] == "task_created"
        assert {m["id"] for m in listing["members"]} == {"pm", "backend", "frontend", "qa"}
        assert listing["last"]["count"] == 2

        # 未知项目 / 空消息走 ValueError（do_POST 会转 400）
        for call, needle in (
            (lambda: state.project_chat({"project": "nope"}), "未知项目"),
            (lambda: state.project_chat_send({"project": "p", "body": "  "}), "不能为空"),
        ):
            try:
                call()
                raise AssertionError(f"{needle} 应报错")
            except ValueError as e:
                assert needle in str(e), (needle, e)
        print("ok: 群聊 Web 接口（消息列表 / 成员 / 发消息建任务）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_progress_query() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="pc-prog-"))
    try:
        tasks_dir = tmp / "tasks"
        tasks_dir.mkdir(parents=True)
        # frontend 一个 in_progress 任务，带进度节
        p1 = tasks_dir / "P1-f.md"
        p1.write_text("---\ntitle: 优化登录页\npriority: P1\nstatus: in_progress\n"
                      "assignee: frontend\n---\n\n正文\n", encoding="utf-8")
        append_progress(p1, "完成页面布局")
        append_progress(p1, "正在联调接口")
        # backend 一个 open 任务，无进度
        (tasks_dir / "P2-b.md").write_text(
            "---\ntitle: 修复接口\npriority: P2\nstatus: open\nassignee: backend\n---\n\n正文\n",
            encoding="utf-8")
        agents = {"p": _team_agent(tasks_dir)}

        # 单成员进度
        r = pc.post_message(agents, "p", "/进度 @frontend", _author())
        assert r["kind"] == "progress" and r["mentions"] == ["frontend"]
        body = r["message"]["body"]
        assert "@frontend" in body and "P1-f" in body and "优化登录页" in body
        assert "正在联调接口" in body  # 最近进度（时间戳已去）
        # 查进度不建任务
        assert not (tasks_dir / "P2-frontend.md").exists()

        # 多成员 / 无进行中任务的成员
        r = pc.post_message(agents, "p", "/进度 @frontend @backend", _author())
        assert "P1-f" in r["message"]["body"] and "P2-b" in r["message"]["body"]
        r = pc.post_message(agents, "p", "/进度 @qa", _author())
        assert "当前没有进行中的任务" in r["message"]["body"]

        # 校验：缺 @ / 未知成员
        for bad, needle in (("/进度", "请 @"), ("/进度 @nobody", "未知的被 @ 成员")):
            try:
                pc.post_message(agents, "p", bad, _author())
                raise AssertionError(f"{needle} 应报错")
            except ValueError as e:
                assert needle in str(e), (needle, e)

        # 命令边界：/进度条 不是 /进度 命令，走建任务
        r = pc.post_message(agents, "p", "/进度条样式优化", _author())
        assert r.get("kind") is None and r.get("id"), "「/进度条」应走建任务路径"
        print("ok: /进度 查进度（成员进度 / 多成员 / 空 / 校验 / 命令边界）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_split_chat_feedback() -> None:
    """PM 拆分 / 直接指派后，结果逐条回显到项目群聊。"""
    tmp = Path(tempfile.mkdtemp(prefix="pc-split-"))
    try:
        from orcsy.tools import ToolContext, dispatch_tool

        tasks_dir = tmp / "tasks"
        tasks_dir.mkdir(parents=True)
        p = tasks_dir / "P0-根需求.md"
        p.write_text("---\ntitle: 根需求\npriority: P0\nstatus: open\n---\n\n把整个系统做出来。\n",
                     encoding="utf-8")
        task = parse_task_file(p)
        team_roles = {
            "pm": {"name": "项目经理 PM", "role": "pm"},
            "backend": {"name": "后端工程师", "role": "backend"},
            "frontend": {"name": "前端工程师", "role": "frontend"},
        }

        # 拆分：子任务逐条回显
        ctx = ToolContext(root=tmp, current_task=task, team_roles=team_roles,
                          current_role="pm", project_name="p", produces_code=False)
        dispatch_tool(ctx, "create_tasks", {"tasks": [
            {"title": "后端接口", "assignee": "backend"},
            {"title": "前端页面", "assignee": "frontend"},
        ]})
        recs = pc.read_chat(tasks_dir)
        assert len(recs) == 1, recs
        body = recs[0]["body"]
        assert "拆分为 2 个子任务" in body and "后端接口" in body and "前端页面" in body, body
        assert "（@backend）" in body and "（@frontend）" in body, body
        assert recs[0]["author"]["type"] == "agent"
        assert recs[0]["author"]["name"] == "项目经理 PM"

        # 直接指派：回显一条
        p2 = tasks_dir / "P0-小任务.md"
        p2.write_text("---\ntitle: 小任务\npriority: P0\nstatus: open\n---\n\n修一个 bug。\n",
                      encoding="utf-8")
        ctx2 = ToolContext(root=tmp, current_task=parse_task_file(p2), team_roles=team_roles,
                           current_role="pm", project_name="p", produces_code=False)
        dispatch_tool(ctx2, "reassign_task", {"assignee": "backend", "note": "单任务直接指派"})
        recs2 = pc.read_chat(tasks_dir)
        assert len(recs2) == 2, recs2
        assert "直接指派给 @backend" in recs2[1]["body"] and recs2[1]["mentions"] == ["backend"]
        print("ok: 拆分/指派结果回写项目群聊")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    check_extract_title()
    check_resolve_assignee()
    check_chat_storage()
    check_post_message_team()
    check_post_message_errors()
    check_post_message_single_agent()
    check_progress_query()
    check_split_chat_feedback()
    check_web_api()
    print("全部通过 ✅")


if __name__ == "__main__":
    main()
