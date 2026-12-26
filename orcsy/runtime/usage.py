"""模型用量台账：每个任务结束追加一条记录，看板展示各项目与总体用量。

记录内容：时间、项目、任务 ID、结果、轮数、输入/输出 tokens、模型名。
落盘为 JSONL（<配置目录>/logs/usage.jsonl，追加写、崩溃安全）；内存缓存
一份供 full_state 每 5s 轮询零成本聚合，无需反复读盘。条目数超上限时截断
最旧记录（内存与磁盘同步），防止无限增长。
"""

from __future__ import annotations

import json
import tempfile
import threading
import time
from pathlib import Path

from orcsy.runtime.logging_setup import get_logger

log = get_logger("usage")

# 内存与落盘的条目上限：超出截断最旧记录（单条约 150B，2 万条约 3MB 封顶）
_MAX_ENTRIES = 20000


def usage_store_path(config: object = None) -> Path:
    """台账路径：与 orcsy.log / install.log 同目录（配置目录/logs/）。

    无配置时退回 %TEMP%（自检/测试兜底，风格同 updater.install_log_path）。
    """
    src = getattr(config, "source_path", None) if config is not None else None
    if src:
        return Path(src).parent / "logs" / "usage.jsonl"
    return Path(tempfile.gettempdir()) / "orcsy-usage.jsonl"


# 审查记录的 outcome 只认这套结论词表（历史脏数据按「审查通过」归位）
_REVIEW_VERDICTS = {"pass", "fail", "error", "skipped"}


def entry_role_key(entry: dict) -> str:
    """一条台账记录归属的角色桶：team_role 优先；无角色时审查进 review、执行进 solo。

    「按 Agent 角色用量」的聚合行与展开明细都必须用这一个函数判桶，
    否则会出现「行有数、展开为空」（runlog 台账里根本没有 review 这个 role 值）。
    """
    role_raw = str(entry.get("role") or "").strip()
    if role_raw:
        return role_raw
    return "review" if entry.get("kind") == "review" else "solo"


def entry_outcome(entry: dict) -> str:
    """规范化后的 outcome：审查记录越界值归位为 pass，任务记录原样返回。"""
    outcome = str(entry.get("outcome") or "")
    if entry.get("kind") == "review" and outcome not in _REVIEW_VERDICTS:
        return "pass"
    return outcome


class UsageStore:
    """一个进程一份；record 线程安全（调度线程写、Web 线程读）。"""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._entries: list[dict] = []
        self._load()

    # ---- 读写 ----

    def _load(self) -> None:
        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError:
            return  # 首次运行无台账属正常
        entries: list[dict] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue  # 半行/脏行跳过，不让台账损坏拖垮看板
            if isinstance(e, dict):
                entries.append(e)
        self._entries = entries[-_MAX_ENTRIES:]

    def record(self, project: str, task_id: str, outcome: str, turns: int,
               prompt_tokens: int, completion_tokens: int,
               model: str = "", kind: str = "task",
               role: str = "", agent_name: str = "",
               cached_tokens: int = 0, cache_write_tokens: int = 0) -> dict:
        """追加一条用量记录；写盘失败只记日志，绝不影响任务本身。

        kind：task（执行 Agent，默认）/ review（审查 Agent）——审查的 token
        消耗单列可核算；聚合视图对缺省 kind 兼容（旧记录视为 task）。
        role / agent_name：项目小组模式下记录执行成员角色（pm/backend/frontend/qa）。
        """
        entry = {
            "ts": time.time(),
            "at": time.strftime("%Y-%m-%d %H:%M"),
            "project": str(project),
            "task_id": str(task_id),
            "outcome": str(outcome),
            "turns": int(turns or 0),
            "prompt_tokens": int(prompt_tokens or 0),
            "completion_tokens": int(completion_tokens or 0),
            "cached_tokens": int(cached_tokens or 0),
            "cache_write_tokens": int(cache_write_tokens or 0),
            "model": str(model or ""),
            "kind": str(kind or "task"),
            "role": str(role or ""),
            "agent_name": str(agent_name or ""),
        }
        with self._lock:
            self._entries.append(entry)
            overflow = len(self._entries) - _MAX_ENTRIES
            if overflow > 0:
                self._entries = self._entries[overflow:]
                self._rewrite_disk()
            else:
                self._append_disk(entry)
        return entry

    def entries(self, days: int | None = None) -> list[dict]:
        """返回台账记录副本；days 指定时只返回最近 N 天（OBS-01 指标用）。"""
        cutoff = time.time() - float(days) * 86400 if days else 0.0
        with self._lock:
            return [dict(e) for e in self._entries
                    if float(e.get("ts") or 0) >= cutoff]

    def _append_disk(self, entry: dict) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError as e:
            log.warning("用量记录写盘失败（不影响任务）：%s", e)

    def _rewrite_disk(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                for e in self._entries:
                    f.write(json.dumps(e, ensure_ascii=False) + "\n")
        except OSError as e:
            log.warning("用量台账截断重写失败（不影响任务）：%s", e)

    # ---- 聚合（full_state 用） ----

    def summary(self, days: int = 14) -> dict:
        """总体 + 各项目 + 近 N 天逐日 + 最近记录（倒序）。"""
        with self._lock:
            entries = list(self._entries)

        # 历史脏数据兼容：某开发态曾把审查记录的 outcome 写成任务结果（done）。
        # 审查记录的 outcome 只认审查结论词表，越界的按「审查通过」归位，
        # 保证「最近任务记录」的 outcome 列永远是干净的两套词汇之一
        entries = [{**e, "outcome": entry_outcome(e)} for e in entries]

        def blank() -> dict:
            return {"tasks": 0, "turns": 0, "prompt_tokens": 0, "completion_tokens": 0,
                    "cached_tokens": 0, "cache_write_tokens": 0}

        total = blank()
        projects: dict[str, dict] = {}
        roles: dict[str, dict] = {}
        # 角色内按成员细分（项目小组模式）：key = "role|agent_name"
        members: dict[str, dict] = {}
        for e in entries:
            total["tasks"] += 1
            total["turns"] += int(e.get("turns") or 0)
            total["prompt_tokens"] += int(e.get("prompt_tokens") or 0)
            total["completion_tokens"] += int(e.get("completion_tokens") or 0)
            total["cached_tokens"] += int(e.get("cached_tokens") or 0)
            total["cache_write_tokens"] += int(e.get("cache_write_tokens") or 0)
            p = projects.setdefault(e.get("project") or "?", blank())
            p["tasks"] += 1
            p["turns"] += int(e.get("turns") or 0)
            p["prompt_tokens"] += int(e.get("prompt_tokens") or 0)
            p["completion_tokens"] += int(e.get("completion_tokens") or 0)
            p["cached_tokens"] += int(e.get("cached_tokens") or 0)
            p["cache_write_tokens"] += int(e.get("cache_write_tokens") or 0)
            at = e.get("at") or ""
            if at > p.get("last_at", ""):
                p["last_at"] = at
            # 按角色聚合：判桶统一走 entry_role_key（与展开明细同口径）——
            # 有 team_role 的归该角色（含其触发的审查，review 记录的角色/成员
            # 记的是被审查任务的执行者）；无角色时审查进 review、执行进 solo
            role_key = entry_role_key(e)
            r = roles.setdefault(role_key, blank())
            r["tasks"] += 1
            r["turns"] += int(e.get("turns") or 0)
            r["prompt_tokens"] += int(e.get("prompt_tokens") or 0)
            r["completion_tokens"] += int(e.get("completion_tokens") or 0)
            r["cached_tokens"] += int(e.get("cached_tokens") or 0)
            r["cache_write_tokens"] += int(e.get("cache_write_tokens") or 0)
            # 成员明细：小组模式执行记录带 agent_name；审查归属触发它的成员
            # （review 记录的 role/agent_name = 被审查任务的执行成员）
            agent = str(e.get("agent_name") or "").strip()
            if agent:
                m = members.setdefault(f"{role_key}|{agent}", blank())
                m["tasks"] += 1
                m["turns"] += int(e.get("turns") or 0)
                m["prompt_tokens"] += int(e.get("prompt_tokens") or 0)
                m["completion_tokens"] += int(e.get("completion_tokens") or 0)
                m["cached_tokens"] += int(e.get("cached_tokens") or 0)
                m["cache_write_tokens"] += int(e.get("cache_write_tokens") or 0)

        proj_list = [{"name": name, **agg} for name, agg in projects.items()]
        # 按总 tokens 降序，用量大户排前面
        proj_list.sort(key=lambda x: x["prompt_tokens"] + x["completion_tokens"],
                       reverse=True)
        role_list = [{"role": rkey, **agg} for rkey, agg in roles.items()]
        role_list.sort(key=lambda x: x["prompt_tokens"] + x["completion_tokens"],
                       reverse=True)
        # 成员明细挂到所属角色的行上（同名成员跨角色极少见，以 role|agent 定位）
        member_list = [{"role": k.split("|", 1)[0], "agent": k.split("|", 1)[1], **agg}
                       for k, agg in members.items()]
        member_list.sort(key=lambda x: x["prompt_tokens"] + x["completion_tokens"],
                         reverse=True)
        for row in role_list:
            row["members"] = [m for m in member_list if m["role"] == row["role"]]

        # 近 N 天逐日（含零值天，趋势图横轴稳定）
        day_map: dict[str, dict] = {}
        now = time.localtime()
        for offset in range(days - 1, -1, -1):
            day = time.strftime("%Y-%m-%d",
                                time.localtime(time.mktime(now) - offset * 86400))
            day_map[day] = {"date": day, **blank()}
        for e in entries:
            day = time.strftime("%Y-%m-%d", time.localtime(float(e.get("ts") or 0)))
            if day in day_map:
                d = day_map[day]
                d["tasks"] += 1
                d["turns"] += int(e.get("turns") or 0)
                d["prompt_tokens"] += int(e.get("prompt_tokens") or 0)
                d["completion_tokens"] += int(e.get("completion_tokens") or 0)
                d["cached_tokens"] += int(e.get("cached_tokens") or 0)
                d["cache_write_tokens"] += int(e.get("cache_write_tokens") or 0)

        return {
            "total": total,
            "projects": proj_list,
            "roles": role_list,
            "days": list(day_map.values()),
            # 最近记录任务与审查同框（kind 字段区分），前端按 kind 分轨渲染
            # badge：任务用完成/受阻，审查用「🔍 审查通过」等独立词汇——
            # 不再把审查记录一刀切隐藏（审查结论解释了任务为何受阻/待审）
            "recent": list(reversed(entries[-20:])),
        }

    def role_entries(self, role: str, limit: int = 30) -> list[dict]:
        """按角色取明细记录（时间倒序），口径与 summary 的角色聚合完全一致。

        看板「按 Agent 角色用量」展开行用它：角色行是聚合桶，明细必须来自
        同一台账、同一 role_key 规则，否则会出现「行有数、展开为空」——
        runlog 台账的 role 只有 ''/pm/backend/...，压根没有 review 这个值，
        用 /api/runs 按 review 过滤必然为空（历史 bug）。
        """
        want = str(role or "").strip()
        if not want:
            return []
        with self._lock:
            entries = list(self._entries)
        out: list[dict] = []
        for e in reversed(entries):  # 新→旧
            if entry_role_key(e) != want:
                continue
            out.append({
                "at": e.get("at") or "",
                "project": e.get("project") or "",
                "task_id": e.get("task_id") or "",
                "outcome": entry_outcome(e),
                "kind": str(e.get("kind") or "task"),
                "turns": int(e.get("turns") or 0),
                "prompt_tokens": int(e.get("prompt_tokens") or 0),
                "completion_tokens": int(e.get("completion_tokens") or 0),
                "cached_tokens": int(e.get("cached_tokens") or 0),
                "cache_write_tokens": int(e.get("cache_write_tokens") or 0),
                "model": e.get("model") or "",
                "agent_name": e.get("agent_name") or "",
            })
            if len(out) >= max(1, min(int(limit or 30), 500)):
                break
        return out


# 进程级单例：executor（记录方）与 AppState（展示方）共用，
# 免跨 Scheduler/Agent/Executor 构造器透传（同 approvals.get_manager 模式）
_STORE: UsageStore | None = None
_STORE_LOCK = threading.Lock()


def init_usage_store(config: object) -> UsageStore:
    """按配置锚定台账路径（Scheduler/AppState 启动时调用，幂等）。"""
    global _STORE
    path = usage_store_path(config)
    with _STORE_LOCK:
        if _STORE is None or _STORE.path != path:
            _STORE = UsageStore(path)
        return _STORE


def get_usage_store() -> UsageStore:
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            _STORE = UsageStore(usage_store_path(None))
        return _STORE
