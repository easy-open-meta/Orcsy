"""任务评论区（#11）自检：sidecar 存储与归档迁移、@ 解析、@Agent 只读运行、
幂等去重、每日上限、Web 接口。

运行：uv run python tests/test_task_comments.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)  # GBK 控制台打不出 ✅ 等字符
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

import orcsy.tasks.comments as tc
from orcsy.config import AppConfig, LLMConfig, ProjectConfig, TaskCommentsConfig, UpdateConfig
from orcsy.llm import TaskStopped
from orcsy.runlog import get_run_store
from orcsy.runtime.scheduler import Scheduler
from orcsy.tools import FinishSignal, dispatch_tool
from orcsy.web import AppState

LLM_CFG = LLMConfig(api_key="k", base_url="http://localhost:9", model="worker-x")


def _task(tasks_dir: Path, task_id: str, *, body: str = "任务正文\n") -> Path:
    tasks_dir.mkdir(parents=True, exist_ok=True)
    p = tasks_dir / f"{task_id}.md"
    p.write_text(f"---\ntitle: {task_id}\npriority: P2\nstatus: open\n---\n\n{body}",
                 encoding="utf-8")
    return p


def _wait_for(pred, timeout: float = 15.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return pred()


class FakeExec:
    is_git_repo = False
    llm = SimpleNamespace(cfg=LLM_CFG)


class FakeAgent:
    """运行器所需的最小 Agent 形态：项目、任务目录、小组成员与模型配置。"""

    def __init__(self, project: ProjectConfig) -> None:
        self.project = project
        self.members = {
            "backend": {"name": "后端工程师", "role": "backend", "llm": LLM_CFG,
                        "extra_prompt": "", "allow_test_scripts": False},
            "qa": {"name": "测试工程师", "role": "qa", "llm": LLM_CFG,
                   "extra_prompt": "", "allow_test_scripts": False},
        }
        self.team_roles_meta = {
            mid: {"name": m["name"], "role": m["role"], "icon": "code"}
            for mid, m in self.members.items()
        }
        self.executor = FakeExec()
        self.skills_base = None

    @property
    def tasks_dir(self) -> Path:
        return self.project.path / self.project.tasks_dir

    def _load_skills(self):
        return []


class FakeLLM:
    """替身：先尝试一次写文件（证明只读），再 finish 给出意见。"""

    calls: list[dict] = []

    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.event_sink = None
        self.budget = None
        self.usage = {"turns": 0, "prompt_tokens": 0, "completion_tokens": 0}

    def reset(self, system_prompt: str) -> None:
        self.system_prompt = system_prompt

    def run_task_loop(self, task_prompt, ctx, max_turns=40, on_progress=None):
        write = dispatch_tool(ctx, "write_file", json.dumps(
            {"path": "evil.txt", "content": "pwned"}))
        cmd = dispatch_tool(ctx, "run_command", json.dumps({"command": "echo hi"}))
        FakeLLM.calls.append({
            "tools": sorted(ctx.enabled_tools or []),
            "write": write, "cmd": cmd,
            "system": self.system_prompt, "prompt": task_prompt,
            "max_turns": max_turns,
        })
        self.usage = {"turns": 2, "prompt_tokens": 120, "completion_tokens": 60}
        raise FinishSignal({"action": "completed", "summary": "结论一句话",
                            "notes": "详细意见正文"})


def check_storage_and_archive() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="tc-store-"))
    try:
        tasks_dir = tmp / "tasks"
        _task(tasks_dir, "P1-a")
        assert tc.read_comments(tasks_dir, "P1-a") == []
        assert tc.comment_summary(tasks_dir, "P1-a") == {"count": 0, "last_at": ""}
        a = tc.append_comment(tasks_dir, "P1-a", author={"type": "human", "id": "user"},
                              body="第一条", mentions=["backend"])
        b = tc.append_comment(tasks_dir, "P1-a", author={"type": "agent", "id": "backend"},
                              body="回复", reply_to=a["id"], mention_of="backend",
                              **{"decision": "x"})
        assert b["id"] != a["id"] and "decision" not in b or b.get("decision") == "x"
        recs = tc.read_comments(tasks_dir, "P1-a")
        assert [r["body"] for r in recs] == ["第一条", "回复"]
        assert recs[0]["created_at"] and recs[1]["reply_to"] == a["id"]
        summary = tc.comment_summary(tasks_dir, "P1-a")
        assert summary["count"] == 2 and summary["last_at"] == b["created_at"], summary

        # 归档迁移 → 回迁；移动后路径解析跟着走
        tc.move_comments(tasks_dir, "P1-a", archived=True)
        assert (tasks_dir / ".comments" / "done" / "P1-a.jsonl").is_file()
        assert tc.comment_file(tasks_dir, "P1-a").parent.name == "done"
        assert len(tc.read_comments(tasks_dir, "P1-a")) == 2
        tc.move_comments(tasks_dir, "P1-a", archived=False)
        assert (tasks_dir / ".comments" / "P1-a.jsonl").is_file()
        assert not (tasks_dir / ".comments" / "done" / "P1-a.jsonl").exists()
        # 无评论文件时移动/删除都是静默空操作
        tc.move_comments(tasks_dir, "P2-none", archived=True)
        tc.delete_comments(tasks_dir, "P2-none")
        tc.delete_comments(tasks_dir, "P1-a")
        assert tc.read_comments(tasks_dir, "P1-a") == []
        # 坏行不拖垮整体读取
        (tasks_dir / ".comments" / "P1-a.jsonl").write_text(
            "not json\n" + json.dumps({"id": "c-ok", "body": "ok"}) + "\n", encoding="utf-8")
        assert [r["id"] for r in tc.read_comments(tasks_dir, "P1-a")] == ["c-ok"]
        print("ok: 评论存储 / 归档迁移 / 回迁 / 删除 / 坏行容错")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_parse_mentions() -> None:
    cands = [{"id": "backend", "name": "后端工程师", "role": "backend"},
             {"id": "qa", "name": "测试 工程师", "role": "qa"}]
    assert tc.parse_mentions("@backend 看看这个", cands) == ["backend"]
    assert tc.parse_mentions("@后端工程师 和 @backend 都看看", cands) == ["backend"]
    assert tc.parse_mentions("@测试工程师 也要看", cands) == ["qa"]  # 名称去空格匹配
    assert tc.parse_mentions("@backend @qa 两位", cands) == ["backend", "qa"]
    assert tc.parse_mentions("没有 at 符号", cands) == []
    assert tc.parse_mentions("`@backend` 在行内代码里\n```\n@qa\n```", cands) == []
    # 邮箱/普通文本里的 @ 不算提及
    assert tc.parse_mentions("联系 a@backend.com", cands) == []
    # 中文没有词间空格：「想听听@backend」必须能识别（曾因 \w 含汉字而漏掉，
    # 与看板补全弹窗行为不一致）。与前端 TaskComments.vue 的正则保持同一规则
    assert tc.parse_mentions("这个方案我不太确定，想听听@backend 的看法", cands) == ["backend"]
    assert tc.parse_mentions("想听听@测试工程师 的看法", cands) == ["qa"]
    assert tc.parse_mentions("foo@backend", cands) == [], "字母紧挨 @ 仍按邮箱处理"
    try:
        tc.parse_mentions("@nobody 在吗", cands)
        raise AssertionError("未知成员应报错")
    except ValueError as e:
        assert "nobody" in str(e) and "@backend" in str(e), e
    print("ok: @ 解析（ID/名称/去重/代码段忽略/未知成员报错）")


def _reply_count(tasks_dir: Path, task_id: str) -> int:
    return sum(1 for c in tc.read_comments(tasks_dir, task_id)
               if c["author"]["type"] == "agent")


def check_runner_readonly_and_idempotent() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="tc-run-"))
    try:
        proj = ProjectConfig(name="p", path=tmp / "proj")
        _task(proj.path / "tasks", "P1-x")
        agent = FakeAgent(proj)
        cfg = AppConfig(llm=LLM_CFG, projects=[proj], source_path=tmp / "config.yaml",
                        update=UpdateConfig(auto_check=False))
        Scheduler(cfg)  # 初始化台账/运行器单例（临时目录）
        runner = tc.MentionRunner(lambda: {"p": agent}, lambda: cfg)
        FakeLLM.calls = []
        tasks_dir = agent.tasks_dir
        tc.append_comment(tasks_dir, "P1-x", author={"type": "human", "id": "user"},
                          body="@backend 这个方案可行吗？", mentions=["backend"])
        with mock.patch("orcsy.llm.LLMClient", FakeLLM):
            started = runner.scan_pending({"p": agent})
            assert started == 1, started
            assert _wait_for(lambda: _reply_count(tasks_dir, "P1-x") >= 1), "未出现 @Agent 回复"

            call = FakeLLM.calls[0]
            assert "write_file" not in call["tools"] and "run_command" not in call["tools"]
            assert "disabled by configuration" in call["write"] and "disabled by configuration" in call["cmd"], call
            assert "后端工程师" in call["system"] and "read-only" in call["system"]
            assert "这个方案可行吗" in call["prompt"] and "任务正文" in call["prompt"]
            assert call["max_turns"] == cfg.task_comments.max_turns
            # 工作区无任何改动
            assert not (proj.path / "evil.txt").exists()
            assert sorted(p.name for p in proj.path.iterdir()) == ["tasks"], list(proj.path.iterdir())

            recs = tc.read_comments(tasks_dir, "P1-x")
            reply = next(c for c in recs if c["author"]["type"] == "agent")
            assert reply["body"] == "详细意见正文"
            assert reply["author"]["id"] == "backend" and reply["mention_of"] == "backend"
            assert reply["reply_to"] == recs[0]["id"] and reply["run_id"]
            assert tc.pending_mentions(tasks_dir, "P1-x") == []
            # 运行台账留痕：role = 成员 ID
            runs = get_run_store().list_runs("p", "P1-x")
            assert runs and runs[0]["role"] == "backend" and runs[0]["run_id"] == reply["run_id"], runs

            # 幂等：再次扫描不重复跑（已回复即已消费）
            n = len(FakeLLM.calls)
            assert runner.scan_pending({"p": agent}) == 0
            time.sleep(0.3)
            assert len(FakeLLM.calls) == n and _reply_count(tasks_dir, "P1-x") == 1

            # 进程「重启」：全新运行器实例按评论文件续跑未回复的 @，已回复的不跑
            tc.append_comment(tasks_dir, "P1-x", author={"type": "human", "id": "user"},
                              body="再问一次 @qa", mentions=["qa"])
            runner2 = tc.MentionRunner(lambda: {"p": agent}, lambda: cfg)
            with mock.patch("orcsy.llm.LLMClient", FakeLLM):
                runner2.scan_pending({"p": agent})
                assert _wait_for(lambda: _reply_count(tasks_dir, "P1-x") >= 2)
            assert len(FakeLLM.calls) == n + 1, "重启后只应补跑未回复的那一条"

            # 调度器的 Agent 名单是列表（真实例走查抓到的回归）：两种形态都必须能扫
            tc.append_comment(tasks_dir, "P1-x", author={"type": "human", "id": "user"},
                              body="列表形态 @qa", mentions=["qa"])
            runner3 = tc.MentionRunner(lambda: {"p": agent}, lambda: cfg)
            with mock.patch("orcsy.llm.LLMClient", FakeLLM):
                assert runner3.scan_pending([agent]) == 1, "传列表也应能拾取"
                assert _wait_for(lambda: _reply_count(tasks_dir, "P1-x") >= 3)
            # 解析器返回列表同样可以
            runner4 = tc.MentionRunner(lambda: [agent], lambda: cfg)
            tc.append_comment(tasks_dir, "P1-x", author={"type": "human", "id": "user"},
                              body="解析器列表 @qa", mentions=["qa"])
            with mock.patch("orcsy.llm.LLMClient", FakeLLM):
                assert runner4.scan_pending() == 1
                assert _wait_for(lambda: _reply_count(tasks_dir, "P1-x") >= 4)
        print("ok: @Agent 只读运行 / 工作区无改动 / 运行台账 / 幂等 / 重启续跑")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_runner_limits_and_status() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="tc-limit-"))
    try:
        proj = ProjectConfig(name="p", path=tmp / "proj")
        _task(proj.path / "tasks", "P1-y")
        agent = FakeAgent(proj)
        cfg = AppConfig(llm=LLM_CFG, projects=[proj], source_path=tmp / "config.yaml",
                        update=UpdateConfig(auto_check=False))
        cfg.task_comments = TaskCommentsConfig(max_per_task_daily=1)
        runner = tc.MentionRunner(lambda: {"p": agent}, lambda: cfg)
        tasks_dir = agent.tasks_dir
        FakeLLM.calls = []
        with mock.patch("orcsy.llm.LLMClient", FakeLLM):
            tc.append_comment(tasks_dir, "P1-y", author={"type": "human", "id": "user"},
                              body="@backend 第一次", mentions=["backend"])
            runner.submit("p", "P1-y")
            assert _wait_for(lambda: _reply_count(tasks_dir, "P1-y") >= 1)
            assert len(FakeLLM.calls) == 1

            # 每日上限：第二次不调模型，回一条系统说明。说明**不消费** mention——
            # 留在待回复队列，明日计数归零自动续跑（与回帖文案承诺一致）
            c2 = tc.append_comment(tasks_dir, "P1-y", author={"type": "human", "id": "user"},
                                   body="@backend 第二次", mentions=["backend"])
            runner.submit("p", "P1-y")
            kinds = lambda: [c["kind"] for c in tc.read_comments(tasks_dir, "P1-y")]
            assert _wait_for(lambda: "mention_status" in kinds()), kinds()
            assert len(FakeLLM.calls) == 1
            status = next(c for c in tc.read_comments(tasks_dir, "P1-y")
                          if c["kind"] == "mention_status")
            assert "上限" in status["body"] and status.get("mention_of", "") == ""
            assert status.get("member") == "backend", status
            pend = tc.pending_mentions(tasks_dir, "P1-y")
            assert [p["comment"]["id"] for p in pend] == [c2["id"]], pend
            assert tc.runs_today(tasks_dir, "P1-y") == 1, "只数真实运行的 agent 回复"

            # 同一天重复拾取：守卫保证不再发第二条说明，也不重复调模型
            runner.submit("p", "P1-y")
            time.sleep(0.3)
            assert sum(1 for c in tc.read_comments(tasks_dir, "P1-y")
                       if c["kind"] == "mention_status") == 1
            assert len(FakeLLM.calls) == 1

            # 「明日」：把运行器看到的日期拨到明天——待回复的 @ 自动续跑
            import datetime as _dt_mod
            _FakeDate = type("_FakeDate", (_dt_mod.date,),
                            {"today": classmethod(
                                lambda cls: _dt_mod.date.today() + _dt_mod.timedelta(days=1))})
            import orcsy.tasks.comments.mentions as _tc_mentions
            import orcsy.tasks.comments.runner as _tc_runner
            _fake_dt = SimpleNamespace(date=_FakeDate, datetime=_dt_mod.datetime,
                                       timedelta=_dt_mod.timedelta)
            _orig_dt = (tc._dt, _tc_mentions._dt, _tc_runner._dt)
            tc._dt = _fake_dt
            _tc_mentions._dt = _fake_dt
            _tc_runner._dt = _fake_dt
            try:
                runner.submit("p", "P1-y")
                assert _wait_for(lambda: len(FakeLLM.calls) >= 2), "明日应自动续跑"
            finally:
                tc._dt, _tc_mentions._dt, _tc_runner._dt = _orig_dt
            replies = [c for c in tc.read_comments(tasks_dir, "P1-y")
                       if c["author"]["type"] == "agent"]
            assert len(replies) == 2 and replies[-1]["reply_to"] == c2["id"]
            assert tc.pending_mentions(tasks_dir, "P1-y") == []

            # 成员已不在小组：回系统说明（终态）并消费 mention，不静默丢弃
            tc.append_comment(tasks_dir, "P1-y", author={"type": "human", "id": "user"},
                              body="@backend 第三次", mentions=["backend"])
            gone = FakeAgent(proj)
            gone.members = {}
            gone.team_roles_meta = {}
            runner3 = tc.MentionRunner(lambda: {"p": gone}, lambda: cfg)
            runner3.submit("p", "P1-y")
            bodies = lambda: [c["body"] for c in tc.read_comments(tasks_dir, "P1-y")
                              if c["kind"] == "mention_status"]
            assert _wait_for(lambda: len(bodies()) >= 2), bodies()
            assert "已不在本项目小组" in bodies()[-1]
            assert tc.pending_mentions(tasks_dir, "P1-y") == [], "终态说明消费 mention"

            # 评论区总开关关闭：不调模型
            cfg.task_comments.enabled = False
            c4 = tc.append_comment(tasks_dir, "P1-y", author={"type": "human", "id": "user"},
                                   body="@backend 第四次", mentions=["backend"])
            assert runner.submit("p", "P1-y") == 0
            pend = tc.pending_mentions(tasks_dir, "P1-y")
            assert [p["comment"]["id"] for p in pend] == [c4["id"]]

            # 在途 @ 遇上归档：终态说明并消费这次 @——不调模型、不受每日上限
            # 约束，且线程并回归档文件（活跃区不留残片）
            from orcsy.tasks.model import archive_task_file
            cfg.task_comments.enabled = True
            c5 = tc.append_comment(tasks_dir, "P1-y", author={"type": "human", "id": "user"},
                                   body="@backend 第五次", mentions=["backend"])
            assert archive_task_file(tasks_dir / "P1-y.md", tasks_dir), "归档应成功"
            runner.submit("p", "P1-y")
            assert _wait_for(lambda: any("已归档" in c["body"]
                                         for c in tc.read_comments(tasks_dir, "P1-y"))), \
                [c["body"] for c in tc.read_comments(tasks_dir, "P1-y")]
            assert len(FakeLLM.calls) == 2, "归档任务不得调用模型"
            assert tc.pending_mentions(tasks_dir, "P1-y") == [], "终态说明消费 mention"
            assert not (tasks_dir / ".comments" / "P1-y.jsonl").exists(), "活跃区不应留残片"
            assert (tasks_dir / ".comments" / "done" / "P1-y.jsonl").is_file()
        print("ok: 每日上限（说明不消费+防刷屏）/ 明日自动恢复 / 成员缺席 / 归档终态 / 总开关")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_web_api() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="tc-web-"))
    try:
        proj = ProjectConfig(name="p", path=tmp / "proj")
        _task(proj.path / "tasks", "P1-z")
        cfg = AppConfig(llm=LLM_CFG, projects=[proj], source_path=tmp / "config.yaml",
                        update=UpdateConfig(auto_check=False))
        # 本检查只验证接口契约：关掉 @Agent 运行，避免真实运行器去连模型
        cfg.task_comments.enabled = False
        state = AppState(cfg, Scheduler(cfg), log_path=str(tmp / "orcsy.log"))

        # 未知成员整条拒绝，不落盘
        try:
            state.add_task_comment({"project": "p", "id": "P1-z", "body": "@nobody 在吗"})
            raise AssertionError("未知成员应 400")
        except ValueError as e:
            assert "未知的被 @ 成员" in str(e)
        assert tc.read_comments(proj.path / "tasks", "P1-z") == []

        r = state.add_task_comment({"project": "p", "id": "P1-z", "body": "纯评论，没有 at"},
                                   actor="user")
        assert r["ok"] and r["queued"] == [] and r["comment"]["author"]["name"] == "用户"
        r = state.add_task_comment({"project": "p", "id": "P1-z", "body": "@agent 请看"},
                                   actor="api_key:abcd1234")
        assert r["queued"] == ["agent"]  # 单兵模式：项目 Agent 是唯一候选
        assert r["comment"]["author"]["name"] == "API Key(abcd1234)"

        listing = state.task_comments({"project": "p", "id": "P1-z"})
        assert [c["body"] for c in listing["comments"]] == ["纯评论，没有 at", "@agent 请看"]
        assert listing["members"] == [{"id": "agent", "name": tc.SINGLE_AGENT_NAME,
                                       "role": "", "icon": ""}]
        assert listing["status"] == "open" and listing["approval"] is None
        assert listing["requires_human_approval"] is None
        assert listing["task_approval_cfg"]["enabled"] is False

        # 空评论 / 过长 / 路径越界
        for bad, needle in (({"body": "   "}, "不能为空"),
                            ({"body": "x" * (tc.MAX_BODY_CHARS + 1)}, "过长"),
                            ({"body": "hi", "id": "../etc"}, "不合法")):
            try:
                state.add_task_comment({"project": "p", "id": "P1-z", **bad})
                raise AssertionError(f"{needle} 应报错")
            except ValueError as e:
                assert needle in str(e), (needle, e)
        try:
            state.task_comments({"project": "p", "id": "P9-missing"})
            raise AssertionError("不存在的任务应报错")
        except ValueError as e:
            assert "任务不存在" in str(e)

        # 全量状态带评论数
        st = state.full_state()
        item = next(t for t in st["projects"][0]["tasks"] if t["id"] == "P1-z")
        assert item["comment_count"] == 2
        assert item["requires_human_approval"] is None
        assert st["task_approvals"] == [] and st["task_approval_cfg"]["enabled"] is False

        # 归档任务：GET 仍可回看评论，POST 拒绝（看板只读态的后端兜底）
        from orcsy.tasks.model import archive_task_file
        arc = _task(proj.path / "tasks", "P1-arc")
        state.add_task_comment({"project": "p", "id": "P1-arc", "body": "归档前的讨论"})
        assert archive_task_file(arc, proj.path / "tasks"), "归档应成功"
        listing = state.task_comments({"project": "p", "id": "P1-arc"})
        assert [c["body"] for c in listing["comments"]] == ["归档前的讨论"], listing
        try:
            state.add_task_comment({"project": "p", "id": "P1-arc", "body": "hi"})
            raise AssertionError("归档任务应拒绝评论")
        except ValueError as e:
            assert "只读" in str(e)

        # 终态（cancelled，未归档）同样只读
        cxl = _task(proj.path / "tasks", "P1-cxl")
        cxl.write_text("---\ntitle: P1-cxl\npriority: P2\nstatus: cancelled\n---\n\n正文\n",
                       encoding="utf-8")
        try:
            state.add_task_comment({"project": "p", "id": "P1-cxl", "body": "hi"})
            raise AssertionError("终态任务应拒绝评论")
        except ValueError as e:
            assert "只读" in str(e)
        print("ok: 评论 Web 接口 / 校验 / 状态聚合 / 归档只读")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_create_task_keeps_comments_on_delete() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="tc-del-"))
    try:
        import orcsy.tasks.service as task_service
        proj = ProjectConfig(name="p", path=tmp / "proj")
        _task(proj.path / "tasks", "P1-d")
        agent = SimpleNamespace(tasks_dir=proj.path / "tasks", project=proj, claims=None)
        agents = {"p": agent}
        tc.append_comment(agent.tasks_dir, "P1-d", author={"type": "human"}, body="hi")
        task_service.delete_task(agents, {"project": "p", "id": "P1-d"})
        assert tc.comment_summary(agent.tasks_dir, "P1-d")["count"] == 0
        _task(proj.path / "tasks", "P1-e")
        tc.append_comment(agent.tasks_dir, "P1-e", author={"type": "human"}, body="hi")
        task_service.clear_tasks(agents, {"project": "p"})
        assert tc.comment_summary(agent.tasks_dir, "P1-e")["count"] == 0
        print("ok: 删除/清空任务时一并清理评论")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_single_agent_runner_real_agent() -> None:
    """单兵模式用**真实** ProjectAgent 走通 @Agent（不手写替身）。

    回归背景：TaskExecutor.llm 是 LLMConfig 本身，早期测试替身把它写成 .cfg 形态，
    替身下通过、真实实例下「成员 @agent 已不在小组」——替身与真实对象形状不一致
    造成的假阳性。本检查直接构造真实 Agent，杜绝这类偏差。
    """
    tmp = Path(tempfile.mkdtemp(prefix="tc-single-"))
    try:
        proj = ProjectConfig(name="p", path=tmp / "proj")
        (proj.path).mkdir(parents=True)
        _task(proj.path / "tasks", "P1-solo")
        cfg = AppConfig(llm=LLM_CFG, projects=[proj], source_path=tmp / "config.yaml",
                        update=UpdateConfig(auto_check=False))
        sched = Scheduler(cfg)
        from orcsy.agent import ProjectAgent
        agent = ProjectAgent(proj, LLM_CFG, state_dir=tmp / "state")
        runner = tc.configure_mention_runner(lambda: {"p": agent}, lambda: cfg)
        tasks_dir = agent.tasks_dir
        FakeLLM.calls = []
        with mock.patch("orcsy.llm.LLMClient", FakeLLM):
            tc.append_comment(tasks_dir, "P1-solo", author={"type": "human", "id": "user"},
                              body="想听听@agent 的看法", mentions=["agent"])
            assert runner.scan_pending({"p": agent}) == 1
            assert _wait_for(lambda: _reply_count(tasks_dir, "P1-solo") >= 1), \
                [c["body"] for c in tc.read_comments(tasks_dir, "P1-solo")]
        recs = tc.read_comments(tasks_dir, "P1-solo")
        assert not [c for c in recs if c["kind"] == "mention_status"], \
            f"不应出现「成员不在小组」说明：{[c['body'] for c in recs]}"
        reply = next(c for c in recs if c["author"]["type"] == "agent")
        assert reply["author"]["id"] == "agent" and reply["body"] == "详细意见正文"
        assert len(FakeLLM.calls) == 1 and "项目 Agent" in FakeLLM.calls[0]["system"]
        # 运行器解析器返回调度器形态（列表）也能跑通
        tc.append_comment(tasks_dir, "P1-solo", author={"type": "human", "id": "user"},
                          body="再问 @agent", mentions=["agent"])
        runner2 = tc.configure_mention_runner(lambda: [agent], lambda: cfg)
        with mock.patch("orcsy.llm.LLMClient", FakeLLM):
            assert runner2.scan_pending() == 1
            assert _wait_for(lambda: _reply_count(tasks_dir, "P1-solo") >= 2)
        # 停机接线：Scheduler.stop() 联动运行器停机（不再拾取）；重新注入解析器
        # （新 Scheduler 实例）即恢复服役——Ctrl+C/托盘退出/更新重启都走这条路
        sched.stop()
        tc.append_comment(tasks_dir, "P1-solo", author={"type": "human", "id": "user"},
                          body="停机期间的 @", mentions=["agent"])
        assert runner2.submit("p", "P1-solo") == 0, "停机后不再拾取"
        tc.configure_mention_runner(lambda: {"p": agent}, lambda: cfg)
        with mock.patch("orcsy.llm.LLMClient", FakeLLM):
            assert tc.get_mention_runner().submit("p", "P1-solo") == 1, "重新注入应恢复服役"
            assert _wait_for(lambda: _reply_count(tasks_dir, "P1-solo") >= 3)
        print("ok: 单兵模式真实 Agent 的 @Agent 全链路")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_stop_cancels_inflight() -> None:
    """停机协作取消：stop() 置位在途 stop_event，运行在工具/轮次边界退出——
    不回帖、不发系统说明，mention 留在待回复队列（下次启动自动续跑），
    退出等待以一次在途模型调用为上界。"""
    tmp = Path(tempfile.mkdtemp(prefix="tc-stop-"))
    try:
        proj = ProjectConfig(name="p", path=tmp / "proj")
        _task(proj.path / "tasks", "P1-stop")
        agent = FakeAgent(proj)
        cfg = AppConfig(llm=LLM_CFG, projects=[proj], source_path=tmp / "config.yaml",
                        update=UpdateConfig(auto_check=False))
        runner = tc.MentionRunner(lambda: {"p": agent}, lambda: cfg)
        tasks_dir = agent.tasks_dir
        started = threading.Event()

        class BlockingLLM:
            """替身：模拟一次长模型调用，直到 stop_event 置位才抛 TaskStopped。"""

            def __init__(self, cfg_) -> None:
                self.cfg = cfg_
                self.event_sink = None
                self.budget = None
                self.usage = {"turns": 1, "prompt_tokens": 10, "completion_tokens": 5}

            def reset(self, system_prompt: str) -> None:
                self.system_prompt = system_prompt

            def run_task_loop(self, task_prompt, ctx, max_turns=40, on_progress=None):
                started.set()
                if not ctx.stop_event.wait(10):
                    raise AssertionError("stop() 未在超时内置位在途 stop_event")
                raise TaskStopped()

        tc.append_comment(tasks_dir, "P1-stop", author={"type": "human", "id": "user"},
                          body="@backend 慢慢看", mentions=["backend"])
        with mock.patch("orcsy.llm.LLMClient", BlockingLLM):
            runner.submit("p", "P1-stop")
            assert started.wait(10), "运行未启动"
            assert runner.inflight_for("p", "P1-stop"), "应在途登记"
            runner.stop()
            deadline = time.time() + 5
            while runner.inflight_for("p", "P1-stop") and time.time() < deadline:
                time.sleep(0.05)
            assert not runner.inflight_for("p", "P1-stop"), "在途运行应已协作退出"
        recs = tc.read_comments(tasks_dir, "P1-stop")
        assert not [c for c in recs if c["author"]["type"] == "agent"], "被取消的运行不回帖"
        assert not [c for c in recs if c["kind"] == "mention_status"], "取消不发系统说明"
        pend = tc.pending_mentions(tasks_dir, "P1-stop")
        assert len(pend) == 1, "mention 留在待回复队列，下次启动自动续跑"
        # 停机后不再拾取新 @；重新注入解析器 = 恢复服役（单例重建线程池）
        assert runner.submit("p", "P1-stop") == 0
        tc.configure_mention_runner(lambda: {"p": agent}, lambda: cfg)
        revived = tc.get_mention_runner()
        with mock.patch("orcsy.llm.LLMClient", FakeLLM):
            FakeLLM.calls = []
            assert revived.submit("p", "P1-stop") == 1, "恢复后应重新拾取"
            assert _wait_for(lambda: _reply_count(tasks_dir, "P1-stop") >= 1), \
                "恢复服役后应能跑通 @Agent"
        print("ok: 停机协作取消（在途退出 / 不回帖 / 队列保留 / 恢复服役）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_adopt_to_body() -> None:
    """采纳评论进正文：描述区追加（进度节之前、不丢进度节）、线程留痕、
    awaiting 采纳即编辑（凭证作废 + 写回 open 重新审批）、状态拒绝矩阵。"""
    tmp = Path(tempfile.mkdtemp(prefix="tc-adopt-"))
    try:
        import orcsy.tasks.service as task_service
        from orcsy.tasks.model import archive_task_file
        from orcsy.tasks.model import parse_task_file as _pf
        proj = ProjectConfig(name="p", path=tmp / "proj")
        agent = SimpleNamespace(tasks_dir=proj.path / "tasks", project=proj, claims=None)
        agents = {"p": agent}

        # open 任务：采纳 → 「补充需求」节落在进度节之前，进度节原样保留
        p = _task(proj.path / "tasks", "P1-adopt")
        c1 = tc.append_comment(agent.tasks_dir, "P1-adopt",
                               author={"type": "human", "id": "user", "name": "用户"},
                               body="追加：登录页要兼容 360 浏览器", mentions=[])
        p.write_text(p.read_text(encoding="utf-8") + "\n## 执行进度\n- x 1000 10:00 已开始\n",
                     encoding="utf-8")
        r = task_service.adopt_comments(agents, {"project": "p", "id": "P1-adopt",
                                                 "comment_ids": [c1["id"]]})
        assert r["ok"] and r["adopted"] == [c1["id"]] and r["status"] == "open"
        t = _pf(p)
        assert "补充需求（评论区采纳）" in t.description and "360 浏览器" in t.description
        assert t.description.index("补充需求") < t.description.index("执行进度"), \
            "采纳节应在进度节之前"
        assert "已开始" in t.description, "进度节不得丢失"
        trace = tc.read_comments(agent.tasks_dir, "P1-adopt")
        assert any("已采纳" in c["body"] and c["author"]["type"] == "system" for c in trace), trace

        # 二次采纳：条目并入同一节，不重复建节；多条一次采纳也按线程顺序
        c2 = tc.append_comment(agent.tasks_dir, "P1-adopt",
                               author={"type": "human", "id": "user", "name": "用户"},
                               body="再追加：手机端优先", mentions=[])
        task_service.adopt_comments(agents, {"project": "p", "id": "P1-adopt",
                                             "comment_ids": [c2["id"], c1["id"]]})
        t = _pf(p)
        assert t.description.count("补充需求（评论区采纳）") == 1, "不应重复建节"
        assert "手机端优先" in t.description and "360 浏览器" in t.description

        # awaiting 任务：采纳即编辑 → 凭证作废 + 写回 open（改了就得再审）
        p2 = _task(proj.path / "tasks", "P1-aw")
        p2.write_text(
            "---\ntitle: P1-aw\npriority: P2\nstatus: awaiting_approval\n"
            "requires_human_approval: true\napproval_granted: c-old\n---\n\n任务正文\n",
            encoding="utf-8")
        p2.write_text(p2.read_text(encoding="utf-8").replace("status: open",
                                                             "status: awaiting_approval"),
                      encoding="utf-8")
        c3 = tc.append_comment(agent.tasks_dir, "P1-aw",
                               author={"type": "human", "id": "user", "name": "用户"},
                               body="需求变更：只要手机端", mentions=[])
        r = task_service.adopt_comments(agents, {"project": "p", "id": "P1-aw",
                                                 "comment_ids": [c3["id"]]})
        t = _pf(p2)
        assert r["status"] == "open" and t.status == "open"
        assert t.approval_granted == "", "采纳即编辑：凭证应作废"
        assert "需求变更" in t.description

        # 状态拒绝矩阵：执行中 / 终态 / 归档；未知评论 id；缺 comment_ids
        p3 = _task(proj.path / "tasks", "P1-run")
        p3.write_text(p3.read_text(encoding="utf-8").replace("status: open",
                                                             "status: in_progress"),
                      encoding="utf-8")
        p4 = _task(proj.path / "tasks", "P1-cxl")
        p4.write_text(p4.read_text(encoding="utf-8").replace("status: open",
                                                             "status: cancelled"),
                      encoding="utf-8")
        for tid, needle in (("P1-run", "不可采纳"), ("P1-cxl", "不可采纳"),
                            ("P1-gone", "任务不存在")):
            try:
                task_service.adopt_comments(agents, {"project": "p", "id": tid,
                                                     "comment_ids": [c1["id"]]})
                raise AssertionError(f"{tid} 应拒绝")
            except ValueError as e:
                assert needle in str(e), (tid, e)
        try:
            task_service.adopt_comments(agents, {"project": "p", "id": "P1-adopt",
                                                 "comment_ids": ["c-nope"]})
            raise AssertionError("未知评论应拒绝")
        except ValueError as e:
            assert "评论不存在" in str(e)
        try:
            task_service.adopt_comments(agents, {"project": "p", "id": "P1-adopt",
                                                 "comment_ids": []})
            raise AssertionError("缺 comment_ids 应拒绝")
        except ValueError as e:
            assert "comment_ids" in str(e)
        # 归档任务：入口直接不可达（task_path 只解析活跃目录）
        arc = _task(proj.path / "tasks", "P1-arc2")
        assert archive_task_file(arc, proj.path / "tasks")
        try:
            task_service.adopt_comments(agents, {"project": "p", "id": "P1-arc2",
                                                 "comment_ids": [c1["id"]]})
            raise AssertionError("归档任务应拒绝")
        except ValueError as e:
            assert "任务不存在" in str(e)
        print("ok: 评论采纳进正文（描述区追加 / awaiting 重审批 / 状态拒绝矩阵）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    check_storage_and_archive()
    check_parse_mentions()
    check_runner_readonly_and_idempotent()
    check_runner_limits_and_status()
    check_web_api()
    check_create_task_keeps_comments_on_delete()
    check_single_agent_runner_real_agent()
    check_stop_cancels_inflight()
    check_adopt_to_body()
    print("test_task_comments: 全部通过")
