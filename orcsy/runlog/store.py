"""运行台账存储 `RunStore`：run 目录、清理/迁移、读取与工件读写。"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import threading
import time
import weakref
from datetime import datetime
from pathlib import Path
from typing import Any

from orcsy.runlog.model import (
    _CONFLICT_DIR,
    _PARTIAL_SUFFIX,
    _RUN_ID_RE,
    ARTIFACTS,
    EVENT_TYPES,
    MAX_ARTIFACT_BYTES,
    MIGRATION_DONE,
    MIGRATION_FAILED,
    MIGRATION_IDLE,
    MIGRATION_RUNNING,
    SCHEMA_VERSION,
    _atomic_json,
    _clean_partials,
    _dir_size,
    _event_matches_agent,
    _free_bytes,
    _is_nested,
    _is_under,
    _json_safe,
    _merge_run_dirs,
    _move_dir,
    _now_iso,
    _remove_empty_project_dirs,
    _safe_component,
    _same_path,
    _same_volume,
    _test_delay,
    log,
)
from orcsy.runlog.recorder import RunRecorder


class RunStore:
    """一个进程一份；负责创建 run、查询回放、保留期清理与目录迁移。"""

    def __init__(self, root: Path | str, *, enabled: bool = True,
                 retention_days: int = 30, max_total_mb: int = 500,
                 state_path: Path | str | None = None,
                 journal_path: Path | str | None = None) -> None:
        self.root = Path(root)
        self.enabled = bool(enabled)
        self.retention_days = max(0, int(retention_days or 0))
        self.max_total_mb = max(0, int(max_total_mb or 0))
        self.state_path = Path(state_path) if state_path else None
        self.journal_path = Path(journal_path) if journal_path else None
        self._lock = threading.Lock()
        self._mig_lock = threading.RLock()
        self._last_prune = 0.0
        self._recorders: weakref.WeakSet = weakref.WeakSet()
        self._recorders_lock = threading.Lock()
        self._migration: dict = {
            "state": MIGRATION_IDLE, "old_root": "", "new_root": "",
            "total_runs": 0, "done_runs": 0, "total_bytes": 0,
            "done_bytes": 0, "current": "", "percent": 0.0,
            "started_at": "", "finished_at": "", "error": "",
        }
        self._migration_thread: threading.Thread | None = None
        if self.enabled:
            try:
                self.root.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                log.warning("运行台账根目录创建失败（忽略）：%s", e)
            self.prune()

    # ---- 路径 ----

    def _project_dir(self, project: str) -> Path:
        return self.root / _safe_component(project)

    def run_dir(self, project: str, run_id: str) -> Path:
        if not _RUN_ID_RE.match(str(run_id or "")):
            raise ValueError(f"非法 run_id：{run_id!r}")
        return self._project_dir(project) / str(run_id)

    @staticmethod
    def new_run_id(task_id: str) -> str:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        return f"{stamp}-{_safe_component(task_id)[:24]}-{secrets.token_hex(3)}"

    # ---- 创建 ----

    def new_run(self, project: str, task_id: str, **kwargs: Any) -> RunRecorder | None:
        if not self.enabled:
            return None
        self.maybe_prune()
        try:
            rec = RunRecorder(self, project, task_id, **kwargs)
            self._register_recorder(rec)
            return rec
        except Exception:  # noqa: BLE001 — 台账绝不能阻断任务
            log.warning("运行台账初始化失败（忽略）", exc_info=True)
            return None

    # ---- 配置与活跃 run 登记 ----

    def configure(self, *, enabled: bool | None = None,
                  retention_days: int | None = None,
                  max_total_mb: int | None = None) -> None:
        """原地更新选项（保留实例与活跃 recorder，供看板保存热生效）。"""
        with self._mig_lock:
            if enabled is not None:
                self.enabled = bool(enabled)
            if retention_days is not None:
                self.retention_days = max(0, int(retention_days or 0))
            if max_total_mb is not None:
                self.max_total_mb = max(0, int(max_total_mb or 0))
            if self.enabled:
                try:
                    self.root.mkdir(parents=True, exist_ok=True)
                except OSError:
                    pass
            self.write_state()

    def set_paths(self, state_path: Path | str | None,
                  journal_path: Path | str | None) -> None:
        self.state_path = Path(state_path) if state_path else None
        self.journal_path = Path(journal_path) if journal_path else None

    def _register_recorder(self, rec: RunRecorder) -> None:
        with self._recorders_lock:
            self._recorders.add(rec)

    def _unregister_recorder(self, rec: RunRecorder) -> None:
        with self._recorders_lock:
            self._recorders.discard(rec)

    def _snapshot_recorders(self) -> list[RunRecorder]:
        with self._recorders_lock:
            return [r for r in list(self._recorders) if not r._finished]

    # ---- 状态文件（last_root） ----

    def read_state(self) -> dict:
        if self.state_path is None or not self.state_path.is_file():
            return {}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def write_state(self) -> None:
        if self.state_path is None:
            return
        payload = {
            "schema_version": SCHEMA_VERSION,
            "last_root": str(self.root),
            "updated_at": _now_iso(),
        }
        _atomic_json(self.state_path, payload)

    # ---- 目录迁移 ----

    def is_migrating(self) -> bool:
        with self._mig_lock:
            return self._migration["state"] == MIGRATION_RUNNING

    def migration_status(self) -> dict:
        with self._mig_lock:
            return dict(self._migration)

    def adopt_root(self, root: Path | str) -> None:
        """直接采用一个已存在的 root（配置节缺失时的兼容路径，不迁移）。"""
        with self._mig_lock:
            self.root = Path(root)
            try:
                self.root.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            self.write_state()

    def relocate(self, target: Path | str, *, enabled: bool | None = None,
                 retention_days: int | None = None,
                 max_total_mb: int | None = None,
                 journal_path: Path | str | None = None,
                 state_path: Path | str | None = None,
                 background: bool = True) -> dict:
        """切换 root 并后台迁移旧数据。校验/磁盘检查失败抛异常。"""
        target = Path(target)
        with self._mig_lock:
            if self._migration["state"] == MIGRATION_RUNNING:
                raise RuntimeError("运行台账正在迁移，请等待完成")
            old = Path(self.root)
            if _same_path(old, target):
                if journal_path is not None:
                    self.journal_path = Path(journal_path)
                if state_path is not None:
                    self.state_path = Path(state_path)
                self.configure(enabled=enabled, retention_days=retention_days,
                               max_total_mb=max_total_mb)
                return self.migration_status()
            if _is_nested(old, target):
                raise ValueError("新旧台账目录不能互相包含（会递归迁移）")
            # 目标可写探针（存在但不是目录、或没有写权限时尽快失败）
            try:
                target.mkdir(parents=True, exist_ok=True)
                probe = target / f".probe-{secrets.token_hex(4)}"
                probe.write_text("ok", encoding="utf-8")
                probe.unlink()
            except OSError as e:
                raise ValueError(f"运行台账目录不可写：{target}（{e}）") from e
            if journal_path is not None:
                self.journal_path = Path(journal_path)
            if state_path is not None:
                self.state_path = Path(state_path)
            if enabled is not None:
                self.enabled = bool(enabled)
            if retention_days is not None:
                self.retention_days = max(0, int(retention_days or 0))
            if max_total_mb is not None:
                self.max_total_mb = max(0, int(max_total_mb or 0))
            # 先写 journal 再切 root：崩溃后按日志续跑
            self._write_journal({
                "schema_version": SCHEMA_VERSION,
                "old_root": str(old),
                "new_root": str(target),
                "state": MIGRATION_RUNNING,
                "started_at": _now_iso(),
            })
            self.root = target
            try:
                self.root.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            self.write_state()
            self._migration = {
                "state": MIGRATION_RUNNING, "old_root": str(old),
                "new_root": str(target), "total_runs": 0, "done_runs": 0,
                "total_bytes": 0, "done_bytes": 0, "current": "",
                "percent": 0.0, "started_at": _now_iso(),
                "finished_at": "", "error": "",
            }
            if background:
                self._migration_thread = threading.Thread(
                    target=self._migrate, args=(old, target),
                    name="orcsy-runlog-migrate", daemon=True)
                self._migration_thread.start()
                return dict(self._migration)
            self._migrate(old, target)
            return self.migration_status()

    def retry_migration(self, *, background: bool = True) -> dict:
        """失败后按 journal 记录的原方向重试。"""
        with self._mig_lock:
            journal = self._read_journal()
            if self._migration["state"] != MIGRATION_FAILED:
                raise ValueError("当前没有失败的迁移任务")
            old, new = journal.get("old_root"), journal.get("new_root")
            if not old or not new:
                raise ValueError("迁移日志缺失，无法重试")
            # 失败后 root 已指向新目录；重试以 journal 的 old 为源
            self.root = Path(str(old))
            self._migration["state"] = MIGRATION_IDLE
        return self.relocate(new, journal_path=self.journal_path,
                             state_path=self.state_path,
                             background=background)

    def resume_if_needed(self, *, background: bool = True) -> bool:
        """启动时读取 journal：未完成则续跑。返回是否启动了迁移。"""
        journal = self._read_journal()
        if not journal or journal.get("state") == MIGRATION_DONE:
            return False
        if int(journal.get("schema_version") or 0) != SCHEMA_VERSION:
            self._update_migration(state=MIGRATION_FAILED,
                                   error="迁移日志版本不受支持，请手动处理")
            return False
        old = Path(str(journal.get("old_root") or ""))
        new = Path(str(journal.get("new_root") or ""))
        if not str(old) or not str(new):
            self._update_migration(state=MIGRATION_FAILED,
                                   error="迁移日志缺少目录信息")
            return False
        with self._mig_lock:
            if self._migration["state"] == MIGRATION_RUNNING:
                return False
            self.root = new
            try:
                self.root.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            self.write_state()
            self._migration.update({
                "state": MIGRATION_RUNNING, "old_root": str(old),
                "new_root": str(new), "started_at": _now_iso(),
                "finished_at": "", "error": "", "percent": 0.0,
                "done_runs": 0, "done_bytes": 0, "current": "",
            })
            if background:
                self._migration_thread = threading.Thread(
                    target=self._migrate, args=(old, new),
                    name="orcsy-runlog-migrate", daemon=True)
                self._migration_thread.start()
                return True
            self._migrate(old, new)
            return True

    # ---- 迁移实现 ----

    def _migrate(self, old: Path, new: Path) -> None:
        try:
            # 上次中断可能留下目标侧半成品：先清理再搬（源侧由 _scan_runs 清）
            _clean_partials(new)
            runs = self._scan_runs(old)
            total_bytes = sum(r["size"] for r in runs)
            self._update_migration(state=MIGRATION_RUNNING,
                                   total_runs=len(runs),
                                   total_bytes=total_bytes,
                                   current="", error="")
            free = _free_bytes(new)
            if free and free < total_bytes * 1.1 and not _same_volume(old, new):
                raise OSError(
                    f"目标目录剩余空间不足：需要约 {total_bytes * 1.1 / 1048576:.1f} MB，"
                    f"当前 {free / 1048576:.1f} MB")

            # P1 活跃 run：暂停写入 → 复制 → 重指向（seq 在内存中继续）
            for rec in self._snapshot_recorders():
                with rec._lock:
                    if rec._finished or not rec.dir.is_dir():
                        continue
                    if not _is_under(rec.dir, old):
                        continue
                    new_dir = new / rec.dir.parent.name / rec.dir.name
                    try:
                        rec.relocate(new_dir)
                        self._update_migration(
                            done_runs=self._migration["done_runs"] + 1,
                            done_bytes=self._migration["done_bytes"]
                            + _dir_size(new_dir),
                            current=f"{rec.project}/{rec.run_id}")
                    except OSError as e:
                        log.warning("活跃 run 迁移失败（任务继续执行）：%s", e)

            # P2 其余 run（含迁移期间刚结束、已转入旧目录的）
            for run in self._scan_runs(old):
                src, project, run_id = run["path"], run["project"], run["run_id"]
                dst = new / project / run_id
                self._update_migration(current=f"{project}/{run_id}")
                try:
                    if dst.exists():
                        _merge_run_dirs(src, dst)
                    else:
                        _move_dir(src, dst)
                except OSError as e:
                    # 单个 run 失败不终止整体：保留源目录，记录后继续
                    log.warning("run 迁移失败（保留原目录）：%s：%s", src, e)
                    self._migration["error"] = f"{src.name}: {e}"
                    continue
                self._update_migration(
                    done_runs=self._migration["done_runs"] + 1,
                    done_bytes=self._migration["done_bytes"] + run["size"])
                _test_delay()

            _remove_empty_project_dirs(old)
            self._update_migration(state=MIGRATION_DONE, percent=100.0,
                                   current="", finished_at=_now_iso())
            self.write_state()
            self._delete_journal()
        except Exception as e:  # noqa: BLE001 — 迁移失败保留数据，状态可查
            log.exception("运行台账目录迁移失败")
            self._update_migration(state=MIGRATION_FAILED, error=str(e),
                                   finished_at=_now_iso())
            self._write_journal({
                "schema_version": SCHEMA_VERSION,
                "old_root": str(old), "new_root": str(new),
                "state": MIGRATION_FAILED, "error": str(e),
                "started_at": self._migration.get("started_at") or _now_iso(),
            })

    @staticmethod
    def _scan_runs(root: Path) -> list[dict]:
        out: list[dict] = []
        if not root.is_dir():
            return out
        for pdir in sorted(p for p in root.iterdir() if p.is_dir()):
            if pdir.name == _CONFLICT_DIR:
                continue
            for rdir in sorted(p for p in pdir.iterdir() if p.is_dir()):
                if rdir.name.endswith(_PARTIAL_SUFFIX):
                    shutil.rmtree(rdir, ignore_errors=True)
                    continue
                out.append({"project": pdir.name, "run_id": rdir.name,
                            "path": rdir, "size": _dir_size(rdir)})
        return out

    def _update_migration(self, **fields: Any) -> None:
        with self._mig_lock:
            self._migration.update(fields)
            total_r = int(self._migration.get("total_runs") or 0)
            done_r = int(self._migration.get("done_runs") or 0)
            total_b = int(self._migration.get("total_bytes") or 0)
            done_b = int(self._migration.get("done_bytes") or 0)
            if total_b > 0:
                pct = done_b / total_b * 100
            elif total_r > 0:
                pct = done_r / total_r * 100
            else:
                pct = 0.0
            if self._migration.get("state") == MIGRATION_DONE:
                self._migration["percent"] = 100.0
            else:
                self._migration["percent"] = round(
                    min(99.9, max(0.0, pct)), 1)

    # ---- journal ----

    def _read_journal(self) -> dict:
        if self.journal_path is None or not self.journal_path.is_file():
            return {}
        try:
            data = json.loads(self.journal_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_journal(self, payload: dict) -> None:
        if self.journal_path is None:
            return
        _atomic_json(self.journal_path, payload)

    def _delete_journal(self) -> None:
        if self.journal_path is None:
            return
        try:
            self.journal_path.unlink(missing_ok=True)
        except OSError:
            pass


    # ---- 查询 ----

    def _iter_meta(self, project: str | None = None):
        if not self.root.is_dir():
            return
        project_dirs = ([self._project_dir(project)] if project
                        else sorted(p for p in self.root.iterdir() if p.is_dir()))
        for pdir in project_dirs:
            if not pdir.is_dir():
                continue
            for rdir in sorted((p for p in pdir.iterdir() if p.is_dir()), reverse=True):
                meta_path = rdir / "meta.json"
                if not meta_path.is_file():
                    continue
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(meta, dict):
                    meta.setdefault("run_id", rdir.name)
                    yield meta, rdir

    def list_runs(self, project: str | None = None, task_id: str = "",
                  limit: int = 50, agent: str = "") -> list[dict]:
        if not self.enabled:
            return []
        out: list[dict] = []
        want = str(task_id or "").strip()
        want_agent = str(agent or "").strip().lower()
        for meta, rdir in self._iter_meta(project):
            if want and str(meta.get("task_id") or "") != want:
                continue
            if want_agent and want_agent not in str(meta.get("agent_name") or "").lower():
                continue
            out.append({
                "run_id": meta.get("run_id") or rdir.name,
                "project": meta.get("project") or "",
                "task_id": meta.get("task_id") or "",
                "role": meta.get("role") or "",
                "agent_name": meta.get("agent_name") or "",
                "model": meta.get("model") or "",
                "started_at": meta.get("started_at") or "",
                "finished_at": meta.get("finished_at") or "",
                "outcome": meta.get("outcome") or "",
                "exit_reason": meta.get("exit_reason") or "",
                "event_count": int(meta.get("event_count") or 0),
                "review_verdict": meta.get("review_verdict") or "",
                "commit": meta.get("commit") or "",
                "tokens": meta.get("tokens") or {},
            })
        out.sort(key=lambda r: (r["started_at"], r["run_id"]), reverse=True)
        return out[:max(1, min(int(limit or 50), 500))]

    def append_event(self, project: str, run_id: str, kind: str,
                     actor: str = "agent", **data: Any) -> bool:
        """向已结束的 run 追加事件（如 agent 收尾后的 replan_trigger）。

        RunRecorder 在 run 结束时已 close；重规划/人工回滚是任务生命周期之外的
        旁路，必须仍能留痕。只更新 events.jsonl 与 meta.event_count，失败静默。
        """
        if not self.enabled or kind not in EVENT_TYPES:
            return False
        rdir = self.run_dir(project, run_id)
        meta_path = rdir / "meta.json"
        if not meta_path.is_file():
            return False
        with self._lock:
            return self._append_event_locked(rdir, meta_path, kind, actor, data)

    def _append_event_locked(self, rdir: Path, meta_path: Path, kind: str,
                             actor: str, data: dict) -> bool:
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            seq = int(meta.get("event_count") or 0)
            entry = {
                "seq": seq + 1,
                "ts": _now_iso(),
                "type": kind,
                "actor": str(actor or "agent")[:80],
                "data": _json_safe(data),
            }
            with open(rdir / "events.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + chr(10))
            meta["event_count"] = seq + 1
            tmp = meta_path.with_name(meta_path.name + ".tmp")
            tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            os.replace(tmp, meta_path)
            return True
        except (OSError, ValueError):
            return False

    def load_run(self, project: str, run_id: str, *, offset: int = 0,
                 limit: int = 2000, agent: str = "") -> dict:
        rdir = self.run_dir(project, run_id)
        meta_path = rdir / "meta.json"
        if not meta_path.is_file():
            raise FileNotFoundError("运行记录不存在")
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ValueError(f"运行记录损坏：{e}") from e
        events: list[dict] = []
        total = 0
        want_agent = str(agent or "").strip().lower()
        ev_path = rdir / "events.jsonl"
        if ev_path.is_file():
            try:
                with open(ev_path, encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            entry = json.loads(line)
                        except ValueError:
                            continue
                        if want_agent and not _event_matches_agent(entry, want_agent):
                            continue
                        total += 1
                        if total <= max(0, int(offset)):
                            continue
                        if len(events) >= max(1, min(int(limit or 2000), 5000)):
                            continue
                        events.append(entry)
            except OSError:
                pass
        artifacts = []
        for name in ARTIFACTS:
            p = rdir / name
            if p.is_file():
                try:
                    artifacts.append({"name": name, "size": p.stat().st_size})
                except OSError:
                    pass
        review_issues: list[dict] = []
        review_payload: dict = {}
        try:
            review_payload = json.loads(
                (rdir / "review.json").read_text(encoding="utf-8"))
            if isinstance(review_payload.get("issues"), list):
                review_issues = [
                    i for i in review_payload["issues"] if isinstance(i, dict)
                ]
        except (OSError, ValueError):
            review_payload = {}
        return {"meta": meta, "events": events, "event_total": total,
                "offset": int(offset), "artifacts": artifacts,
                "review_issues": review_issues,
                "review_summary": str(review_payload.get("summary") or ""),
                "review_verdict": str(review_payload.get("verdict") or "")}

    def review_issues_for_task(self, project: str, task_id: str,
                               limit: int = 200) -> list[dict]:
        """读取该任务历史 review.json 的问题（含人工裁决），最新 run 在前。

        用于下一轮审查：人工已驳回/撤回的问题按 fingerprint 过滤；执行 Agent
        的申诉也按 issue_id 映射到上一轮问题。只读结构化字段，不执行任何动作。
        """
        if not self.enabled:
            return []
        out: list[dict] = []
        for run in self.list_runs(project=project, task_id=task_id, limit=50):
            run_id = str(run.get("run_id") or "")
            try:
                data = json.loads(
                    (self.run_dir(project, run_id) / "review.json")
                    .read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            issues = data.get("issues") if isinstance(data, dict) else None
            if not isinstance(issues, list):
                continue
            for issue in issues:
                if not isinstance(issue, dict):
                    continue
                item = dict(issue)
                item["run_id"] = run_id
                item.setdefault("fingerprint",
                                f"{item.get('file') or ''}|"
                                f"{int(item.get('line') or 0)}|"
                                f"{item.get('severity') or ''}")
                out.append(item)
            if len(out) >= max(1, min(int(limit or 200), 500)):
                break
        return out[:max(1, min(int(limit or 200), 500))]

    def update_review_issue(self, project: str, run_id: str, issue_id: str,
                            **fields: Any) -> dict | None:
        """更新 review.json 中某条问题的裁决字段；返回更新后的问题。"""
        if not self.enabled:
            return None
        try:
            path = self.run_dir(project, run_id) / "review.json"
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        issues = data.get("issues") if isinstance(data, dict) else None
        if not isinstance(issues, list):
            return None
        updated = None
        for issue in issues:
            if not isinstance(issue, dict):
                continue
            if str(issue.get("issue_id") or "") != str(issue_id):
                continue
            for key, value in fields.items():
                if value is not None:
                    issue[key] = value
            updated = issue
            break
        if updated is None:
            return None
        try:
            self.write_artifact(
                project, run_id, "review.json",
                json.dumps(data, ensure_ascii=False, indent=2))
        except Exception:  # noqa: BLE001 — 工件写入失败不抛出
            return None
        return updated

    def review_issue_stats(self, project: str, run_id: str) -> dict:
        """读取 review.json 的问题统计（VAL-02 人工采纳率/误报率的基础）。

        只读取结构化字段，不返回问题正文；坏文件/无审查工件返回空统计。
        """
        p = self.run_dir(project, run_id) / "review.json"
        empty = {"total": 0, "verified": 0, "unverified": 0, "pre_existing": 0,
                 "by_severity": {}, "accepted": 0, "rejected": 0,
                 "withdrawn": 0, "pending": 0, "evidence_downgraded": 0}
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return empty
        if isinstance(data, dict):
            empty["evidence_downgraded"] = int(data.get("evidence_downgraded") or 0)
        issues = data.get("issues") if isinstance(data, dict) else None
        if not isinstance(issues, list):
            return empty
        for issue in issues:
            if not isinstance(issue, dict):
                continue
            empty["total"] += 1
            if issue.get("pre_existing"):
                empty["pre_existing"] += 1
            if issue.get("verified", True):
                empty["verified"] += 1
            else:
                empty["unverified"] += 1
            sev = str(issue.get("severity") or "unknown")
            empty["by_severity"][sev] = empty["by_severity"].get(sev, 0) + 1
            disp = str(issue.get("disposition") or "")
            if disp in ("accepted", "rejected", "withdrawn"):
                empty[disp] += 1
            else:
                empty["pending"] += 1
        return empty

    def read_artifact(self, project: str, run_id: str, name: str) -> tuple[bytes, str]:
        if name not in ARTIFACTS:
            raise ValueError("工件名不在白名单内")
        p = self.run_dir(project, run_id) / name
        if not p.is_file():
            raise FileNotFoundError("工件不存在")
        mime = "application/json" if name.endswith(".json") else \
               ("text/x-diff" if name.endswith(".patch") else "text/plain")
        return p.read_bytes(), mime

    def write_artifact(self, project: str, run_id: str, name: str,
                       content: str | bytes) -> bool:
        """向已结束的 run 覆写工件（人工回滚后更新 transaction.json 等）。

        只允许非 meta/events 的白名单工件；失败静默返回 False，调用方不阻断。
        """
        if name not in ARTIFACTS or name in ("meta.json", "events.jsonl"):
            return False
        data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        if len(data) > MAX_ARTIFACT_BYTES:
            data = data[:MAX_ARTIFACT_BYTES]
        try:
            path = self.run_dir(project, run_id) / name
            if not path.parent.is_dir():
                return False
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)
            return True
        except (OSError, ValueError):
            return False

    # ---- 保留期清理 ----

    def maybe_prune(self) -> None:
        now = time.time()
        if now - self._last_prune < 3600:
            return
        self._last_prune = now
        self.prune()

    def prune(self) -> None:
        """按保留天数与总占用清理最旧的 run；迁移期间不清理。"""
        if not self.enabled or not self.root.is_dir() or self.is_migrating():
            return
        cutoff = (time.time() - self.retention_days * 86400
                  if self.retention_days > 0 else 0)
        runs: list[tuple[float, Path]] = []
        for pdir in self.root.iterdir():
            if not pdir.is_dir():
                continue
            for rdir in pdir.iterdir():
                if not rdir.is_dir():
                    continue
                try:
                    mtime = rdir.stat().st_mtime
                except OSError:
                    continue
                if cutoff and mtime < cutoff:
                    shutil.rmtree(rdir, ignore_errors=True)
                    continue
                runs.append((mtime, rdir))
        if self.max_total_mb <= 0:
            return
        limit = self.max_total_mb * 1024 * 1024
        total = _dir_size(self.root)
        for _mtime, rdir in sorted(runs):          # 最旧的先删
            if total <= limit:
                break
            size = _dir_size(rdir)
            shutil.rmtree(rdir, ignore_errors=True)
            total -= size


__all__ = [
    "RunStore",
]
