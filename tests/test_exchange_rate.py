"""美元→人民币汇率自动获取自检（预算硬闸的美元单价折算用）。

全程用注入的假抓取函数与临时状态目录，不触网、不写真实状态文件。

运行：uv run python tests/test_exchange_rate.py
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import types
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

import orcsy.integrations.exchange_rate as X  # noqa: E402
from orcsy.config import AppConfig, BudgetConfig, LLMConfig, RunLogConfig, UpdateConfig, load_config, save_config  # noqa: E402
from orcsy.runtime.scheduler import Scheduler  # noqa: E402
from orcsy.security.egress import _collect_urls  # noqa: E402
from orcsy.web import AppState  # noqa: E402
from orcsy.web.settings_service import save_settings  # noqa: E402

_CHINA_BODY = {"head": {"rep_code": "200"}, "records": [
    {"vrtName": "欧元/人民币", "vrtEName": "EUR/CNY", "price": "7.8000"},
    {"vrtName": "美元/人民币", "vrtEName": "USD/CNY", "price": "7.1234"}]}
_JSDELIVR_BODY = {"date": "2026-12-15", "usd": {"cny": 7.05}}


class FakeFetcher:
    """按 URL 路由的假抓取函数；可让指定来源失败并统计调用次数。"""

    def __init__(self, *, china=object(), jsdelivr=object()) -> None:
        self.responses = {X.CHINAMONEY_URL: china, X.JSDELIVR_URL: jsdelivr}
        self.calls: list[str] = []

    def __call__(self, url: str, timeout: float):
        self.calls.append(url)
        body = self.responses[url]
        if isinstance(body, Exception):
            raise body
        return body


def _use(fetcher: FakeFetcher, td: str) -> None:
    X.configure(state_dir=Path(td) / "state", fetcher=fetcher)
    X.reset()


def _cfg(**kw) -> BudgetConfig:
    return BudgetConfig(usd_to_cny=7.2, usd_to_cny_source="auto", **kw)


def _expect_error(fn, *args, needle: str = "", **kw) -> str:
    args = list(args)
    if not needle and len(args) >= 2 and isinstance(args[-1], str):
        needle = args.pop()
    try:
        fn(*args, **kw)
    except Exception as e:  # noqa: BLE001
        assert needle in str(e), f"错误信息应含 {needle!r}：{e}"
        return str(e)
    raise AssertionError(f"应被拒绝：{needle}")


def _url_of(source_key: str) -> str:
    return next(s["url"] for s in X.SOURCES if s["key"] == source_key)


def _raises(fn, arg) -> str:
    try:
        fn(arg)
    except (ValueError, TypeError) as e:
        return str(e)
    raise AssertionError(f"应抛错：{arg!r}")


# ---------- 1. 解析 ----------

def check_parsers() -> None:
    assert X.parse_chinamoney(_CHINA_BODY) == 7.1234
    assert X.parse_jsdelivr(_JSDELIVR_BODY) == 7.05
    for bad in ({}, {"records": []}, {"records": [{"vrtEName": "EUR/CNY", "price": "1"}]},
                {"records": [{"vrtEName": "USD/CNY"}]}, None):
        assert _raises(X.parse_chinamoney, bad)
    for bad in ({}, {"usd": {}}, {"usd": {"cny": "abc"}}, {"eur": {"cny": 1}}, None):
        assert _raises(X.parse_jsdelivr, bad)
    print("① 解析：中国货币网按 USD/CNY 取价、jsDelivr 取 usd.cny，缺字段或非法值报错 ✅")


# ---------- 2. 来源顺序与失败 ----------

def check_fetch_order() -> None:
    with tempfile.TemporaryDirectory() as td:
        # 主源可用：不碰备用源
        f = FakeFetcher(china=_CHINA_BODY, jsdelivr=RuntimeError("不该被调用"))
        _use(f, td)
        r = X.fetch_rate()
        assert r["source"] == "chinamoney" and r["rate"] == 7.1234
        assert f.calls == [X.CHINAMONEY_URL], f.calls
        # 主源失败 → 自动改用备用源
        f = FakeFetcher(china=RuntimeError("连接超时"), jsdelivr=_JSDELIVR_BODY)
        _use(f, td)
        r = X.fetch_rate()
        assert r["source"] == "jsdelivr" and r["rate"] == 7.05
        assert f.calls == [X.CHINAMONEY_URL, X.JSDELIVR_URL]
        # 两个都失败：报错信息点名两个来源
        f = FakeFetcher(china=RuntimeError("超时"), jsdelivr=ValueError("响应缺少 usd.cny"))
        _use(f, td)
        msg = _expect_error(X.fetch_rate, needle="jsDelivr")
        assert "中国货币网" in msg and "超时" in msg
        # 汇率数值不合理视为该来源失败
        f = FakeFetcher(china={"records": [{"vrtEName": "USD/CNY", "price": "0"}]},
                        jsdelivr=_JSDELIVR_BODY)
        _use(f, td)
        assert X.fetch_rate()["source"] == "jsdelivr"
    print("② 来源顺序：主源优先、主源失败转备用、全失败报错、异常数值弃用 ✅")


# ---------- 3. 自动模式：回退、缓存、退避 ----------

def check_auto_mode() -> None:
    with tempfile.TemporaryDirectory() as td:
        # 从未成功且全部失败 → 回退手动值，并标记「尚未成功」
        f = FakeFetcher(china=RuntimeError("down"), jsdelivr=RuntimeError("down"))
        _use(f, td)
        info = X.current(_cfg())
        assert info["rate"] == 7.2 and info["source"] == "fallback" and info["stale"] is True
        assert len(f.calls) == 2
        # 失败退避：1 小时内不再重试
        X.current(_cfg())
        assert len(f.calls) == 2, "退避期内不应重试"
        # 退避期过后重试成功 → 使用新汇率并落盘；回退值同步为最近一次成功汇率
        X._CACHE["failed_at"] = time.time() - X.RETRY_SECONDS - 1
        good = FakeFetcher(china=_CHINA_BODY)
        X.configure(fetcher=good)
        cfg_sync = _cfg()
        assert cfg_sync.usd_to_cny == 7.2
        info = X.current(cfg_sync)
        assert info["rate"] == 7.1234 and info["source"] == "chinamoney" and not info["stale"]
        assert cfg_sync.usd_to_cny == 7.1234, "自动获取成功后默认回退值应同步为新汇率"
        state_file = Path(td) / "state" / X.STATE_FILENAME
        saved = json.loads(state_file.read_text(encoding="utf-8"))
        assert saved["rate"] == 7.1234 and saved["source"] == "chinamoney"
        # 24 小时内直接用缓存，不再触网
        calls = len(good.calls)
        assert X.current(_cfg())["rate"] == 7.1234
        assert len(good.calls) == calls, "缓存有效期内不应重新获取"
        # allow_fetch=False：只读缓存，绝不触网
        X._CACHE["fetched_at"] = time.time() - X.FRESH_SECONDS - 10   # 标成过期
        view = X.current(_cfg(), allow_fetch=False)
        assert view["rate"] == 7.1234 and view["stale"] is True
        assert len(good.calls) == calls
        # 过期 + 获取失败 → 继续用过期值（stale=True），并记录失败时间
        bad = FakeFetcher(china=RuntimeError("down"), jsdelivr=RuntimeError("down"))
        X.configure(fetcher=bad)
        view = X.current(_cfg())
        assert view["rate"] == 7.1234 and view["stale"] is True
        assert X._CACHE["failed_at"] > 0
        assert len(bad.calls) == 2
        # 强制更新不受退避限制：成功后恢复新鲜
        X.configure(fetcher=good)
        view = X.refresh_now(_cfg())
        assert view["rate"] == 7.1234 and not view["stale"]
        assert X.effective_usd_to_cny(_cfg()) == 7.1234
    print("③ 自动模式：失败回退手动值、成功落盘、有效期免触网、过期续用、强制更新 ✅")


# ---------- 4. 手动模式与跨重启缓存 ----------

def check_manual_and_persistence() -> None:
    with tempfile.TemporaryDirectory() as td:
        f = FakeFetcher(china=_CHINA_BODY)
        _use(f, td)
        info = X.current(BudgetConfig(usd_to_cny=6.9, usd_to_cny_source="manual"))
        assert info["rate"] == 6.9 and info["source"] == "manual" and not info["stale"]
        assert f.calls == [], "手动模式绝不触网"
        assert X.effective_usd_to_cny(BudgetConfig(usd_to_cny=6.9, usd_to_cny_source="manual")) == 6.9
        assert X.start_background_refresh(BudgetConfig(usd_to_cny_source="manual")) is None
        assert X.refresh_now(BudgetConfig(usd_to_cny=6.9, usd_to_cny_source="manual"))["rate"] == 6.9
        # 跨重启：内存清空后从状态文件恢复，不触网；同时把回退值同步为缓存汇率
        X.refresh_now(_cfg())
        X.reset()                       # 模拟进程重启
        assert X._CACHE == {}
        f.calls.clear()
        cfg_after = _cfg()
        assert X.current(cfg_after)["rate"] == 7.1234
        assert f.calls == [], "重启后应从缓存恢复，而不是重新获取"
        assert cfg_after.usd_to_cny == 7.1234, "缓存恢复时也应同步回退值"
        # 状态文件损坏：当作没有缓存
        (Path(td) / "state" / X.STATE_FILENAME).write_text("{not json", encoding="utf-8")
        X.reset()
        info = X.current(_cfg(), allow_fetch=False)
        assert info["source"] == "fallback" and info["rate"] == 7.2
    print("④ 手动模式不触网、缓存跨重启恢复、损坏缓存安全回退 ✅")


# ---------- 5. 预算闸门与出网白名单 ----------

def check_budget_and_egress() -> None:
    from orcsy.runtime.budget import BudgetStore, BudgetTracker
    with tempfile.TemporaryDirectory() as td:
        # 自动汇率 7.0：美元模型按 7.0 折算；人民币模型不触发汇率获取
        f = FakeFetcher(china={"records": [{"vrtEName": "USD/CNY", "price": "7.0000"}]})
        _use(f, td)
        cfg = _cfg(enabled=False, prices={
            "gpt": {"prompt": 1.25, "completion": 0, "currency": "usd"},
            "ds": {"prompt": 1.0, "completion": 0}})
        tr = BudgetTracker("p", "T", config=cfg, store=BudgetStore(Path(td) / "bstate"))
        tr.record("ds", 1_000_000, 0)
        assert tr.cost_cny == 1.0 and f.calls == [], "人民币单价不应触发汇率获取"
        tr.record("gpt", 1_000_000, 0)
        assert tr.cost_cny == 1.0 + 1.25 * 7.0, tr.cost_cny
        assert len(f.calls) == 1
        # 手动汇率：按手动值折算
        tr2 = BudgetTracker("p", "T2", config=BudgetConfig(
            usd_to_cny=8.0, usd_to_cny_source="manual",
            prices={"gpt": {"prompt": 1.25, "completion": 0, "currency": "usd"}}),
            store=BudgetStore(Path(td) / "bstate"))
        tr2.record("gpt", 1_000_000, 0)
        assert tr2.cost_cny == 10.0
        # 出网白名单：自动模式放行两个来源，手动模式不放行
        auto = types.SimpleNamespace(llm=None, review=None, agent_profiles={}, update=None,
                                     alerts=None, projects=[],
                                     budget=BudgetConfig(usd_to_cny_source="auto"))
        manual = types.SimpleNamespace(llm=None, review=None, agent_profiles={}, update=None,
                                       alerts=None, projects=[],
                                       budget=BudgetConfig(usd_to_cny_source="manual"))
        urls = _collect_urls(auto)
        assert X.CHINAMONEY_URL in urls and X.JSDELIVR_URL in urls
        assert X.CHINAMONEY_URL not in _collect_urls(manual)
        # 后台预取：自动模式只启动一次；手动模式不启动
        # （先清掉本组前面步骤留下的新鲜缓存，否则预取会因缓存有效而正确地不联网）
        (Path(td) / "state" / X.STATE_FILENAME).unlink(missing_ok=True)
        X.reset()
        f.calls.clear()
        t1 = X.start_background_refresh(_cfg())
        assert t1 is not None
        t1.join(timeout=5)
        assert X.start_background_refresh(_cfg()) is None, "同一进程只启动一次"
        assert f.calls == [X.CHINAMONEY_URL], f.calls
    print("⑤ 闸门按生效汇率折算、人民币单价免触网、出网白名单、后台预取单次启动 ✅")


# ---------- 6. 配置与设置保存 ----------

def check_config_and_settings() -> None:
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "config.yaml"
        base = {"llm": {"provider": "openai", "api_key": "k",
                        "base_url": "https://a/v1", "model": "m"}}

        def _load(budget: dict) -> AppConfig:
            path.write_text(yaml.safe_dump({**base, "budget": budget}), encoding="utf-8")
            return load_config(path, require_api_key=False)

        assert _load({}).budget.usd_to_cny_source == "auto", "缺省自动获取"
        cfg = _load({"usd_to_cny_source": "Manual", "usd_to_cny": 6.8})
        assert cfg.budget.usd_to_cny_source == "manual" and cfg.budget.usd_to_cny == 6.8
        _expect_error(_load, {"usd_to_cny_source": "online"}, needle="只能是 auto 或 manual")
        cfg.source_path = path
        save_config(cfg)
        once = path.read_bytes()
        cfg2 = load_config(path, require_api_key=False)
        cfg2.source_path = path
        save_config(cfg2)
        assert path.read_bytes() == once, "往返字节稳定"
        assert b"usd_to_cny_source: manual" in once

        cfg_file = Path(td) / "settings.yaml"
        cfg_file.write_text("llm: {}\n", encoding="utf-8")
        app = AppConfig(update=UpdateConfig(auto_check=False),
                        llm=LLMConfig(api_key="k", base_url="http://localhost:9", model="m"),
                        runlog=RunLogConfig(enabled=True), source_path=cfg_file)
        state = AppState(app, Scheduler(app))
        save_settings(state, {"budget": {"usd_to_cny_source": "manual", "usd_to_cny": 6.75}})
        assert state.config.budget.usd_to_cny_source == "manual"
        assert state.config.budget.usd_to_cny == 6.75
        save_settings(state, {"budget": {"usd_to_cny_source": "auto"}})
        assert state.config.budget.usd_to_cny_source == "auto"
        assert state.config.budget.usd_to_cny == 6.75, "未重填的手动值保持不变"
        _expect_error(save_settings, state, {"budget": {"usd_to_cny_source": "online"}},
                      needle="汇率来源")
    print("⑥ 配置：缺省自动、大小写归一、非法拒绝、往返稳定、设置保存保留手动值 ✅")


def check_default_rate_sync() -> None:
    """自动获取成功后 usd_to_cny 同步为最近一次成功汇率；手动模式/失败不动。"""
    with tempfile.TemporaryDirectory() as td:
        f = FakeFetcher(china={"records": [{"vrtEName": "USD/CNY", "price": "6.7061"}]})
        _use(f, td)
        cfg = BudgetConfig(usd_to_cny=7.2, usd_to_cny_source="auto")
        info = X.current(cfg)
        assert info["rate"] == 6.7061 and cfg.usd_to_cny == 6.7061
        # AppConfig 形态也要识别 budget 子对象（后台预取传的是整个配置）
        app = types.SimpleNamespace(
            budget=BudgetConfig(usd_to_cny=7.2, usd_to_cny_source="auto"))
        assert X.source_mode(app) == "auto"
        info = X.current(app)
        assert info["rate"] == 6.7061 and app.budget.usd_to_cny == 6.7061
        app_manual = types.SimpleNamespace(
            budget=BudgetConfig(usd_to_cny=7.2, usd_to_cny_source="manual"))
        assert X.source_mode(app_manual) == "manual"
        assert X.start_background_refresh(app_manual) is None
        assert X.current(app_manual)["source"] == "manual"
        assert app_manual.budget.usd_to_cny == 7.2, "手动模式不得改写手动值"
        # 从未成功 + 获取失败：保留默认值不变
        X.reset()
        (Path(td) / "state" / X.STATE_FILENAME).unlink(missing_ok=True)
        bad = FakeFetcher(china=RuntimeError("down"), jsdelivr=RuntimeError("down"))
        X.configure(fetcher=bad)
        cfg_fail = BudgetConfig(usd_to_cny=7.2, usd_to_cny_source="auto")
        info = X.current(cfg_fail)
        assert info["source"] == "fallback" and cfg_fail.usd_to_cny == 7.2
    print("⑦ 自动汇率成功后 usd_to_cny 同步为最近汇率；手动/失败不改写；AppConfig 形态兼容 ✅")


def main() -> int:
    try:
        check_parsers()
        check_fetch_order()
        check_auto_mode()
        check_manual_and_persistence()
        check_budget_and_egress()
        check_config_and_settings()
        check_default_rate_sync()
    finally:
        X.clear_overrides()
        X.reset()
    print("\n汇率自动获取全部自检通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
