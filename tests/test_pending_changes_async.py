"""pending_changes 异步刷新自检：过期缓存立即回旧值、后台重算不阻塞轮询。

背景（用户实测）：任务执行期 worktree/git 操作密集，嵌套仓库整套 git 探测
会从 ~0.7s 拖到数秒；/api/state 每 5s 轮询，过期缓存走同步重算就把请求拖成
慢请求（实测 4.7~6s）。修复为：缓存过期立即返回旧值 + 后台线程重算供下次
轮询取用（单飞去重，避免并发重复起线程）。

运行：uv run python tests/test_pending_changes_async.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import orcsy.git.service as git_service


def fake_agent(name: str, path: str):
    return SimpleNamespace(project=SimpleNamespace(name=name, path=path))


def main() -> int:
    calls = {"n": 0}
    real_compute = git_service._compute_pending

    def slow_compute(agent):  # noqa: ANN001 — 模拟 git 探测被任务执行拖慢
        calls["n"] += 1
        time.sleep(0.5)
        return {"is_git": True, "count": calls["n"], "files": [], "repos": [],
                "seq": calls["n"]}

    git_service._compute_pending = slow_compute
    git_service._pending_cache.clear()
    git_service._pending_refreshing.clear()
    # 缓存窗口压到 0.15s，测试不必真等 3s
    real_after = git_service._PENDING_REFRESH_AFTER
    git_service._PENDING_REFRESH_AFTER = 0.15
    try:
        agent = fake_agent("p-async", r"D:\tmp\p-async")

        # 1) 首次：无缓存 → 同步算（0.5s），返回 v1
        t0 = time.monotonic()
        r1 = git_service.pending_changes(agent)
        first_ms = (time.monotonic() - t0) * 1000
        assert r1["seq"] == 1 and calls["n"] == 1, (r1, calls)

        # 2) 缓存窗口内：秒回缓存
        r = git_service.pending_changes(agent)
        assert r["seq"] == 1 and calls["n"] == 1, (r, calls)

        # 3) 缓存过期：立即回旧值（不等 0.5s 重算），后台线程开始算
        time.sleep(0.2)  # 越过 0.15s 窗口
        t0 = time.monotonic()
        r2 = git_service.pending_changes(agent)
        stale_ms = (time.monotonic() - t0) * 1000
        assert r2["seq"] == 1, f"过期应回旧值，实际 {r2}"
        assert stale_ms < 100, f"过期命中不应阻塞，实测 {stale_ms:.0f}ms"

        # 4) 后台算完：下次拿到新值
        deadline = time.monotonic() + 3
        while calls["n"] < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        r3 = git_service.pending_changes(agent)
        assert r3["seq"] >= 2, f"后台重算应生效，实际 {r3}"

        print(f"ok: 首次同步 {first_ms:.0f}ms；过期命中 {stale_ms:.0f}ms 回旧值；"
              f"后台重算后拿到 seq={r3['seq']}")
    finally:
        git_service._compute_pending = real_compute
        git_service._PENDING_REFRESH_AFTER = real_after
        git_service._pending_cache.clear()
        git_service._pending_refreshing.clear()
    print("\npending_changes 异步刷新自检通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
