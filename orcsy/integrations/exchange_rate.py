"""美元 → 人民币汇率的自动获取（预算硬闸里美元单价折算用）。

- 汇率来源（依次尝试）：
  1. 中国货币网（中国外汇交易中心）的人民币汇率中间价——国内访问最快、数据权威、
     免密钥。该地址是网站内部的数据接口而不是正式开放的 API，将来可能变更，
     所以必须保留回退；
  2. jsDelivr CDN 上的 currency-api——美元兑人民币市场价，免密钥，作为备用源。
- ``budget.usd_to_cny_source``：``auto``（缺省，自动获取）/ ``manual``（只用手动填的值）。
- 生效规则：缓存 24 小时内直接使用；过期后在首次使用时重新获取；
  获取失败时先用过期缓存，没有缓存再回退到手动值 ``budget.usd_to_cny``；
  失败后 1 小时内不重试，避免来源不可用时拖慢每次模型调用的预算检查。
- 缓存落在 ``<配置目录>/state/exchange_rate.json``，跨重启保留。
- 预算闸门与用量指标只读内存缓存，不做网络 IO；网络获取只发生在缓存过期后的
  首次使用、应用启动时的后台预取，或用户在看板点「立即更新」。
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from orcsy.runtime.logging_setup import get_logger
from orcsy.security.egress import EgressDenied
from orcsy.security.egress import check as egress_check

log = get_logger("exchange_rate")

USER_AGENT = "orcsy-exchange-rate/1"
STATE_FILENAME = "exchange_rate.json"
FRESH_SECONDS = 24 * 3600      # 缓存有效期：中间价每个工作日公布一次，一天取一次足够
RETRY_SECONDS = 3600           # 获取失败后多久才重试
FETCH_TIMEOUT = 6.0            # 单个来源的超时；两个来源都不可用最多阻塞十几秒
RATE_MIN, RATE_MAX = 0.01, 100_000.0

CHINAMONEY_URL = "https://www.chinamoney.com.cn/r/cms/www/chinamoney/data/fx/ccpr.json"
JSDELIVR_URL = ("https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest"
                "/v1/currencies/usd.json")
# 顺序即优先级；出网白名单按 SOURCE_URLS 自动放行
SOURCES: tuple[dict[str, str], ...] = (
    {"key": "chinamoney", "label": "中国货币网中间价", "url": CHINAMONEY_URL},
    {"key": "jsdelivr", "label": "jsDelivr 汇率数据", "url": JSDELIVR_URL},
)
SOURCE_URLS: tuple[str, ...] = tuple(s["url"] for s in SOURCES)
SOURCE_AUTO, SOURCE_MANUAL = "auto", "manual"
VALID_SOURCES = (SOURCE_AUTO, SOURCE_MANUAL)


class RateFetchError(RuntimeError):
    """全部汇率来源都不可用。"""


# ---- 解析：各来源响应 → USD/CNY ----

def parse_chinamoney(data: Any) -> float:
    """中国货币网中间价：records 里 vrtEName 为 USD/CNY 的 price（字符串）。"""
    records = (data or {}).get("records") if isinstance(data, dict) else None
    if not isinstance(records, list):
        raise ValueError("响应缺少 records")
    for rec in records:
        if isinstance(rec, dict) and str(rec.get("vrtEName") or "").upper() == "USD/CNY":
            return float(str(rec.get("price") or "").strip())
    raise ValueError("未找到 USD/CNY 中间价")


def parse_jsdelivr(data: Any) -> float:
    """jsDelivr currency-api：{"date": ..., "usd": {"cny": ...}}。"""
    usd = data.get("usd") if isinstance(data, dict) else None
    if not isinstance(usd, dict) or "cny" not in usd:
        raise ValueError("响应缺少 usd.cny")
    return float(usd["cny"])


_PARSERS: dict[str, Callable[[Any], float]] = {
    "chinamoney": parse_chinamoney, "jsdelivr": parse_jsdelivr}


def _http_get_json(url: str, timeout: float) -> Any:
    """GET 并解析 JSON：出网白名单校验、传输层抖动重试一次；失败转 RateFetchError。"""
    try:
        egress_check(url, purpose="exchange_rate")
    except EgressDenied as e:
        raise RateFetchError(f"出网白名单拒绝：{e}") from e
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    last: Exception | None = None
    for attempt in range(2):
        try:
            resp = httpx.get(url, headers=headers, timeout=timeout)
        except httpx.HTTPError as e:
            last = e
            if attempt == 0 and isinstance(e, httpx.TransportError):
                time.sleep(0.5)
                continue
            break
        else:
            if resp.status_code != 200:
                raise RateFetchError(f"HTTP {resp.status_code}")
            try:
                return resp.json()
            except ValueError as e:
                raise RateFetchError("响应不是 JSON") from e
    raise RateFetchError(f"请求失败：{type(last).__name__ if last else '未知错误'}")


# ---- 模块级状态（与 budget/usage 同风格的单例） ----

_LOCK = threading.Lock()          # 保护 _CACHE 的读写
_FETCH_LOCK = threading.Lock()   # 同一时刻只允许一个线程做网络获取
_CACHE: dict[str, Any] = {}
_LOADED = False
_BG_STARTED = False
_STATE_DIR: Path | str | None = None   # 测试可注入
_FETCHER: Callable[[str, float], Any] | None = None  # 测试可注入（返回已解析的 JSON）


def configure(*, state_dir: Path | str | None = None,
              fetcher: Callable[[str, float], Any] | None = None) -> None:
    """测试注入：状态目录与替代抓取函数。只覆盖显式传入的项，传 None 不清空已有设置。"""
    global _STATE_DIR, _FETCHER
    if state_dir is not None:
        _STATE_DIR = state_dir
    if fetcher is not None:
        _FETCHER = fetcher


def reset() -> None:
    """清空内存缓存与启动标记（测试隔离用）。"""
    global _CACHE, _LOADED, _BG_STARTED
    with _LOCK:
        _CACHE = {}
        _LOADED = False
        _BG_STARTED = False


def clear_overrides() -> None:
    """清除测试注入的目录与抓取函数（测试收尾用）。"""
    global _STATE_DIR, _FETCHER
    _STATE_DIR = None
    _FETCHER = None


def _state_path() -> Path:
    if _STATE_DIR is not None:
        return Path(_STATE_DIR) / STATE_FILENAME
    from orcsy.runtime.budget import (
        get_budget_store,  # 延迟导入：budget 会反向依赖本模块  # 延迟导入：budget 会反向依赖本模块
    )
    return get_budget_store().state_dir / STATE_FILENAME


def _load_unlocked() -> None:
    global _CACHE, _LOADED
    if _LOADED:
        return
    _LOADED = True
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(data, dict) and data.get("rate") and data.get("source"):
        _CACHE = data


def _save_unlocked() -> None:
    try:
        path = _state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(_CACHE, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        log.warning("汇率缓存写盘失败（忽略）")


def _view(cache: dict[str, Any], *, stale: bool) -> dict[str, Any]:
    return {"rate": float(cache["rate"]), "source": str(cache.get("source") or ""),
            "label": str(cache.get("label") or ""), "stale": stale,
            "fetched_at": float(cache.get("fetched_at") or 0) or None}


def _budget_cfg(cfg: Any) -> Any:
    """兼容传 AppConfig 或 BudgetConfig（后台预取与部分调用方传整个配置）。"""
    return getattr(cfg, "budget", cfg)


def _sync_default_rate(cfg: Any, rate: Any) -> None:
    """自动获取成功/读到缓存后，把回退值 usd_to_cny 同步为最近一次成功汇率（4 位小数）。

    界面上的数值框与「当前生效汇率」保持一致，避免默认 7.2 与实际 6.7061 并存产生歧义。
    只改内存中的 BudgetConfig；用户保存预算设置时自然写回 config.yaml。
    """
    budget = _budget_cfg(cfg)
    try:
        value = round(float(rate), 4)
    except (TypeError, ValueError):
        return
    if not (RATE_MIN <= value <= RATE_MAX):
        return
    try:
        old = float(getattr(budget, "usd_to_cny", 0) or 0)
    except (TypeError, ValueError):
        old = 0.0
    if abs(old - value) < 1e-9:
        return
    try:
        budget.usd_to_cny = value
    except Exception:  # noqa: BLE001 — 不可变替身时忽略
        pass


def source_mode(cfg: Any) -> str:
    budget = _budget_cfg(cfg)
    mode = str(getattr(budget, "usd_to_cny_source", SOURCE_AUTO) or SOURCE_AUTO).strip().lower()
    return mode if mode in VALID_SOURCES else SOURCE_AUTO


def fetch_rate(timeout: float = FETCH_TIMEOUT) -> dict[str, Any]:
    """依次尝试各来源；全部失败抛 RateFetchError。返回值可直接作为缓存。"""
    errors: list[str] = []
    for src in SOURCES:
        try:
            data = (_FETCHER or _http_get_json)(src["url"], timeout)
            rate = _PARSERS[src["key"]](data)
            if not (RATE_MIN <= rate <= RATE_MAX):
                raise ValueError(f"汇率不在合理范围：{rate}")
            return {"rate": rate, "source": src["key"], "label": src["label"],
                    "fetched_at": time.time(), "failed_at": 0.0}
        except Exception as e:  # noqa: BLE001 — 单个来源的任何异常都落到下一个来源
            errors.append(f"{src['label']}：{e}")
    raise RateFetchError("；".join(errors))


def _try_fetch(timeout: float) -> dict[str, Any] | None:
    """带并发保护的抓取：已有线程在抓时直接返回 None（调用方用现有缓存，不等待）。"""
    if not _FETCH_LOCK.acquire(blocking=False):
        return None
    try:
        return fetch_rate(timeout)
    finally:
        _FETCH_LOCK.release()


def current(cfg: Any, *, allow_fetch: bool = True, force: bool = False,
            timeout: float = FETCH_TIMEOUT) -> dict[str, Any]:
    """当前生效的汇率 → {rate, source, label, stale, fetched_at}。

    manual 模式直接返回手动值。auto 模式：缓存未过期直接用；过期（或 force）时
    尝试获取，失败则用过期缓存，再不行回退手动值。allow_fetch=False 只读缓存，
    供看板展示状态而不触发网络请求。
    """
    global _CACHE
    budget = _budget_cfg(cfg)
    manual_rate = float(getattr(budget, "usd_to_cny", 7.2) or 7.2)
    if source_mode(budget) == SOURCE_MANUAL:
        return {"rate": manual_rate, "source": SOURCE_MANUAL, "label": "手动填写",
                "stale": False, "fetched_at": None}
    now = time.time()
    with _LOCK:
        _load_unlocked()
        cache = dict(_CACHE)
    fetched_at = float(cache.get("fetched_at") or 0)
    fresh = bool(fetched_at) and now - fetched_at < FRESH_SECONDS
    if fresh and not force:
        _sync_default_rate(budget, cache["rate"])
        return _view(cache, stale=False)
    failed_at = float(cache.get("failed_at") or 0)
    cooled = not failed_at or now - failed_at >= RETRY_SECONDS
    if allow_fetch and (force or cooled):
        try:
            fresh_cache = _try_fetch(timeout)
        except RateFetchError as e:
            fresh_cache = None
            with _LOCK:
                cache["failed_at"] = time.time()
                _CACHE = cache
                _save_unlocked()
            log.warning("汇率自动获取失败，%d 秒后重试（继续使用现有汇率）：%s",
                        RETRY_SECONDS, e)
        if fresh_cache:
            with _LOCK:
                _CACHE = fresh_cache
                _save_unlocked()
            _sync_default_rate(budget, fresh_cache["rate"])
            log.info("汇率已更新：1 USD = %.4f CNY（来源：%s）",
                     fresh_cache["rate"], fresh_cache["label"])
            return _view(fresh_cache, stale=False)
    if cache.get("rate"):
        _sync_default_rate(budget, cache["rate"])
        return _view(cache, stale=not fresh)
    # 从未成功获取过：回退到手动填的值
    return {"rate": manual_rate, "source": "fallback", "label": "手动值（自动获取尚未成功）",
            "stale": True, "fetched_at": None}


def effective_usd_to_cny(cfg: Any) -> float:
    """预算闸门与用量指标使用的生效汇率（热路径：只读内存缓存，过期才触网）。"""
    return float(current(cfg)["rate"])


def refresh_now(cfg: Any) -> dict[str, Any]:
    """看板「立即更新」：强制重新获取；失败时照常回退并在 stale 上体现。"""
    return current(cfg, allow_fetch=True, force=True)


def _refresh_worker(cfg: Any) -> None:
    try:
        current(cfg, allow_fetch=True, force=False)
    except Exception:  # noqa: BLE001 — 预取失败不影响启动
        log.warning("启动时预取汇率失败（忽略）", exc_info=True)


def start_background_refresh(cfg: Any) -> threading.Thread | None:
    """应用启动后在后台预取一次汇率（仅 auto 模式；每个进程只启动一次）。"""
    global _BG_STARTED
    if source_mode(cfg) != SOURCE_AUTO:
        return None
    with _LOCK:
        if _BG_STARTED:
            return None
        _BG_STARTED = True
    thread = threading.Thread(target=_refresh_worker, args=(cfg,),
                              name="exchange-rate-refresh", daemon=True)
    thread.start()
    return thread


__all__ = [
    "CHINAMONEY_URL", "JSDELIVR_URL", "SOURCE_AUTO", "SOURCE_MANUAL", "SOURCES",
    "SOURCE_URLS", "VALID_SOURCES", "RateFetchError",
    "clear_overrides", "configure", "current", "effective_usd_to_cny", "fetch_rate",
    "parse_chinamoney", "parse_jsdelivr", "refresh_now", "reset",
    "source_mode", "start_background_refresh",
]
