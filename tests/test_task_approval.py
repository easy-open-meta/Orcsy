"""任务级人类审批门（#12）自检：三态触发判定、调度器挂起、同意/拒绝、超时、
重启恢复、Web 接口约束、PM 拆单工具标注。

用真实 ProjectAgent 走完整链路，只把执行器的 LLMClient 换成脚本替身
（手法同 e2e_approval.py）：挂起期间替身一次都不应被调用。

运行：uv run python tests/test_task_approval.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)  # GBK 控制台打不出 ✅ 等字符
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy import task_approval as ta
from orcsy import task_comments as tc
from orcsy import task_service
from orcsy.agent import ProjectAgent
from orcsy.config import (AppConfig, LLMConfig, ProjectConfig, TaskApprovalConfig,
                          UpdateConfig)
from orcsy.scheduler import Scheduler
from orcsy.task_model import (STATUS_AWAITING_APPROVAL, Task, parse_task_file,
                              scan_tasks)
from orcsy.tools import FinishSignal, ToolContext, dispatch_tool
from orcsy.web import AppState

LLM_CFG = LLMConfig(api_key="k", base_url="http://localhost:9", model="worker-x")


class FakeLLM:
    """执行器替身：记录每次调用，直接 finish(completed)。"""

    calls: list[str] = []

    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.event_sink = None
        self.budget = None
        self.usage = {"turns": 1, "prompt_tokens": 10, "completion_tokens": 5}

    def reset(self, system_prompt: str) -> None:
        self.system_prompt = system_prompt

    def run_task_loop(self, task_prompt, ctx, max_turns=40, on_progress=None):
        FakeLLM.calls.append(task_prompt[:200])
        raise FinishSignal({"action": "completed", "summary": "做完了",
                            "notes": "无", "files_changed": []})


def _project(tmp: Path, name: str = "p") -> ProjectConfig:
    root = tmp / name
    root.mkdir(parents=True, exist_ok=True)
    (root / "AGENT.md").write_text("# 指引\n", encoding="utf-8")
    (root / "tasks").mkdir(exist_ok=True)
    return ProjectConfig(name=name, path=root)


def _task(proj: ProjectConfig, task_id: str, fm_extra: list[str] | None = None) -> Path:
    lines = ["---", f"title: {task_id}", "priority: P2", "status: open",
             *(fm_extra or []), "---", ""]
    p = proj.path / "tasks" / f"{task_id}.md"
    p.write_text("\n".join(lines) + "任务正文\n", encoding="utf-8")
    return p


def _agent(proj: ProjectConfig, cfg: AppConfig) -> ProjectAgent:
    return ProjectAgent(proj, LLM_CFG, state_dir=cfg.source_path.parent / "state")


def _status(path: Path) -> str:
    return parse_task_file(path).status


def check_needs_approval_matrix() -> None:
    t = Task(id="x", path=Path("x.md"), title="x")
    off, on = TaskApprovalConfig(enabled=False), TaskApprovalConfig(enabled=True)
    # (任务标注, 全局开关) → 是否等待
    assert ta.needs_approval(Task(id="x", path=Path("x.md"), requires_human_approval=True), off)[0] is True
    assert ta.needs_approval(Task(id="x", path=Path("x.md"), requires_human_approval=True), on)[0] is True
    assert ta.needs_approval(Task(id="x", path=Path("x.md"), requires_human_approval=False), on)[0] is False
    assert ta.needs_approval(Task(id="x", path=Path("x.md"), requires_human_approval=False), off)[0] is False
    assert ta.needs_approval(t, on)[0] is True, "未标注 + 全局开 → 等待"
    assert ta.needs_approval(t, off)[0] is False, "未标注 + 全局关 → 不等待"
    assert t.requires_human_approval is None

    # frontmatter 三态解析（含字符串形态与脏值）
    tmp = Path(tempfile.mkdtemp(prefix="ta-parse-"))
    try:
        proj = _project(tmp)
        # YAML 1.1 里 yes/no 本身就是布尔（true/false）；真正的脏值按未标注
        for fm, want in (("requires_human_approval: true", True),
                         ("requires_human_approval: false", False),
                         ("requires_human_approval: yes", True),
                         ("requires_human_approval: true  ", True),   # 尾随空格
                         ("requires_human_approval: 'maybe'", None),  # 脏值按未标注
                         ("requires_human_approval: 1", None),        # 数字不是布尔
                         ("", None)):
            p = _task(proj, "P1-a", [fm] if fm else None)
            assert parse_task_file(p).requires_human_approval is want, (fm, want)
        p = _task(proj, "P1-a")
        # awaiting_approval 是合法状态，但调度器不领取它
        p.write_text("---\ntitle: t\npriority: P1\nstatus: awaiting_approval\n---\n\n正文\n",
                     encoding="utf-8")
        t = parse_task_file(p)
        assert not t.error and t.status == STATUS_AWAITING_APPROVAL
        assert scan_tasks(proj.path / "tasks")[0] == []
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("ok: 触发判定四组合 / 三态解析 / 挂起态不被领取")


def check_gate_suspend_and_resume() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="ta-gate-"))
    try:
        ta.configure(TaskApprovalConfig(enabled=False))
        proj = _project(tmp)
        cfg = AppConfig(llm=LLM_CFG, projects=[proj], source_path=tmp / "config.yaml",
                        update=UpdateConfig(auto_check=False))
        Scheduler(cfg)
        gated = _task(proj, "P1-gated", ["requires_human_approval: true"])
        plain = _task(proj, "P2-plain")
        agent = _agent(proj, cfg)
        FakeLLM.calls = []
        with mock.patch("orcsy.executor.LLMClient", FakeLLM):
            # 第一轮：标注任务挂起，未标注任务照常执行
            agent.scan_and_work()
        assert _status(gated) == STATUS_AWAITING_APPROVAL
        assert not (proj.path / "tasks" / "P2-plain.md").exists(), "未标注任务应已执行并归档"
        assert (proj.path / "tasks" / "done" / "P2-plain.md").is_file()
        assert len(FakeLLM.calls) == 1, "挂起的任务不得调用模型"
        # 挂起期间：再扫几轮也不执行、不重复写审批请求
        with mock.patch("orcsy.executor.LLMClient", FakeLLM):
            for _ in range(3):
                agent.scan_and_work()
        assert len(FakeLLM.calls) == 1 and _status(gated) == STATUS_AWAITING_APPROVAL
        recs = tc.read_comments(proj.path / "tasks", "P1-gated")
        assert sum(1 for c in recs if c["kind"] == "approval_request") == 1, recs
        assert recs[0]["author"]["type"] == "system" and "任务显式标注" in recs[0]["source"]
        # 未标注的任务不产生任何审批记录
        done_recs = tc.read_comments(proj.path / "tasks", "P2-plain")
        assert not [c for c in done_recs if c["kind"].startswith("approval")]
        text = gated.read_text(encoding="utf-8")
        assert "需要人工审批" in text, "任务正文执行进度节应有挂起说明"

        # 「重启」：全新 Agent 实例看到同一任务仍在挂起（真值在任务文件）
        agent2 = _agent(proj, cfg)
        pending = ta.list_pending({"p": agent2})
        assert [x["id"] for x in pending] == ["P1-gated"], pending
        assert pending[0]["requested_at"] and pending[0]["timeout_at"] == ""  # 默认不超时

        # 拒绝：意见必填 → blocked，意见入库
        for bad in ({"comment": "  "},):
            try:
                ta.respond({"p": agent2}, "p", ["P1-gated"], approved=False, **bad)
                raise AssertionError("空意见应报错")
            except ValueError as e:
                assert "必填" in str(e)
        r = ta.respond({"p": agent2}, "p", ["P1-gated"], approved=False,
                       comment="需求不清，先别做", actor="user")
        assert r["decided"] == ["P1-gated"] and r["failed"] == []
        t = parse_task_file(gated)
        assert t.status == "blocked" and t.block_reason == ta.BLOCK_REASON_REJECTED
        bodies = [c["body"] for c in tc.read_comments(proj.path / "tasks", "P1-gated")]
        assert "需求不清，先别做" in bodies
        decision = [c for c in tc.read_comments(proj.path / "tasks", "P1-gated")
                    if c["kind"] == "approval_decision"]
        assert decision and decision[-1]["decision"] == "rejected" and decision[-1]["by"] == "user"
        # 重复响应：已不在挂起态 → 记 failed，不重复落决定
        r = ta.respond({"p": agent2}, "p", ["P1-gated"], approved=True, comment="算了")
        assert r["decided"] == [] and "不在等待审批状态" in r["failed"][0]["reason"]

        # 人工重新入队 → 再次触发审批（不绕过）
        with mock.patch("orcsy.executor.LLMClient", FakeLLM):
            task_service.set_task_status({"p": agent2}, {"project": "p", "id": "P1-gated",
                                                         "status": "open"})
            agent2.scan_and_work()
        assert _status(gated) == STATUS_AWAITING_APPROVAL and len(FakeLLM.calls) == 1
        assert sum(1 for c in tc.read_comments(proj.path / "tasks", "P1-gated")
                   if c["kind"] == "approval_request") == 2

        # 同意：恢复 open 并插队，下一轮真正执行并归档
        ta.respond({"p": agent2}, "p", ["P1-gated"], approved=True, comment="可以做了",
                   actor="user")
        assert _status(gated) == "open" and parse_task_file(gated).requeue_seq > 0
        with mock.patch("orcsy.executor.LLMClient", FakeLLM):
            agent2.scan_and_work()
        assert len(FakeLLM.calls) == 2, "同意后应执行一次"
        assert not gated.exists() and (proj.path / "tasks" / "done" / "P1-gated.md").is_file()
        # 评论随归档迁移，仍可读
        assert len(tc.read_comments(proj.path / "tasks", "P1-gated")) >= 5
        assert tc.comment_file(proj.path / "tasks", "P1-gated").parent.name == "done"

        # ---- 批准凭证只放行一次：同意后若任务被编辑/返工重入，必须重新审批 ----
        twice = _task(proj, "P1-twice", ["requires_human_approval: true"])
        with mock.patch("orcsy.executor.LLMClient", FakeLLM):
            agent.scan_and_work()
        assert _status(twice) == STATUS_AWAITING_APPROVAL
        ta.respond({"p": agent}, "p", ["P1-twice"], approved=True, comment="先同意", actor="user")
        assert parse_task_file(twice).approval_granted, "同意后应写入批准凭证"
        assert parse_task_file(twice).requeue_seq > 0, "同意主路径应写入 requeue_seq 插队"
        assert ta.needs_approval(parse_task_file(twice))[0] is False, "有凭证 → 放行"
        # 同意后、执行前任务被看板编辑：凭证消失，重新挂起（改了就得再审）
        task_service.create_or_update_task({"p": agent}, {
            "project": "p", "id": "P1-twice", "title": "P1-twice", "priority": "P2",
            "status": "open", "description": "改过的任务正文",
            "requires_human_approval": True})
        assert parse_task_file(twice).approval_granted == "", "编辑任务应作废批准凭证"
        with mock.patch("orcsy.executor.LLMClient", FakeLLM):
            agent.scan_and_work()
        assert _status(twice) == STATUS_AWAITING_APPROVAL, "编辑后应重新触发审批"
        assert sum(1 for c in tc.read_comments(proj.path / "tasks", "P1-twice")
                   if c["kind"] == "approval_request") == 2
        # 再次同意 → 领取时消费凭证 → 执行；消费后凭证不复存在
        ta.respond({"p": agent}, "p", ["P1-twice"], approved=True, comment="这次可以", actor="user")
        n = len(FakeLLM.calls)
        with mock.patch("orcsy.executor.LLMClient", FakeLLM):
            agent.scan_and_work()
        assert len(FakeLLM.calls) == n + 1, "凭证放行一次执行"
        assert (proj.path / "tasks" / "done" / "P1-twice.md").is_file()
        # 领取时凭证被消费：归档的任务文件里不再有 approval_granted
        assert "approval_granted" not in (proj.path / "tasks" / "done" / "P1-twice.md").read_text(
            encoding="utf-8")

        # 挂起写盘失败 → fail-closed：本轮跳过执行（任务保持 open 等下轮重试），
        # 不允许因任务文件一时写不了就绕过「必须人工审批」
        fc = _task(proj, "P1-fc", ["requires_human_approval: true"])
        n = len(FakeLLM.calls)
        with mock.patch.object(ta, "set_task_file_status", return_value=False), \
                mock.patch("orcsy.executor.LLMClient", FakeLLM):
            agent.scan_and_work()
        assert _status(fc) == "open", "写盘失败不得改变任务状态"
        assert len(FakeLLM.calls) == n, "fail-closed：本轮不执行"

        print("ok: 批准凭证只放行一次 / 编辑后作废重新审批 / 领取时消费 / 同意插队 / 挂起失败 fail-closed")
        print("ok: 挂起不耗 token / 不重复写请求 / 重启可恢复 / 拒绝转受阻 / 重新入队再触发 / 同意后执行归档")
    finally:
        ta.configure(TaskApprovalConfig(enabled=False))
        shutil.rmtree(tmp, ignore_errors=True)


def check_global_switch_and_exempt() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="ta-global-"))
    try:
        ta.configure(TaskApprovalConfig(enabled=True))
        proj = _project(tmp)
        cfg = AppConfig(llm=LLM_CFG, projects=[proj], source_path=tmp / "config.yaml",
                        update=UpdateConfig(auto_check=False))
        inherit = _task(proj, "P1-inherit")
        exempt = _task(proj, "P1-exempt", ["requires_human_approval: false"])
        agent = _agent(proj, cfg)
        FakeLLM.calls = []
        with mock.patch("orcsy.executor.LLMClient", FakeLLM):
            agent.scan_and_work()
        assert _status(inherit) == STATUS_AWAITING_APPROVAL, "全局开 + 未标注 → 等待"
        assert not exempt.exists() and (proj.path / "tasks" / "done" / "P1-exempt.md").is_file(), \
            "任务显式 false 必不等，即使全局开"
        assert len(FakeLLM.calls) == 1
        src = tc.read_comments(proj.path / "tasks", "P1-inherit")[0]["source"]
        assert "全局开关" in src
        # 人工把挂起任务改回 open（通用状态接口）不会绕过：下一轮重新挂起
        task_service.set_task_status({"p": agent}, {"project": "p", "id": "P1-inherit",
                                                    "status": "open"})
        assert _status(inherit) == "open"
        with mock.patch("orcsy.executor.LLMClient", FakeLLM):
            agent.scan_and_work()
        assert _status(inherit) == STATUS_AWAITING_APPROVAL and len(FakeLLM.calls) == 1
        # 通用状态接口不接受直接写成挂起态
        try:
            task_service.set_task_status({"p": agent}, {"project": "p", "id": "P1-inherit",
                                                        "status": STATUS_AWAITING_APPROVAL})
            raise AssertionError("通用接口不应接受 awaiting_approval")
        except ValueError as e:
            assert "审批接口" in str(e)
        print("ok: 全局开关 / 显式豁免 / 改回 open 不绕过 / 通用接口拒绝挂起态")
    finally:
        ta.configure(TaskApprovalConfig(enabled=False))
        shutil.rmtree(tmp, ignore_errors=True)


def _backdate_request(tasks_dir: Path, task_id: str) -> None:
    """把审批请求评论的时间改到 2 小时前（模拟已等待很久）。"""
    import datetime as dt
    path = tasks_dir / ".comments" / f"{task_id}.jsonl"
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        if rec.get("kind") == "approval_request":
            rec["created_at"] = (dt.datetime.now().astimezone()
                                 - dt.timedelta(hours=2)).isoformat(timespec="seconds")
        lines.append(json.dumps(rec, ensure_ascii=False))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def check_timeouts() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="ta-timeout-"))
    try:
        proj = _project(tmp)
        cfg = AppConfig(llm=LLM_CFG, projects=[proj], source_path=tmp / "config.yaml",
                        update=UpdateConfig(auto_check=False))
        a = _task(proj, "P1-a", ["requires_human_approval: true"])
        b = _task(proj, "P1-b", ["requires_human_approval: true"])
        agent = _agent(proj, cfg)
        with mock.patch("orcsy.executor.LLMClient", FakeLLM):
            agent.scan_and_work()
        assert _status(a) == STATUS_AWAITING_APPROVAL == _status(b)
        _backdate_request(proj.path / "tasks", "P1-a")
        _backdate_request(proj.path / "tasks", "P1-b")

        # 默认不超时：即使请求很久以前也不处理，也不算超时时刻
        assert ta.request_info(proj.path / "tasks", "P1-a")["timeout_at"] == ""
        assert ta.apply_timeouts(agent) == [] and _status(a) == STATUS_AWAITING_APPROVAL

        # remind：两条都提醒一次，继续等待；再跑不重复提醒
        ta.configure(TaskApprovalConfig(timeout_minutes=60, timeout_action="remind"))
        assert ta.request_info(proj.path / "tasks", "P1-a")["timeout_at"], "配置超时后应算出超时时刻"
        assert ta.apply_timeouts(agent) == ["P1-a", "P1-b"]
        assert ta.apply_timeouts(agent) == [], "同一请求只提醒一次"
        for p in (a, b):
            kinds = [c["kind"] for c in tc.read_comments(proj.path / "tasks", p.stem)]
            assert kinds.count("approval_reminder") == 1, kinds
            assert _status(p) == STATUS_AWAITING_APPROVAL

        # block：超时转受阻（approval_timeout），决定留痕；已提醒过的请求照样处理
        ta.configure(TaskApprovalConfig(timeout_minutes=60, timeout_action="block"))
        assert ta.apply_timeouts(agent) == ["P1-a", "P1-b"]
        t = parse_task_file(a)
        assert t.status == "blocked" and t.block_reason == ta.BLOCK_REASON_TIMEOUT
        last = [c for c in tc.read_comments(proj.path / "tasks", "P1-a")
                if c["kind"] == "approval_decision"][-1]
        assert last["decision"] == "timeout" and "超时" in last["body"
                                                              ]
        assert ta.apply_timeouts(agent) == [], "已受阻的任务不再处理"

        # reject：超时视为拒绝（approval_rejected）
        c = _task(proj, "P1-c", ["requires_human_approval: true"])
        ta.configure(TaskApprovalConfig(enabled=False, timeout_minutes=60,
                                        timeout_action="reject"))
        with mock.patch("orcsy.executor.LLMClient", FakeLLM):
            agent.scan_and_work()
        assert _status(c) == STATUS_AWAITING_APPROVAL
        _backdate_request(proj.path / "tasks", "P1-c")
        assert ta.apply_timeouts(agent) == ["P1-c"]
        t = parse_task_file(c)
        assert t.status == "blocked" and t.block_reason == ta.BLOCK_REASON_REJECTED
        last = [x for x in tc.read_comments(proj.path / "tasks", "P1-c")
                if x["kind"] == "approval_decision"][-1]
        assert last["decision"] == "timeout" and "视为拒绝" in last["body"]
        print("ok: 默认不超时 / remind 仅一次 / block 转受阻 / reject 视为拒绝")
    finally:
        ta.configure(TaskApprovalConfig(enabled=False))
        shutil.rmtree(tmp, ignore_errors=True)


def check_web_constraints() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="ta-web-"))
    try:
        proj = _project(tmp)
        cfg = AppConfig(llm=LLM_CFG, projects=[proj], source_path=tmp / "config.yaml",
                        update=UpdateConfig(auto_check=False))
        cfg.task_comments.enabled = False
        Scheduler(cfg)
        state = AppState(cfg, Scheduler(cfg), log_path=str(tmp / "orcsy.log"))
        task = _task(proj, "P1-w")

        # 人工发起审批：挂起 + 留痕；重复发起报错
        r = state.task_approval_request({"project": "p", "id": "P1-w"}, actor="user")
        assert r["ok"] and _status(task) == STATUS_AWAITING_APPROVAL
        try:
            state.task_approval_request({"project": "p", "id": "P1-w"}, actor="user")
            raise AssertionError("重复发起应报错")
        except ValueError as e:
            assert "已在等待审批" in str(e)
        st = state.full_state()
        assert [x["id"] for x in st["task_approvals"]] == ["P1-w"]
        assert st["task_approvals"][0]["project"] == "p"
        item = next(t for t in st["projects"][0]["tasks"] if t["id"] == "P1-w")
        assert item["status"] == STATUS_AWAITING_APPROVAL and item["requires_human_approval"] is None
        listing = state.task_comments({"project": "p", "id": "P1-w"})
        assert listing["approval"]["id"] == "P1-w" and listing["status"] == STATUS_AWAITING_APPROVAL

        # API Key 不可代批
        try:
            state.task_approval_respond({"project": "p", "id": "P1-w", "approved": True,
                                         "comment": "ok"}, actor="api_key:abcd1234")
            raise AssertionError("API Key 代批应被拒绝")
        except ValueError as e:
            assert "API Key" in str(e)
        assert _status(task) == STATUS_AWAITING_APPROVAL
        # approved 必须是布尔；意见必填
        for bad, needle in (({"approved": "yes", "comment": "x"}, "布尔"),
                            ({"approved": True, "comment": ""}, "必填")):
            try:
                state.task_approval_respond({"project": "p", "id": "P1-w", **bad}, actor="user")
                raise AssertionError(f"{needle} 应报错")
            except ValueError as e:
                assert needle in str(e), e
        # ID 合法性（与 comments 端点同规则）：穿越形态的 id 不落盘、不执行
        try:
            state.task_approval_request({"project": "p", "id": "../evil"}, actor="user")
            raise AssertionError("穿越 ID 应报错")
        except ValueError as e:
            assert "不合法" in str(e)
        r = state.task_approval_respond({"project": "p", "ids": ["../evil"],
                                         "approved": True, "comment": "x"}, actor="user")
        assert r["decided"] == [] and "不合法" in r["failed"][0]["reason"], r
        assert not (proj.path / "tasks" / "evil.jsonl").exists(), "畸形 ID 不得在目录外落盘"
        # 会话用户同意 → 恢复
        r = state.task_approval_respond({"project": "p", "id": "P1-w", "approved": True,
                                         "comment": "同意"}, actor="user")
        assert r["decided"] == ["P1-w"] and _status(task) == "open"
        assert state.full_state()["task_approvals"] == []
        print("ok: 人工发起 / 状态聚合 / API Key 不可代批 / 参数校验")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_settings_and_task_edit() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="ta-cfg-"))
    try:
        proj = _project(tmp)
        cfg = AppConfig(llm=LLM_CFG, projects=[proj], source_path=tmp / "config.yaml",
                        update=UpdateConfig(auto_check=False))
        (tmp / "config.yaml").write_text("llm: {}\n", encoding="utf-8")
        state = AppState(cfg, Scheduler(cfg), log_path=str(tmp / "orcsy.log"))
        from orcsy.settings_service import save_settings
        save_settings(state, {"task_approval": {"enabled": True, "timeout_minutes": 30}})
        assert state.config.task_approval.enabled and state.config.task_approval.timeout_minutes == 30
        assert state.config.task_approval.timeout_action == "block", "缺省字段保持"
        assert ta.get_config().enabled is True, "热生效到调度器读取的模块配置"
        import yaml
        saved = yaml.safe_load((tmp / "config.yaml").read_text(encoding="utf-8"))
        assert saved["task_approval"] == {"enabled": True, "timeout_minutes": 30,
                                          "timeout_action": "block"}
        assert saved["task_comments"]["max_turns"] == 8
        for bad in ({"timeout_action": "nope"}, {"timeout_minutes": -1}, {"enabled": "yes"}):
            try:
                save_settings(state, {"task_approval": bad})
                raise AssertionError(f"{bad} 应报错")
            except ValueError:
                pass

        # 看板编辑任务：三态标注随请求写入 / 保留 / 清除
        p = _task(proj, "P1-e")
        agents = state.agents
        task_service.create_or_update_task(agents, {
            "project": "p", "id": "P1-e", "title": "改名", "priority": "P1",
            "status": "open", "description": "d", "requires_human_approval": True})
        assert parse_task_file(p).requires_human_approval is True
        # 不带该键：保留原值（不会被编辑静默清掉）
        task_service.create_or_update_task(agents, {
            "project": "p", "id": "P1-e", "title": "再改名", "priority": "P1",
            "status": "open", "description": "d"})
        assert parse_task_file(p).requires_human_approval is True
        full = task_service.get_task(agents, {"project": "p", "id": "P1-e"})
        assert full["requires_human_approval"] is True and full["comments"] == {"count": 0, "last_at": ""}
        task_service.create_or_update_task(agents, {
            "project": "p", "id": "P1-e", "title": "t", "priority": "P1", "status": "open",
            "description": "d", "requires_human_approval": False})
        assert parse_task_file(p).requires_human_approval is False
        task_service.create_or_update_task(agents, {
            "project": "p", "id": "P1-e", "title": "t", "priority": "P1", "status": "open",
            "description": "d", "requires_human_approval": None})
        assert parse_task_file(p).requires_human_approval is None
        try:
            task_service.create_or_update_task(agents, {
                "project": "p", "id": "P1-e", "title": "t", "priority": "P1", "status": "open",
                "description": "d", "requires_human_approval": "maybe"})
            raise AssertionError("非法标注应报错")
        except ValueError:
            pass
        print("ok: 设置分块保存与热生效 / 任务编辑保留三态标注")
    finally:
        ta.configure(TaskApprovalConfig(enabled=False))
        shutil.rmtree(tmp, ignore_errors=True)


def check_pm_create_tasks_flag() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="ta-pm-"))
    try:
        proj = _project(tmp)
        parent = _task(proj, "P0-parent")
        task = parse_task_file(parent)
        ctx = ToolContext(root=proj.path, current_task=task)
        out = dispatch_tool(ctx, "create_tasks", json.dumps({
            "tasks": [
                {"title": "危险操作", "requires_human_approval": True},
                {"title": "普通任务", "requires_human_approval": False},
                {"title": "跟随全局"},
                {"title": "非法值", "requires_human_approval": "yes"},
            ], "close_current": False}, ensure_ascii=False))
        assert "错误" in out and "布尔值" in out, out
        assert not (proj.path / "tasks" / "P0-parent.md").with_name("x").exists()
        out = dispatch_tool(ctx, "create_tasks", json.dumps({
            "tasks": [
                {"title": "危险操作", "requires_human_approval": True},
                {"title": "普通任务", "requires_human_approval": False},
                {"title": "跟随全局"},
            ], "close_current": False}, ensure_ascii=False))
        assert "已创建 3 个子任务" in out, out
        flagged = next((proj.path / "tasks").glob("*危险操作*.md"))
        plain = next((proj.path / "tasks").glob("*普通任务*.md"))
        follow = next((proj.path / "tasks").glob("*跟随全局*.md"))
        assert parse_task_file(flagged).requires_human_approval is True
        assert parse_task_file(plain).requires_human_approval is False
        assert parse_task_file(follow).requires_human_approval is None
        print("ok: PM 拆单工具可标注 requires_human_approval")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    check_needs_approval_matrix()
    check_gate_suspend_and_resume()
    check_global_switch_and_exempt()
    check_timeouts()
    check_web_constraints()
    check_settings_and_task_edit()
    check_pm_create_tasks_flag()
    print("test_task_approval: 全部通过")
