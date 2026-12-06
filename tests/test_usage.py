"""模型用量台账自检：记录/聚合/逐日分桶/持久化重载/截断/Web 层曝光。

风格与 test_project_llm.py 一致：main() + assert，直跑无 pytest。
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import orcsy.usage as U
from orcsy.config import AppConfig, UpdateConfig, LLMConfig
from orcsy.scheduler import Scheduler
from orcsy.usage import UsageStore, get_usage_store, init_usage_store
from orcsy.web import AppState


def check_record_and_summary() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="usage-"))
    try:
        st = UsageStore(tmp / "usage.jsonl")
        st.record("proj-a", "T1", "done", 5, 1000, 200, "deepseek-chat")
        st.record("proj-a", "T2", "blocked", 3, 500, 80, "deepseek-chat")
        st.record("proj-b", "T3", "done", 8, 4000, 900, "glm-4-plus")
        s = st.summary()
        assert s["total"] == {"tasks": 3, "turns": 16,
                              "prompt_tokens": 5500, "completion_tokens": 1180,
                              "cached_tokens": 0, "cache_write_tokens": 0}, s["total"]
        # 项目聚合按总 tokens 降序
        assert [p["name"] for p in s["projects"]] == ["proj-b", "proj-a"]
        pa = s["projects"][1]
        assert pa["tasks"] == 2 and pa["turns"] == 8
        assert pa["prompt_tokens"] == 1500 and pa["completion_tokens"] == 280
        assert pa["last_at"], "应带最近使用时间"
        # 最近记录倒序、上限 20
        assert [r["task_id"] for r in s["recent"]] == ["T3", "T2", "T1"]
        # None/脏值安全
        st.record("proj-c", "T4", "done", None, None, None, "")
        s2 = st.summary()
        assert s2["total"]["tasks"] == 4 and s2["total"]["turns"] == 16
        print("ok: record/summary（总体/项目降序/倒序最近/脏值安全）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_recent_excludes_review() -> None:
    """最近记录任务与审查同框（kind 区分），脏 kind 兼容；
    review 的越界 outcome（旧开发态写的 done）已在 summary 归位为 pass。"""
    tmp = Path(tempfile.mkdtemp(prefix="usage-recent-"))
    try:
        st = UsageStore(tmp / "usage.jsonl")
        st.record("p", "T1", "done", 2, 100, 10, "m")
        st.record("p", "T1", "pass", 1, 50, 5, "m", kind="review")
        st.record("p", "T2", "blocked", 3, 200, 20, "m")
        s = st.summary()
        # 同框：最近记录含任务+审查（新在前），与角色聚合互补
        assert [r["task_id"] for r in s["recent"]] == ["T2", "T1", "T1"], s["recent"]
        kinds = [(r.get("kind") or "task") for r in s["recent"]]
        assert kinds == ["task", "review", "task"], kinds
        assert [r["outcome"] for r in s["recent"]] == ["blocked", "pass", "done"]
        # review 消耗仍进总额/角色聚合
        assert s["total"]["tasks"] == 3
        assert any(r["role"] == "review" for r in s["roles"]), s["roles"]
        print("ok: recent 任务与审查同框（kind 分轨，badge 词汇不混用）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_member_aggregation() -> None:
    """项目小组成员明细：同角色多成员的用量按 agent_name 细分，
    审查消耗归属触发它的成员（role/agent_name 记被审查任务的执行者）。"""
    tmp = Path(tempfile.mkdtemp(prefix="usage-member-"))
    try:
        st = UsageStore(tmp / "usage.jsonl")
        # backend 角色两个成员
        st.record("p", "T1", "done", 5, 1000, 200, "m",
                  role="backend", agent_name="小明")
        st.record("p", "T2", "blocked", 3, 500, 80, "m",
                  role="backend", agent_name="小红")
        # 小明触发的审查（kind=review，归属小明的 executor）
        st.record("p", "T1", "pass", 2, 300, 50, "m",
                  kind="review", role="backend", agent_name="小明")
        # 无成员名的旧记录（solo / 历史数据）：只进角色行不进成员明细
        st.record("p", "T3", "done", 1, 100, 10, "m")
        s = st.summary()
        backend = next(r for r in s["roles"] if r["role"] == "backend")
        assert backend["tasks"] == 3 and backend["prompt_tokens"] == 1800, backend
        members = {m["agent"]: m for m in backend["members"]}
        assert set(members) == {"小明", "小红"}, members
        # 小明 = 执行 1000+200 加审查 300+50
        assert members["小明"]["tasks"] == 2
        assert members["小明"]["prompt_tokens"] == 1300
        assert members["小明"]["completion_tokens"] == 250
        assert members["小红"]["tasks"] == 1 and members["小红"]["prompt_tokens"] == 500
        # solo 记录无 agent_name → 角色行有数据但 members 为空
        solo = next(r for r in s["roles"] if r["role"] == "solo")
        assert solo["tasks"] == 1 and solo.get("members") == [], solo
        print("ok: 成员明细聚合（同角色多成员细分 + 审查归属执行成员）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_review_outcome_normalized() -> None:
    """历史脏数据兼容：kind=review 但 outcome 越界（如旧开发态写的 done）
    归位为 pass，不再污染聚合与角色统计。"""
    import json as _json
    tmp = Path(tempfile.mkdtemp(prefix="usage-dirty-"))
    try:
        f = tmp / "usage.jsonl"
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(_json.dumps({
                "ts": time.time(), "at": "2026-11-08 16:27", "project": "p",
                "task_id": "T1", "outcome": "done", "turns": 7,
                "prompt_tokens": 100, "completion_tokens": 10,
                "model": "m", "kind": "review"}) + "\n")
        st = UsageStore(f)
        s = st.summary()
        # 角色聚合里该记录仍算 review，outcome 已归位 pass（badge 词汇干净）
        assert s["total"]["tasks"] == 1
        assert any(r["role"] == "review" for r in s["roles"]), s["roles"]
        assert all(str(r.get("kind") or "task") != "review"
                   or r["outcome"] in ("pass", "fail", "error", "skipped")
                   for r in s["recent"])
        print("ok: review 记录越界 outcome 归位为 pass（历史脏数据兼容）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_days_bucket() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="usage-days-"))
    try:
        st = UsageStore(tmp / "usage.jsonl")
        st.record("p", "T1", "done", 1, 100, 10, "m")
        s = st.summary(days=14)
        assert len(s["days"]) == 14, "近 14 天窗口含零值天"
        today = time.strftime("%Y-%m-%d")
        last = s["days"][-1]
        assert last["date"] == today and last["tasks"] == 1
        assert last["prompt_tokens"] == 100 and last["completion_tokens"] == 10
        assert all(d["tasks"] == 0 for d in s["days"][:-1])
        # 昨天的记录落进昨天的桶（直接改内存条目 ts 模拟）
        st._entries[0]["ts"] -= 86400
        st._entries[0]["at"] = time.strftime("%Y-%m-%d %H:%M",
                                             time.localtime(st._entries[0]["ts"]))
        s = st.summary(days=14)
        assert s["days"][-2]["tasks"] == 1 and s["days"][-1]["tasks"] == 0
        print("ok: 逐日分桶（14 天窗口/零值天/跨天归桶）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_persistence_and_truncation() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="usage-persist-"))
    path = tmp / "logs" / "usage.jsonl"
    try:
        st = UsageStore(path)
        for i in range(3):
            st.record("p", f"T{i}", "done", 1, 10, 5, "m")
        assert path.is_file(), "应自动创建 logs 目录并落盘"
        # 重载：新实例从盘读回
        st2 = UsageStore(path)
        assert st2.summary()["total"]["tasks"] == 3
        # 脏行容忍
        with open(path, "a", encoding="utf-8") as f:
            f.write("{半行损坏\nnot json\n")
        st3 = UsageStore(path)
        assert st3.summary()["total"]["tasks"] == 3, "脏行应跳过不炸"
        # 截断：上限内只保留最新
        old_max = U._MAX_ENTRIES
        U._MAX_ENTRIES = 5
        try:
            st4 = UsageStore(tmp / "trunc.jsonl")
            for i in range(8):
                st4.record("p", f"T{i}", "done", 1, 1, 1, "m")
            s = st4.summary()
            assert s["total"]["tasks"] == 5
            assert [r["task_id"] for r in s["recent"]][0] == "T7"  # recent 倒序，最新在前
            assert [r["task_id"] for r in s["recent"]][-1] == "T3"  # 最旧的 T0~T2 已截断
            # 盘上同步截断
            st5 = UsageStore(tmp / "trunc.jsonl")
            assert st5.summary()["total"]["tasks"] == 5
        finally:
            U._MAX_ENTRIES = old_max
        print("ok: 持久化重载/脏行容忍/超上限截断（内存+磁盘同步）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_singleton_and_web() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="usage-web-"))
    try:
        cfg_file = tmp / "config.yaml"
        cfg_file.write_text("llm: {}\n", encoding="utf-8")
        cfg = AppConfig(
        update=UpdateConfig(auto_check=False),  # 测试不触发后台更新检查
            llm=LLMConfig(api_key="fake", base_url="http://localhost:9", model="fake"),
            source_path=cfg_file)
        # init 幂等 + 路径锚定到配置目录 logs/
        st = init_usage_store(cfg)
        assert st is init_usage_store(cfg)
        assert st.path == tmp / "logs" / "usage.jsonl"
        st.record("webproj", "T9", "done", 4, 777, 88, "fake")
        # AppState 曝光：full_state.usage 与台账一致
        state = AppState(cfg, Scheduler(cfg))
        u = state.full_state()["usage"]
        assert u["total"]["tasks"] == 1
        assert u["projects"][0]["name"] == "webproj"
        assert u["projects"][0]["prompt_tokens"] == 777
        assert u["recent"][0]["task_id"] == "T9"
        assert len(u["days"]) == 84  # 热力图窗口：12 周逐日（含零值天）
        # get_usage_store 返回同一单例
        assert get_usage_store() is st
        print("ok: 单例锚定配置目录 + full_state.usage 曝光")
    finally:
        # 还原单例，避免污染同进程其它测试
        U._STORE = None
        shutil.rmtree(tmp, ignore_errors=True)


def check_role_entries_match_aggregate() -> None:
    """角色展开明细与聚合行同口径：review 桶必须能取到明细且合计一致。

    历史 bug：看板角色行展开走 /api/runs 按 role=review 过滤，而 runlog
    台账压根没有 review 这个 role 值 → 聚合行有数、展开永远「暂无运行记录」。
    """
    import orcsy.web as W
    tmp = Path(tempfile.mkdtemp(prefix="usage-role-entries-"))
    try:
        st = UsageStore(tmp / "usage.jsonl")
        # 无归属成员的审查 → review 桶
        st.record("p", "T1", "pass", 2, 300, 50, "m", kind="review")
        st.record("p", "T2", "error", 1, 100, 20, "m", kind="review")
        # 有归属成员的审查 → 并入该成员的角色行，不进 review 桶
        st.record("p", "T3", "pass", 3, 500, 60, "m",
                  kind="review", role="backend", agent_name="小明")
        # solo 执行
        st.record("p", "T4", "done", 1, 80, 8, "m")
        s = st.summary(days=84)
        review_row = next(r for r in s["roles"] if r["role"] == "review")
        ents = st.role_entries("review", 30)
        assert review_row["tasks"] == len(ents) == 2, (review_row, ents)
        assert sum(e["prompt_tokens"] for e in ents) == review_row["prompt_tokens"]
        assert sum(e["completion_tokens"] for e in ents) == review_row["completion_tokens"]
        assert all(e["kind"] == "review" for e in ents)
        # 每个角色的明细合计都必须与该角色聚合行一致（含 solo / backend）
        for row in s["roles"]:
            es = st.role_entries(row["role"], 500)
            assert len(es) == row["tasks"], (row["role"], len(es), row["tasks"])
            assert sum(e["prompt_tokens"] for e in es) == row["prompt_tokens"], row["role"]
        # 空角色不炸
        assert st.role_entries("", 30) == [] and st.role_entries("nope", 30) == []

        # Web 层接口：AppState.usage_role_entries 走同一台账
        U._STORE = st  # 绕开 init_usage_store 的配置路径锚定
        state = AppState.__new__(AppState)
        out = state.usage_role_entries({"role": "review", "limit": 30})
        assert out["ok"] and len(out["entries"]) == 2, out
        try:
            state.usage_role_entries({})
            raise AssertionError("缺少 role 应报 ValueError")
        except ValueError:
            pass
        print("ok: 角色展开明细与聚合行同口径（含 review 桶）")
    finally:
        U._STORE = None
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    check_record_and_summary()
    check_recent_excludes_review()
    check_review_outcome_normalized()
    check_member_aggregation()
    check_role_entries_match_aggregate()
    check_days_bucket()
    check_persistence_and_truncation()
    check_singleton_and_web()
    print("\n模型用量台账自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
