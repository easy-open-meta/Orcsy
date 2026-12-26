"""运行台账（RunLog）：以 run 为单位的结构化证据链与回放数据源。

与既有三处留痕的分工（职责不重叠）：
- `append_progress` 写任务文件：给「任务本身」看进度，随任务归档；
- `logs/orcsy.log`：运行排障，按天/大小滚动；
- `logs/usage.jsonl`：token 计量与看板聚合；
- **本模块**：唯一以 `run_id` 为主键、可整体回放的结构化记录——事件流 +
  diff / 测试输出 / 审查结论 / 用量工件。

设计原则（与 usage.py 一致）：
1. **旁路**：任何写盘/序列化失败只记日志，绝不抛给任务执行链路；
2. **不落敏感原文**：所有自由文本先过 masking 规则，事件字段只留摘要；
3. **向后兼容**：不改变任务状态、不改既有 API；旧配置无需新增字段。

目录结构（默认在配置目录下，不污染受管仓库）：

    <data_dir>/runs/<project>/<run_id>/
        meta.json        # 运行元信息（含 outcome / exit_reason）
        events.jsonl     # append-only 事件流，seq 单调递增
        diff.patch       # 本次变更（相对基线，截断上限可配）
        test.log         # 测试类命令输出（追加）
        review.json      # 审查结论
        usage.json       # 本 run 的 token 与角色
"""

from __future__ import annotations

import tempfile
import threading
from pathlib import Path

from orcsy.runlog.model import _CONFLICT_DIR as _CONFLICT_DIR
from orcsy.runlog.model import _PARTIAL_SUFFIX as _PARTIAL_SUFFIX
from orcsy.runlog.model import _RUN_ID_RE as _RUN_ID_RE
from orcsy.runlog.model import _SAFE_NAME_RE as _SAFE_NAME_RE
from orcsy.runlog.model import _TEST_CMD_RE as _TEST_CMD_RE
from orcsy.runlog.model import ARTIFACTS as ARTIFACTS
from orcsy.runlog.model import CHAT_CONTENT_CAP as CHAT_CONTENT_CAP
from orcsy.runlog.model import CHAT_REASONING_CAP as CHAT_REASONING_CAP
from orcsy.runlog.model import EVENT_TYPES as EVENT_TYPES
from orcsy.runlog.model import JOURNAL_FILENAME as JOURNAL_FILENAME
from orcsy.runlog.model import MAX_ARTIFACT_BYTES as MAX_ARTIFACT_BYTES
from orcsy.runlog.model import MAX_EVENT_DATA_BYTES as MAX_EVENT_DATA_BYTES
from orcsy.runlog.model import MAX_PREVIEW_CHARS as MAX_PREVIEW_CHARS
from orcsy.runlog.model import MIGRATION_DONE as MIGRATION_DONE
from orcsy.runlog.model import MIGRATION_FAILED as MIGRATION_FAILED
from orcsy.runlog.model import MIGRATION_IDLE as MIGRATION_IDLE
from orcsy.runlog.model import MIGRATION_RUNNING as MIGRATION_RUNNING
from orcsy.runlog.model import SCHEMA_VERSION as SCHEMA_VERSION
from orcsy.runlog.model import STATE_FILENAME as STATE_FILENAME
from orcsy.runlog.model import TOOL_RESULT_CAP as TOOL_RESULT_CAP
from orcsy.runlog.model import _atomic_json as _atomic_json
from orcsy.runlog.model import _clean_partials as _clean_partials
from orcsy.runlog.model import _dir_size as _dir_size
from orcsy.runlog.model import _event_matches_agent as _event_matches_agent
from orcsy.runlog.model import _free_bytes as _free_bytes
from orcsy.runlog.model import _is_nested as _is_nested
from orcsy.runlog.model import _is_under as _is_under
from orcsy.runlog.model import _json_safe as _json_safe
from orcsy.runlog.model import _merge_events as _merge_events
from orcsy.runlog.model import _merge_run_dirs as _merge_run_dirs
from orcsy.runlog.model import _move_dir as _move_dir
from orcsy.runlog.model import _now_iso as _now_iso
from orcsy.runlog.model import _read_json as _read_json
from orcsy.runlog.model import _remove_empty_project_dirs as _remove_empty_project_dirs
from orcsy.runlog.model import _safe_component as _safe_component
from orcsy.runlog.model import _same_path as _same_path
from orcsy.runlog.model import _same_volume as _same_volume
from orcsy.runlog.model import _test_delay as _test_delay
from orcsy.runlog.model import log as log
from orcsy.runlog.model import redact_text as redact_text
from orcsy.runlog.model import runs_root as runs_root
from orcsy.runlog.model import state_paths as state_paths
from orcsy.runlog.recorder import RunRecorder as RunRecorder
from orcsy.runlog.store import RunStore as RunStore

_STORE: RunStore | None = None
_STORE_LOCK = threading.Lock()
def init_run_store(config: object = None, *, force: bool = False) -> RunStore:
    """按配置初始化进程级台账（幂等）。

    启动时额外处理两件事（见设计文档 13.3）：
    1. 有未完成的迁移日志 → 后台续跑；
    2. 配置里的目录与 `runlog-state.json` 的 last_root 不一致 → 自动迁移
       （配置整节缺失时优先保留 last_root，防止旧版本写丢配置导致数据错位）。
    """
    global _STORE
    section = getattr(config, "runlog", None) if config is not None else None
    target = runs_root(config)
    sp, jp = state_paths(config)
    with _STORE_LOCK:
        if _STORE is not None and not force and _same_path(_STORE.root, target):
            _STORE.set_paths(sp, jp)
            _STORE.configure(
                enabled=bool(getattr(section, "enabled", True)),
                retention_days=int(getattr(section, "retention_days", 30) or 0),
                max_total_mb=int(getattr(section, "max_total_mb", 500) or 0),
            )
            return _STORE
        _STORE = RunStore(
            target,
            enabled=bool(getattr(section, "enabled", True)),
            retention_days=int(getattr(section, "retention_days", 30) or 0),
            max_total_mb=int(getattr(section, "max_total_mb", 500) or 0),
            state_path=sp, journal_path=jp,
        )
        store = _STORE
    _boot_store(store, section)
    return store
def _boot_store(store: RunStore, section: object) -> None:
    """启动期：先续跑未完成迁移，再比较 last_root 与配置目录。"""
    try:
        if store.resume_if_needed(background=True):
            return
        state = store.read_state()
        last = str(state.get("last_root") or "").strip()
        explicit = bool(getattr(section, "dir_explicit", False))
        if not last:
            store.write_state()
            return
        last_path = Path(last)
        if not explicit:
            # 配置里没有 runlog 节：保留 last_root，不回退默认目录
            if not _same_path(last_path, store.root) and last_path.is_dir():
                store.adopt_root(last_path)
                # 同步回配置对象：否则看板任意保存会把「无 dir」写回，
                # 下次启动又被判定为回默认，触发反向迁移
                try:
                    section.dir = str(last_path)
                    section.dir_explicit = True
                except Exception:  # noqa: BLE001 — 配置对象只读/缺失时忽略
                    pass
            else:
                store.write_state()
            return
        if _same_path(last_path, store.root):
            store.write_state()
            return
        if last_path.is_dir() and any(last_path.iterdir()):
            # relocate 以「当前 root」为源：启动时当前 root 已是配置目标，
            # 这里先把 last_root 临时作为源，再切回配置目录并迁移。
            configured = store.root
            store.root = last_path
            store.relocate(
                configured,
                enabled=bool(getattr(section, "enabled", True)),
                retention_days=int(getattr(section, "retention_days", 30) or 0),
                max_total_mb=int(getattr(section, "max_total_mb", 500) or 0),
                background=True,
            )
        else:
            store.write_state()
    except Exception:  # noqa: BLE001 — 启动期迁移失败不阻断程序
        log.exception("运行台账启动迁移检查失败（数据保留在原目录）")
        store._update_migration(state=MIGRATION_FAILED,
                                error="启动迁移检查失败，请查日志")
def apply_runlog_config(config: object) -> dict:
    """看板保存 runlog 配置：同目录只更新选项，不同目录触发异步迁移。"""
    store = get_run_store()
    section = getattr(config, "runlog", None)
    target = runs_root(config)
    sp, jp = state_paths(config)
    store.set_paths(sp, jp)
    opts = {
        "enabled": bool(getattr(section, "enabled", True)),
        "retention_days": int(getattr(section, "retention_days", 30) or 0),
        "max_total_mb": int(getattr(section, "max_total_mb", 500) or 0),
    }
    if _same_path(store.root, target):
        store.configure(**opts)
        return store.migration_status()
    return store.relocate(target, journal_path=jp, state_path=sp,
                          background=True, **opts)
def get_run_store() -> RunStore:
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            _STORE = RunStore(Path(tempfile.gettempdir()) / "orcsy-runs")
        return _STORE


__all__ = [
    "log",
    "EVENT_TYPES",
    "CHAT_CONTENT_CAP",
    "CHAT_REASONING_CAP",
    "TOOL_RESULT_CAP",
    "ARTIFACTS",
    "MAX_ARTIFACT_BYTES",
    "MAX_PREVIEW_CHARS",
    "MAX_EVENT_DATA_BYTES",
    "SCHEMA_VERSION",
    "STATE_FILENAME",
    "JOURNAL_FILENAME",
    "_PARTIAL_SUFFIX",
    "_CONFLICT_DIR",
    "MIGRATION_IDLE",
    "MIGRATION_RUNNING",
    "MIGRATION_DONE",
    "MIGRATION_FAILED",
    "_RUN_ID_RE",
    "_SAFE_NAME_RE",
    "_TEST_CMD_RE",
    "_now_iso",
    "_json_safe",
    "redact_text",
    "_safe_component",
    "runs_root",
    "state_paths",
    "_same_path",
    "_event_matches_agent",
    "_test_delay",
    "_dir_size",
    "_atomic_json",
    "_is_under",
    "_is_nested",
    "_same_volume",
    "_free_bytes",
    "_clean_partials",
    "_remove_empty_project_dirs",
    "_move_dir",
    "_merge_run_dirs",
    "_read_json",
    "_merge_events",
    "RunRecorder",
    "RunStore",
    "_STORE",
    "_STORE_LOCK",
    "init_run_store",
    "_boot_store",
    "apply_runlog_config",
    "get_run_store",
]
