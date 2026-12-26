"""运行台账数据模型常量与纯辅助：事件类型、工件列表、时间/脱敏/原子写与目录搬迁合并。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from orcsy.runtime.logging_setup import get_logger

log = get_logger("runlog")
# 允许的事件类型：拼写错误在写入前暴露，而不是半年后才发现字段名不一致
EVENT_TYPES = frozenset({
    "run_start", "claim", "turn", "model_call", "tool_call", "tool_result",
    "chat", "progress", "review_start", "review_verdict", "commit", "merge",
    "risk_assess", "risk_approval_request", "risk_approval_decision", "run_end",
    # 合入前门禁（阶段②）：CI 项目命令与 VAL-01 确定性质量门
    "ci_start", "ci_step", "ci_verdict",
    "quality_start", "quality_verdict", "security_verdict", "operation_risk", "security_event",
    "code_search", "prompt_cache", "replan_trigger", "completion_evidence",
    "harness_start", "harness_event", "harness_result",
    "transaction_start", "transaction_commit", "transaction_rollback",
    "transaction_skipped", "transaction_manual_rollback",
    # 审查可靠性：证据降级 / 执行 Agent 申诉 / 人工逐条裁决 / 复现命令核验
    "review_evidence_downgraded", "review_dispute", "review_override",
    "review_issue_disposition", "review_repro",
    # ORC-02 候选补丁与单写协调决策 / OBS-02 模型路由能力检查
    "candidate_created", "merge_decision", "model_route", "model_switch",
    # OBS-04 子代理生命周期（实时活动在 ActivityRegistry，历史回放落台账）
    "subagent_started", "subagent_finished",
})
# 全过程日志（S 后续/④ 回放增强）字段上限：保证单事件净负荷 < MAX_EVENT_DATA_BYTES
CHAT_CONTENT_CAP = 2000
CHAT_REASONING_CAP = 2000
TOOL_RESULT_CAP = 4000
# 允许按名字读取的工件（防止路径穿越与随手读任意文件）
ARTIFACTS = ("meta.json", "events.jsonl", "diff.patch", "test.log",
             "review.json", "usage.json", "risk.json", "ci.json", "quality.json",
             "security.json", "transaction.json")
MAX_ARTIFACT_BYTES = 2 * 1024 * 1024   # 单工件上限 2MB（超出截断并标注）
MAX_PREVIEW_CHARS = 300                # 事件里的自由文本预览上限
MAX_EVENT_DATA_BYTES = 8 * 1024        # 单事件净负荷上限（超出转为摘要）
# ---- 目录迁移（V1-R1 / runlog.dir）----
SCHEMA_VERSION = 1
STATE_FILENAME = "runlog-state.json"       # 上次实际使用的 root（兼容手工改配置）
JOURNAL_FILENAME = "runlog-migration.json"  # 未完成迁移的续跑依据
_PARTIAL_SUFFIX = ".migrating"
_CONFLICT_DIR = "_conflicts"
MIGRATION_IDLE = "idle"
MIGRATION_RUNNING = "running"
MIGRATION_DONE = "done"
MIGRATION_FAILED = "failed"
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,96}$")
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
# 测试类命令：命中才把输出追加进 test.log，避免把 ls/cat 全部收进来
_TEST_CMD_RE = re.compile(
    r"(?:^|[\s;&|])(?:pytest|py\.test|python\s+-m\s+(?:pytest|unittest)|"
    r"npm\s+(?:run\s+)?test|yarn\s+test|pnpm\s+(?:run\s+)?test|"
    r"go\s+test|cargo\s+test|dotnet\s+test|mvn\s+(?:-\S+\s+)*test|"
    r"gradle\w*\s+test|vitest|jest|playwright\s+test|ctest)",
    re.IGNORECASE)
def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
def _json_safe(value: Any) -> Any:
    """把任意值收敛成可 JSON 序列化的形态（旁路模块不允许因此报错）。"""
    if value is None or isinstance(value, (bool, int, float, str)):
        if isinstance(value, str) and len(value) > MAX_PREVIEW_CHARS:
            return value[:MAX_PREVIEW_CHARS] + "…"
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in list(value)[:50]]
    return str(value)[:MAX_PREVIEW_CHARS]
def redact_text(text: str, limit: int = MAX_PREVIEW_CHARS,
                enhanced: bool | None = None) -> str:
    """先截断再脱敏：台账任何自由文本都不得出现密钥原文。

    `enhanced` 透传给 MaskingSession：None 走全局开关，True 强制并入增强键值对
    规则（密码/令牌键值掩码）——审计等安全关键落盘应传 True，不随看板关闭增强
    规则而失效。

    每次新建 MaskingSession 是有意为之：会话内部维护「原文 ↔ 占位符」映射，
    台账是长期落盘模块，不能把原文缓存在内存里。占位符由内容哈希派生，
    多次调用结果稳定。
    """
    raw = str(text or "")
    if len(raw) > limit:
        raw = raw[:limit] + "…"
    try:
        from orcsy.security.masking import MaskingSession
        return MaskingSession().mask_text(raw, enhanced=enhanced)[0]
    except Exception:  # noqa: BLE001 — 脱敏失败时宁可不写全文
        return raw
def _safe_component(name: str) -> str:
    """把项目名/任务 ID 收敛成单层目录名，同时尽量保留可读性。"""
    raw = str(name or "unknown").strip() or "unknown"
    safe = _SAFE_NAME_RE.sub("_", raw)[:60].strip("._-") or "x"
    if safe != raw:
        safe += "-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:6]
    return safe
def runs_root(config: object = None) -> Path:
    """台账根目录：`runlog.dir` 优先，否则与 usage.jsonl 同级的 `runs/`。"""
    section = getattr(config, "runlog", None) if config is not None else None
    custom = str(getattr(section, "dir", "") or "").strip()
    if custom:
        return Path(custom).expanduser()
    src = getattr(config, "source_path", None) if config is not None else None
    if src:
        return Path(src).parent / "runs"
    return Path(tempfile.gettempdir()) / "orcsy-runs"
def state_paths(config: object = None) -> tuple[Path | None, Path | None]:
    """状态文件与迁移日志的路径（均放在配置文件同级，不随台账目录迁移）。"""
    src = getattr(config, "source_path", None) if config is not None else None
    if not src:
        return None, None
    base = Path(src).parent
    return base / STATE_FILENAME, base / JOURNAL_FILENAME
def _same_path(a: Path | str, b: Path | str) -> bool:
    try:
        return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()
    except OSError:
        return str(a) == str(b)
def _event_matches_agent(entry: dict, want: str) -> bool:
    """消息级回放过滤：actor（role/agent）或 data.agent_name/role 命中。"""
    actor = str(entry.get("actor") or "").lower()
    if want in actor:
        return True
    data = entry.get("data")
    if isinstance(data, dict):
        for key in ("agent_name", "role", "agent"):
            if want in str(data.get(key) or "").lower():
                return True
    return False
def _test_delay() -> None:
    """测试钩子：每个 run 迁移后延迟（仅用于手工/端到端观察进度条）。"""
    try:
        delay = float(os.environ.get("ORCSY_TEST_MIGRATE_DELAY", "0") or 0)
    except ValueError:
        return
    if delay > 0:
        time.sleep(min(delay, 5.0))
def _dir_size(path: Path) -> int:
    total = 0
    try:
        for p in path.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total
def _atomic_json(path: Path, payload: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        log.warning("台账状态文件写入失败（忽略）：%s：%s", path, e)
def _is_under(child: Path | str, parent: Path | str) -> bool:
    try:
        c = Path(child).expanduser().resolve()
        p = Path(parent).expanduser().resolve()
    except OSError:
        return False
    return c == p or p in c.parents
def _is_nested(a: Path | str, b: Path | str) -> bool:
    return _is_under(a, b) or _is_under(b, a)
def _same_volume(a: Path, b: Path) -> bool:
    try:
        da = os.stat(Path(a).exists() and a or a.parent).st_dev
        db = os.stat(Path(b).exists() and b or b.parent).st_dev
        return da == db
    except OSError:
        return False
def _free_bytes(path: Path) -> int:
    try:
        return int(shutil.disk_usage(str(path)).free)
    except OSError:
        return 0
def _clean_partials(root: Path) -> None:
    """清理目标侧上次中断遗留的 `<run_id>.migrating` 目录。"""
    if not root.is_dir():
        return
    try:
        for pdir in root.iterdir():
            if not pdir.is_dir():
                continue
            for child in list(pdir.iterdir()):
                if child.is_dir() and child.name.endswith(_PARTIAL_SUFFIX):
                    shutil.rmtree(child, ignore_errors=True)
    except OSError:
        pass
def _remove_empty_project_dirs(old: Path) -> None:
    if not old.is_dir():
        return
    try:
        for pdir in list(old.iterdir()):
            if not pdir.is_dir():
                continue
            if pdir.name == _CONFLICT_DIR:
                continue
            try:
                for child in list(pdir.iterdir()):
                    if child.is_dir() and child.name.endswith(_PARTIAL_SUFFIX):
                        shutil.rmtree(child, ignore_errors=True)
                if not any(pdir.iterdir()):
                    pdir.rmdir()
            except OSError:
                pass
    except OSError:
        pass
def _move_dir(src: Path, dst: Path) -> None:
    """把一个 run 目录原子地放到目标位置；跨盘/占用时退化为复制+改名。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        _merge_run_dirs(src, dst)
        return
    try:
        os.replace(src, dst)
        return
    except OSError:
        pass
    partial = dst.with_name(dst.name + _PARTIAL_SUFFIX)
    shutil.rmtree(partial, ignore_errors=True)
    try:
        shutil.copytree(src, partial)
        os.replace(partial, dst)
    except OSError:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    shutil.rmtree(src, ignore_errors=True)
def _merge_run_dirs(src: Path, dst: Path) -> None:
    """同一 run_id 两边都存在：事件按 seq 合并，工件取更完整/更新的一份。"""
    dst.mkdir(parents=True, exist_ok=True)
    src_ev, dst_ev = src / "events.jsonl", dst / "events.jsonl"
    if src_ev.is_file() or dst_ev.is_file():
        _merge_events(src_ev, dst_ev)
    # meta：取事件更多 / 已结束的一份（没有则保留目标侧）
    src_meta = _read_json(src / "meta.json")
    dst_meta = _read_json(dst / "meta.json")
    meta = dst_meta or src_meta
    if src_meta:
        if int(src_meta.get("event_count") or 0) > int(meta.get("event_count") or 0):
            meta = src_meta
        elif src_meta.get("finished_at") and not meta.get("finished_at"):
            meta = src_meta
    if meta:
        _atomic_json(dst / "meta.json", meta)
    for name in ARTIFACTS:
        if name in ("meta.json", "events.jsonl"):
            continue
        s, d = src / name, dst / name
        if not s.is_file():
            continue
        if not d.is_file():
            shutil.copy2(s, d)
            continue
        if name == "test.log":
            if s.stat().st_size > d.stat().st_size:
                shutil.copy2(s, d)
        elif s.stat().st_mtime > d.stat().st_mtime:
            shutil.copy2(s, d)
    shutil.rmtree(src, ignore_errors=True)
def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}
def _merge_events(src: Path, dst: Path) -> None:
    """events.jsonl 按 seq 取并集（目标侧优先），排序后原子重写。"""
    entries: dict[int, dict] = {}
    for path, prefer in ((src, False), (dst, True)):
        if not path.is_file():
            continue
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(item, dict):
                        continue
                    seq = int(item.get("seq") or 0)
                    if seq <= 0:
                        continue
                    if prefer or seq not in entries:
                        entries[seq] = item
        except OSError:
            continue
    if not entries:
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for seq in sorted(entries):
            f.write(json.dumps(entries[seq], ensure_ascii=False) + "\n")
    os.replace(tmp, dst)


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
]
