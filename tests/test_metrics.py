"""成本/质量/返工闭环指标（OBS-01）自检：口径、分位、单位成本、扩容警告。

运行：uv run python tests/test_metrics.py
"""

from __future__ import annotations

import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.runtime.metrics import compare_metrics, compute_metrics


def _task(tasks_dir: Path, task_id: str, *, review_round: int = 0,
          status: str = "done", done_dir: bool = False,
          created_at: str = "", manual_minutes: float | None = None) -> None:
    base = tasks_dir / "done" if done_dir else tasks_dir
    base.mkdir(parents=True, exist_ok=True)
    fm = ["---", f"title: {task_id}", "priority: P2", f"status: {status}"]
    if review_round:
        fm.append(f"review_round: {review_round}")
    if created_at:
        fm.append(f"created_at: {created_at}")
    if manual_minutes is not None:
        fm.append(f"manual_revision_minutes: {manual_minutes:g}")
    fm.append("---")
    (base / f"{task_id}.md").write_text("\n".join(fm) + "\n\n正文\n", encoding="utf-8")


def _run(start: datetime, duration_s: int, *, outcome: str,
         review: str = "", task_id: str = "") -> dict:
    end = start + timedelta(seconds=duration_s)
    return {
        "task_id": task_id,
        "started_at": start.strftime("%Y-%m-%d %H:%M:%S"),
        "finished_at": end.strftime("%Y-%m-%d %H:%M:%S"),
        "outcome": outcome,
        "review_verdict": review,
        "commit": "abc123" if outcome == "done" else "",
    }


def check_current_metrics() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tasks_dir = Path(tmp)
        now = datetime.now()
        _task(tasks_dir, "T1", review_round=1,
              created_at=(now - timedelta(hours=4)).strftime("%Y-%m-%d %H:%M:%S"),
              manual_minutes=15)
        _task(tasks_dir, "T2", review_round=0,
              created_at=(now - timedelta(hours=2, minutes=30)).strftime("%Y-%m-%d %H:%M:%S"))
        _task(tasks_dir, "T3", status="open",
              created_at=(now - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S"))
        runs = [
            _run(now - timedelta(hours=3), 60, outcome="done", review="pass", task_id="T1"),
            _run(now - timedelta(hours=2), 120, outcome="done", review="fail", task_id="T2"),
            _run(now - timedelta(hours=1), 30, outcome="cancelled", task_id="T3"),
        ]
        runs[0]["review_issues"] = {"total": 1, "verified": 1, "unverified": 0,
                                    "pre_existing": 0, "by_severity": {"minor": 1},
                                    "accepted": 1, "rejected": 0, "withdrawn": 0,
                                    "pending": 0, "evidence_downgraded": 0}
        runs[1]["review_issues"] = {"total": 2, "verified": 1, "unverified": 1,
                                    "pre_existing": 0, "by_severity": {"major": 2},
                                    "accepted": 0, "rejected": 1, "withdrawn": 0,
                                    "pending": 1, "evidence_downgraded": 1}
        usage = [
            {"ts": time.time() - 3600, "project": "p", "model": "m",
             "prompt_tokens": 1_000_000, "completion_tokens": 500_000,
             "cached_tokens": 500_000},
        ]
        m = compute_metrics([("p", tasks_dir)], days=1,
                            prices={"m": {"prompt": 1.0, "completion": 2.0}},
                            usage_entries=usage, runs_by_project={"p": runs})
        t = m["totals"]
        assert t["done"] == 2 and t["cancelled"] == 1
        assert t["cancel_rate"] == 0.333, t
        assert t["reviewed"] == 2 and t["review_fail"] == 1
        assert t["review_fail_rate"] == 0.5
        assert t["p95_seconds"] == 117.0, t["p95_seconds"]
        assert t["usage"]["cost_cny"] == 2.0
        assert t["unit_cost_cny"] == 1.0
        assert t["usage"]["cache_hit_rate"] == 0.5
        assert t["accepted_patches"] == 2
        assert t["waiting_time_seconds"] > 0 and t["waiting_samples"] == 3
        assert t["manual_revision_minutes"] == 15
        assert t["manual_revision_samples"] == 1
        assert t["review_issues"]["total"] == 3
        assert t["review_issues"]["unverified"] == 1
        assert t["review_issues"]["false_positive_rate"] == 0.333
        assert t["review_issues"]["adoption_rate"] == 0.0
        assert t["review_issues"]["accepted"] == 1
        assert t["review_issues"]["rejected"] == 1
        assert t["review_issues"]["human_rejection_rate"] == 0.5
        assert t["review_issues"]["evidence_downgraded"] == 1
        p = m["projects"][0]
        assert p["done_tasks"] == 2 and p["task_rework_rate"] == 0.5
        daily = m["daily"]
        assert len(daily) >= 1
        assert sum(d["done"] for d in daily) == 2
        assert sum(d["cancelled"] for d in daily) == 1
        assert sum(d["review_fail"] for d in daily) == 1
        assert round(sum(d["cost_cny"] for d in daily), 4) == 2.0
        assert sum(d["cached_tokens"] for d in daily) == 500_000
    print("① 吞吐/取消率/审查返工/单位成本/P95/缓存命中 + 逐日序列 ✅")


def check_compare_warning() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tasks_dir = Path(tmp)
        _task(tasks_dir, "T1")
        now = datetime.now()
        runs = [
            _run(now - timedelta(hours=2), 60, outcome="done", review="pass"),
            _run(now - timedelta(hours=1), 90, outcome="done", review="fail"),
            # 上一窗口：0 done、1 cancelled
            _run(now - timedelta(hours=30), 30, outcome="cancelled"),
        ]
        cur = compute_metrics([("p", tasks_dir)], days=1,
                              usage_entries=[], runs_by_project={"p": runs})
        prev = compute_metrics([("p", tasks_dir)], days=1,
                               usage_entries=[], runs_by_project={"p": runs},
                               previous=True)
        cmp = compare_metrics(cur, prev)
        assert cur["totals"]["throughput_per_day"] > 0
        assert prev["totals"]["throughput_per_day"] == 0
        assert cmp["throughput_delta"] > 0
        assert any("返工率" in w for w in cmp["warnings"]), cmp
    print("② 窗口对比：吞吐上升但返工恶化 → 明确警告 ✅")


def check_empty_and_bad_data() -> None:
    m = compute_metrics([], days=1, usage_entries=[], runs_by_project={})
    assert m["totals"]["runs"] == 0 and m["totals"]["unit_cost_cny"] is None
    with tempfile.TemporaryDirectory() as tmp:
        tasks_dir = Path(tmp)
        (tasks_dir / "bad.md").write_text("无 frontmatter\n", encoding="utf-8")
        m2 = compute_metrics([("p", tasks_dir)], days=1,
                             usage_entries=[{"ts": time.time(), "project": "p",
                                             "prompt_tokens": 0,
                                             "completion_tokens": 0}],
                             runs_by_project={"p": [{"started_at": "bad"}]})
        assert m2["totals"]["runs"] == 0 and m2["projects"][0]["tasks"] == 0
    print("③ 空数据 / 坏任务文件 / 坏时间戳容错 ✅")


def main() -> int:
    check_current_metrics()
    check_compare_warning()
    check_empty_and_bad_data()
    print("\n闭环指标（OBS-01）全部自检通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
