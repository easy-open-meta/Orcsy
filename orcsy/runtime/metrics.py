"""成本/质量/返工闭环指标（OBS-01）：从运行台账、用量台账与任务快照聚合。

口径（v1，文档见 docs/design-metrics.md）：
- 任务快照（当前 tasks/ + tasks/done/）：done 数、review_round>0 的返工任务；
- 运行窗口（RunLog 的 started/finished/outcome/review_verdict/commit）：
  吞吐、取消率、审查返工率、P95 执行时长；
- 用量窗口（UsageStore）：prompt/completion/cached tokens 与按单价表估算的成本；
- 单位合格补丁成本 = 窗口内总成本 / 窗口内 done 运行数。

等待时间（任务创建到首次运行的排队时长）当前任务文件没有 created_at，
v1 记为不可用（null），等任务模型补时间戳后再算。
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from pathlib import Path

from orcsy.runtime.budget import price_cost
from orcsy.tasks.model import parse_task_file

METRICS_VERSION = "obs-2"
DEFINITIONS = {
    "accepted_patch": "运行 outcome=done，且（commit 非空或 review_verdict 为 pass/skipped）；"
                      "满足任一条件即视为可验收补丁",
    "unit_cost_cny": "窗口内总成本（按 budget.prices 的 prompt/completion/cache 单价估算，"
                     "美元单价按 budget.usd_to_cny 折算成人民币）/ 可验收补丁数；未配单价的模型成本记 0",
    "rework_rate": "窗口内 review_verdict=fail 的运行数 / 有审查结论的运行数",
    "cancel_rate": "窗口内 outcome=cancelled 的运行数 / 总运行数",
    "p95_seconds": "窗口内 done 运行的（finished_at - started_at）95 分位",
    "cache_hit_rate": "cached_tokens / prompt_tokens（窗口内用量合计）",
    "waiting_time": "任务 created_at 到该任务首次 run started_at 的平均排队时长；"
                    "旧任务无 created_at 或坏时间戳时不计入样本",
    "manual_revision_minutes": "人工在任务 frontmatter 填写的 manual_revision_minutes 之和 / 样本数；"
                               "系统不自动猜测人工耗时",
    "review_issues": "审查问题总数 / 已核实 / 未核实 / 改动前已存在 / 人工接受·驳回·撤回；"
                     "human_rejection_rate 为人工驳回占已裁决问题的比例；"
                     "evidence_downgraded 为缺少验收标准/证据被降级的条数；"
                     "adoption_rate 为失败轮问题在后续 pass 任务中的占比，"
                     "false_positive_rate 为未核实问题占比（结构性代理，不等同人工判定）",
}


def _avg(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 1) if values else None


def _parse_ts(value: str) -> datetime | None:
    raw = str(value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(raw[:19], fmt)
        except ValueError:
            continue
    return None


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 1)
    pos = (len(ordered) - 1) * max(0.0, min(1.0, pct))
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    frac = pos - low
    return round(ordered[low] * (1 - frac) + ordered[high] * frac, 1)


def _costs(entry: dict, prices: dict, usd_to_cny: float = 7.2) -> tuple[float, float]:
    """一条用量记录的成本 → (人民币计价, 原生美元)；美元单价按汇率折算。"""
    model = str(entry.get("model") or "")
    price = prices.get(model) or prices.get(model.lower()) or {}
    if not isinstance(price, dict):
        return 0.0, 0.0
    return price_cost(price, int(entry.get("prompt_tokens") or 0),
                      int(entry.get("completion_tokens") or 0),
                      int(entry.get("cached_tokens") or 0), usd_to_cny=usd_to_cny)


def _task_snapshot(tasks_dir: Path) -> dict:
    total = done = rework = 0
    created: dict[str, str] = {}
    manual_minutes: list[float] = []
    for path in list(tasks_dir.glob("*.md")) + list((tasks_dir / "done").glob("*.md")):
        try:
            task = parse_task_file(path)
        except Exception:  # noqa: BLE001 — 坏任务文件跳过
            continue
        if getattr(task, "error", ""):
            continue
        total += 1
        created[task.id] = task.created_at
        if task.manual_revision_minutes is not None:
            manual_minutes.append(float(task.manual_revision_minutes))
        if task.status == "done":
            done += 1
            if int(task.review_round or 0) > 0:
                rework += 1
    return {"tasks": total, "done": done, "rework": rework,
            "rework_rate": round(rework / done, 3) if done else 0.0,
            "created": created, "manual_minutes": manual_minutes}


def _waiting_times(runs: list[dict], created: dict[str, str]) -> list[float]:
    """每个任务取窗口内最早一次 run，计算 created_at → started_at 排队时长。"""
    first: dict[str, datetime] = {}
    for run in runs:
        task_id = str(run.get("task_id") or "")
        started = _parse_ts(run.get("started_at", ""))
        if not task_id or started is None:
            continue
        if task_id not in first or started < first[task_id]:
            first[task_id] = started
    out: list[float] = []
    for task_id, started in first.items():
        created_at = _parse_ts(created.get(task_id, ""))
        if created_at is None:
            continue
        delta = (started - created_at).total_seconds()
        if delta >= 0:
            out.append(delta)
    return out


def _window_runs(runs: list[dict], since_ts: float, until_ts: float) -> list[dict]:
    out = []
    for run in runs:
        started = _parse_ts(run.get("started_at", ""))
        if started is None:
            continue
        ts = started.timestamp()
        if since_ts <= ts < until_ts:
            out.append(run)
    return out


def _run_metrics(runs: list[dict]) -> dict:
    total = len(runs)
    done = [r for r in runs if str(r.get("outcome") or "") == "done"]
    cancelled = [r for r in runs if str(r.get("outcome") or "") == "cancelled"]
    reviewed = [r for r in runs if str(r.get("review_verdict") or "") in ("pass", "fail", "error")]
    failed_review = [r for r in reviewed if str(r.get("review_verdict") or "") == "fail"]
    durations: list[float] = []
    for run in done:
        start = _parse_ts(run.get("started_at", ""))
        end = _parse_ts(run.get("finished_at", ""))
        if start and end:
            delta = (end - start).total_seconds()
            if delta >= 0:
                durations.append(delta)
    return {
        "runs": total,
        "done": len(done),
        "cancelled": len(cancelled),
        "cancel_rate": round(len(cancelled) / total, 3) if total else 0.0,
        "reviewed": len(reviewed),
        "review_fail": len(failed_review),
        "review_fail_rate": round(len(failed_review) / len(reviewed), 3) if reviewed else 0.0,
        "p95_seconds": _percentile(durations, 0.95),
    }


def _usage_metrics(entries: list[dict], prices: dict, since_ts: float,
                   until_ts: float, usd_to_cny: float = 7.2) -> dict:
    window = [e for e in entries
              if since_ts <= float(e.get("ts") or 0) < until_ts]
    prompt = sum(int(e.get("prompt_tokens") or 0) for e in window)
    completion = sum(int(e.get("completion_tokens") or 0) for e in window)
    cached = sum(int(e.get("cached_tokens") or 0) for e in window)
    pairs = [_costs(e, prices, usd_to_cny) for e in window]
    return {
        "records": len(window),
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "cached_tokens": cached,
        "cache_hit_rate": round(cached / prompt, 3) if prompt else 0.0,
        "cost_cny": round(sum(p[0] for p in pairs), 4),
        # 原生美元小计（仅对账展示；人民币计价里已含其折算值）
        "cost_usd": round(sum(p[1] for p in pairs), 4),
    }


def _daily_series(all_runs: list[dict], entries: list[dict], prices: dict,
                  since_ts: float, until_ts: float,
                  usd_to_cny: float = 7.2) -> list[dict]:
    """按本地日期聚合窗口内的运行/用量，供看板趋势图（字段只增不改）。"""
    buckets: dict[str, dict] = {}

    def _bucket(date_key: str) -> dict:
        if date_key not in buckets:
            buckets[date_key] = {
                "date": date_key, "done": 0, "cancelled": 0,
                "reviewed": 0, "review_fail": 0,
                "prompt_tokens": 0, "completion_tokens": 0,
                "cached_tokens": 0, "cost_cny": 0.0, "cost_usd": 0.0,
            }
        return buckets[date_key]

    start = datetime.fromtimestamp(since_ts).date()
    end = datetime.fromtimestamp(until_ts).date()
    cursor = start
    while cursor <= end:
        _bucket(cursor.isoformat())
        cursor += timedelta(days=1)

    for run in all_runs:
        started = _parse_ts(run.get("started_at", ""))
        if started is None:
            continue
        bucket = _bucket(started.date().isoformat())
        outcome = str(run.get("outcome") or "")
        if outcome == "done":
            bucket["done"] += 1
        elif outcome == "cancelled":
            bucket["cancelled"] += 1
        verdict = str(run.get("review_verdict") or "")
        if verdict in ("pass", "fail", "error"):
            bucket["reviewed"] += 1
            if verdict == "fail":
                bucket["review_fail"] += 1

    for entry in entries:
        try:
            ts = float(entry.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if not (since_ts <= ts < until_ts):
            continue
        bucket = _bucket(datetime.fromtimestamp(ts).date().isoformat())
        bucket["prompt_tokens"] += int(entry.get("prompt_tokens") or 0)
        bucket["completion_tokens"] += int(entry.get("completion_tokens") or 0)
        bucket["cached_tokens"] += int(entry.get("cached_tokens") or 0)
        cost, cost_usd = _costs(entry, prices, usd_to_cny)
        bucket["cost_cny"] += cost
        bucket["cost_usd"] += cost_usd

    out: list[dict] = []
    for key in sorted(buckets):
        bucket = buckets[key]
        prompt = bucket["prompt_tokens"]
        bucket["cache_hit_rate"] = round(
            bucket["cached_tokens"] / prompt, 3) if prompt else 0.0
        bucket["cost_cny"] = round(bucket["cost_cny"], 4)
        bucket["cost_usd"] = round(bucket["cost_usd"], 4)
        out.append(bucket)
    return out


def _review_issue_metrics(runs: list[dict]) -> dict:
    """VAL-02：审查问题统计 + 人工采纳率/误报率近似。

    采纳率 = 后续出现 pass 的失败任务中，失败轮问题数 / 失败轮问题总数；
    误报率 = 未能核实的问题 / 问题总数（结构性误报代理，不等同人工判定）。
    """
    total = verified = unverified = pre_existing = 0
    accepted = rejected = withdrawn = pending = evidence_downgraded = 0
    by_severity: dict[str, int] = {}
    fail_by_task: dict[str, int] = {}
    passed_tasks: set[str] = set()
    for run in runs:
        task_id = str(run.get("task_id") or "")
        verdict = str(run.get("review_verdict") or "")
        if verdict == "pass":
            passed_tasks.add(task_id)
        stats = run.get("review_issues") if isinstance(run.get("review_issues"), dict) else {}
        count = int(stats.get("total") or 0)
        if not count:
            continue
        total += count
        verified += int(stats.get("verified") or 0)
        unverified += int(stats.get("unverified") or 0)
        pre_existing += int(stats.get("pre_existing") or 0)
        accepted += int(stats.get("accepted") or 0)
        rejected += int(stats.get("rejected") or 0)
        withdrawn += int(stats.get("withdrawn") or 0)
        pending += int(stats.get("pending") or 0)
        evidence_downgraded += int(stats.get("evidence_downgraded") or 0)
        for sev, n in (stats.get("by_severity") or {}).items():
            by_severity[str(sev)] = by_severity.get(str(sev), 0) + int(n or 0)
        if verdict == "fail":
            fail_by_task[task_id] = fail_by_task.get(task_id, 0) + count
    resolved = sum(n for task_id, n in fail_by_task.items() if task_id in passed_tasks)
    fail_total = sum(fail_by_task.values())
    return {
        "total": total,
        "verified": verified,
        "unverified": unverified,
        "pre_existing": pre_existing,
        "by_severity": dict(sorted(by_severity.items())),
        "accepted": accepted,
        "rejected": rejected,
        "withdrawn": withdrawn,
        "pending": pending,
        "evidence_downgraded": evidence_downgraded,
        "human_rejection_rate": (round(rejected / (accepted + rejected), 3)
                                 if (accepted + rejected) else None),
        "adoption_rate": round(resolved / fail_total, 3) if fail_total else None,
        "false_positive_rate": round(unverified / total, 3) if total else None,
    }


def _accepted_runs(runs: list[dict]) -> list[dict]:
    """可验收补丁：done 且有 commit 或审查 pass/skipped。"""
    return [r for r in runs
            if str(r.get("outcome") or "") == "done"
            and (str(r.get("commit") or "").strip()
                 or str(r.get("review_verdict") or "") in ("pass", "skipped"))]


def compute_metrics(projects: list[tuple[str, Path]], *, days: int = 14,
                    prices: dict | None = None,
                    usd_to_cny: float = 7.2,
                    usage_entries: list[dict] | None = None,
                    runs_by_project: dict[str, list[dict]] | None = None,
                    previous: bool = False) -> dict:
    """计算窗口指标；previous=True 时窗口向前平移一个周期（用于扩容对比）。"""
    days = max(1, min(int(days or 14), 180))
    now = time.time()
    until_ts = now
    since_ts = now - days * 86400
    if previous:
        until_ts = since_ts
        since_ts = until_ts - days * 86400
    prices = prices or {}
    entries = usage_entries or []
    runs_map = runs_by_project or {}

    per_project = []
    all_runs: list[dict] = []
    all_waiting: list[float] = []
    all_manual: list[float] = []
    total_accepted = 0
    for name, tasks_dir in projects:
        runs = _window_runs(runs_map.get(name) or [], since_ts, until_ts)
        all_runs.extend(runs)
        project_entries = [e for e in entries if str(e.get("project") or "") == name]
        usage = _usage_metrics(project_entries, prices, since_ts, until_ts, usd_to_cny)
        run_m = _run_metrics(runs)
        snapshot = _task_snapshot(tasks_dir)
        accepted = _accepted_runs(runs)
        total_accepted += len(accepted)
        waiting = _waiting_times(runs, snapshot["created"])
        all_waiting.extend(waiting)
        manual = snapshot["manual_minutes"]
        all_manual.extend(manual)
        review_issues = _review_issue_metrics(runs)
        per_project.append({
            "name": name,
            **run_m,
            "review_issues": review_issues,
            "accepted_patches": len(accepted),
            "tasks": snapshot["tasks"],
            "done_tasks": snapshot["done"],
            "task_rework": snapshot["rework"],
            "task_rework_rate": snapshot["rework_rate"],
            "waiting_time_seconds": _avg(waiting),
            "waiting_samples": len(waiting),
            "manual_revision_minutes": _avg(manual),
            "manual_revision_samples": len(manual),
            "unit_cost_cny": (round(usage["cost_cny"] / len(accepted), 4)
                              if accepted else None),
            "usage": usage,
        })

    total_usage = _usage_metrics(entries, prices, since_ts, until_ts, usd_to_cny)
    run_total = _run_metrics(all_runs)
    total_done = run_total["done"]
    total = {
        **run_total,
        "review_issues": _review_issue_metrics(all_runs),
        "accepted_patches": total_accepted,
        "unit_cost_cny": (round(total_usage["cost_cny"] / total_accepted, 4)
                          if total_accepted else None),
        "usage": total_usage,
        "throughput_per_day": round(total_done / days, 2),
        "waiting_time_seconds": _avg(all_waiting),
        "waiting_samples": len(all_waiting),
        "manual_revision_minutes": _avg(all_manual),
        "manual_revision_samples": len(all_manual),
    }
    return {
        "version": METRICS_VERSION,
        "window": {
            "days": days,
            "since": datetime.fromtimestamp(since_ts).strftime("%Y-%m-%d %H:%M:%S"),
            "until": datetime.fromtimestamp(until_ts).strftime("%Y-%m-%d %H:%M:%S"),
        },
        "definitions": DEFINITIONS,
        "totals": total,
        "daily": _daily_series(all_runs, entries, prices, since_ts, until_ts, usd_to_cny),
        "projects": per_project,
    }


def compare_metrics(current: dict, previous: dict) -> dict:
    """对比两个窗口：吞吐上升但返工/取消恶化时给出明确警告。"""
    cur, prev = current.get("totals") or {}, previous.get("totals") or {}
    cur_tp = float(cur.get("throughput_per_day") or 0)
    prev_tp = float(prev.get("throughput_per_day") or 0)
    cur_rework = float(cur.get("review_fail_rate") or 0)
    prev_rework = float(prev.get("review_fail_rate") or 0)
    cur_cancel = float(cur.get("cancel_rate") or 0)
    prev_cancel = float(prev.get("cancel_rate") or 0)
    warnings: list[str] = []
    if cur_tp > prev_tp and (cur_rework > prev_rework or cur_cancel > prev_cancel):
        if cur_rework > prev_rework:
            warnings.append("吞吐上升但审查返工率恶化，不能视为有效扩容")
        if cur_cancel > prev_cancel:
            warnings.append("吞吐上升但取消率恶化，不能视为有效扩容")
    return {
        "throughput_delta": round(cur_tp - prev_tp, 2),
        "rework_rate_delta": round(cur_rework - prev_rework, 3),
        "cancel_rate_delta": round(cur_cancel - prev_cancel, 3),
        "p95_delta_seconds": (round((cur.get("p95_seconds") or 0)
                                    - (prev.get("p95_seconds") or 0), 1)
                              if cur.get("p95_seconds") is not None
                              and prev.get("p95_seconds") is not None else None),
        "warnings": warnings,
    }
