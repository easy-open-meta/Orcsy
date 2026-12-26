"""子代理并发预算、本地调试与 Git 工作流分块保存。（从 settings_service.save_settings 拆出）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from orcsy.config import (
    LOCAL_DEBUG_BROWSERS,
    GitConfig,
    LocalDebugConfig,
    SubagentConfig,
    validate_allowed_hosts,
)
from orcsy.runtime.concurrency import configure_limiter
from orcsy.runtime.logging_setup import get_logger

if TYPE_CHECKING:
    from orcsy.web import AppState

log = get_logger("web")


def apply_misc_sections(state: AppState, data: dict) -> None:
    """子代理并发预算、本地调试与 Git 工作流分块保存。"""
    # 子代理并发预算：分块保存，只带 subagent 的请求生效；
    # 改完立刻同步进程级配额池（无需重启/等下一轮调度）
    if "subagent" in data:
        sub_raw = data.get("subagent") or {}
        try:
            sub_max = int(sub_raw.get("max_parallel",
                                      state.config.subagent.max_parallel))
        except (TypeError, ValueError):
            raise ValueError("子代理并发上限必须是整数") from None
        if not (1 <= sub_max <= 16):
            raise ValueError("子代理并发上限应为 1~16")
        state.config.subagent = SubagentConfig(
            max_parallel=sub_max,
            adaptive=bool(sub_raw.get("adaptive",
                                      state.config.subagent.adaptive)),
        )
        configure_limiter(state.config.subagent.max_parallel,
                          state.config.subagent.adaptive)

    # 本地调试配置：分块保存，只带 local_debug 的请求生效
    if "local_debug" in data:
        dbg_raw = data.get("local_debug") or {}
        dbg_browser = str(dbg_raw.get("browser", state.config.local_debug.browser)).strip().lower()
        if dbg_browser not in LOCAL_DEBUG_BROWSERS:
            raise ValueError(f"local_debug.browser 只能是 {' / '.join(LOCAL_DEBUG_BROWSERS)}（当前：{dbg_browser}）")
        dbg_nav = int(dbg_raw.get("navigation_timeout_seconds", state.config.local_debug.navigation_timeout_seconds))
        if not (5 <= dbg_nav <= 300):
            raise ValueError("页面导航超时应为 5~300 秒")
        dbg_srv = int(dbg_raw.get("service_ready_timeout_seconds", state.config.local_debug.service_ready_timeout_seconds))
        if not (5 <= dbg_srv <= 600):
            raise ValueError("服务就绪超时应为 5~600 秒")
        dbg_max = int(dbg_raw.get("max_services", state.config.local_debug.max_services))
        if not (1 <= dbg_max <= 10):
            raise ValueError("单任务最大后台服务数应为 1~10")
        dbg_ret = int(dbg_raw.get("artifacts_retention_days", state.config.local_debug.artifacts_retention_days))
        if not (0 <= dbg_ret <= 365):
            raise ValueError("工件保留天数应为 0~365 天")

        hosts_raw = dbg_raw.get("allowed_hosts")
        if hosts_raw is not None:
            dbg_hosts = validate_allowed_hosts(hosts_raw, context="local_debug.allowed_hosts")
        else:
            dbg_hosts = state.config.local_debug.allowed_hosts

        state.config.local_debug = LocalDebugConfig(
            browser=dbg_browser,
            browser_executable=str(dbg_raw.get("browser_executable", state.config.local_debug.browser_executable) or "").strip(),
            headless=bool(dbg_raw.get("headless", state.config.local_debug.headless)),
            allowed_hosts=dbg_hosts,
            navigation_timeout_seconds=dbg_nav,
            service_ready_timeout_seconds=dbg_srv,
            max_services=dbg_max,
            artifacts_retention_days=dbg_ret,
        )

    # Git 自动化工作流配置（任务完成后的提交与合并开关）
    if "git" in data:
        git_raw = data.get("git") or {}
        state.config.git = GitConfig(
            commit_and_merge=bool(git_raw.get("commit_and_merge", state.config.git.commit_and_merge)),
            author_name=str(git_raw.get("author_name") or "").strip(),
            author_email=str(git_raw.get("author_email") or "").strip(),
        )
