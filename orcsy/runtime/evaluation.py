"""盲测评测资产（ECO-01）与可导出工件（ECO-02）。

v1 能力：
- 读取 ``eval.yaml`` 清单：任务集、基线、验收命令、盲测/留出划分、评分与人工耗时；
- 执行验收命令（argv、无 shell、超时/输出上限、脱敏），结合任务结果计算成功率；
- 留出集（heldout）若标注 ``tuning_used: true`` 直接拒绝，保证未参与调参；
- 输出带版本/口径定义的 JSON 报告；可导出工件包（清单、报告、提示词模板、
  工具 schema、策略快照、运行轨迹摘要、校验和、复现说明）。

清单示例见 docs/design-evaluation.md。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from orcsy.runlog import redact_text
from orcsy.tasks.model import parse_task_file

FORMAT_VERSION = "orcsy-eval-report-1"
MANIFEST_VERSION = 1
VALID_KINDS = ("bugfix", "tests", "review", "feature")
VALID_SPLITS = ("blind", "heldout")
VALID_OUTCOMES = ("done", "blocked", "cancelled", "open", "unknown")
MAX_ACCEPTANCE_OUTPUT = 4000
ACCEPTANCE_TIMEOUT = 600


@dataclass
class EvalTask:
    id: str
    kind: str
    split: str = "blind"
    task_id: str = ""
    baseline: str = ""
    acceptance: list[list[str]] = field(default_factory=list)
    outcome: str = ""
    review_verdict: str = ""
    manual_revision_minutes: float = 0.0
    waiting_minutes: float = 0.0
    tuning_used: bool = False

    def to_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "split": self.split,
            "task_id": self.task_id, "baseline": self.baseline,
            "acceptance": [list(cmd) for cmd in self.acceptance],
            "outcome": self.outcome, "review_verdict": self.review_verdict,
            "manual_revision_minutes": self.manual_revision_minutes,
            "waiting_minutes": self.waiting_minutes,
            "tuning_used": self.tuning_used,
        }


@dataclass
class EvalManifest:
    name: str
    version: int
    baseline: str
    tasks: list[EvalTask]
    project: str = ""
    manual_success_rate: float | None = None
    manual_revision_minutes: float | None = None

    def to_dict(self) -> dict:
        return {
            "name": self.name, "version": self.version,
            "baseline": self.baseline, "project": self.project,
            "manual_success_rate": self.manual_success_rate,
            "manual_revision_minutes": self.manual_revision_minutes,
            "tasks": [t.to_dict() for t in self.tasks],
        }


def load_manifest(path: Path) -> EvalManifest:
    import yaml

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except OSError as e:
        raise ValueError(f"无法读取评测清单：{e}") from e
    except yaml.YAMLError as e:
        raise ValueError(f"评测清单 YAML 解析失败：{e}") from e
    if not isinstance(raw, dict):
        raise ValueError("评测清单必须是 YAML 对象")
    name = str(raw.get("name") or "").strip()
    if not name:
        raise ValueError("评测清单缺少 name")
    try:
        version = int(raw.get("version", MANIFEST_VERSION))
    except (TypeError, ValueError) as e:
        raise ValueError(f"version 必须是整数：{e}") from e
    baseline = str(raw.get("baseline") or "").strip()
    if not baseline:
        raise ValueError("评测清单缺少 baseline（冻结基线 commit）")
    tasks_raw = raw.get("tasks")
    if not isinstance(tasks_raw, list) or not tasks_raw:
        raise ValueError("评测清单 tasks 必须是非空数组")
    if len(tasks_raw) > 200:
        raise ValueError("评测任务最多 200 条")
    tasks: list[EvalTask] = []
    seen: set[str] = set()
    for idx, item in enumerate(tasks_raw, 1):
        if not isinstance(item, dict):
            raise ValueError(f"tasks[{idx}] 必须是对象")
        tid = str(item.get("id") or "").strip()
        if not tid or tid in seen:
            raise ValueError(f"tasks[{idx}].id 缺失或重复")
        seen.add(tid)
        kind = str(item.get("kind") or "bugfix").strip().lower()
        if kind not in VALID_KINDS:
            raise ValueError(f"任务 {tid} 的 kind 必须是 {'/'.join(VALID_KINDS)}")
        split = str(item.get("split") or "blind").strip().lower()
        if split not in VALID_SPLITS:
            raise ValueError(f"任务 {tid} 的 split 必须是 blind / heldout")
        acceptance_raw = item.get("acceptance") or []
        if not isinstance(acceptance_raw, list):
            raise ValueError(f"任务 {tid} 的 acceptance 必须是 argv 数组的数组")
        acceptance: list[list[str]] = []
        for cmd in acceptance_raw:
            if (not isinstance(cmd, list) or not cmd
                    or any(not isinstance(x, str) or not x.strip() for x in cmd)):
                raise ValueError(f"任务 {tid} 的 acceptance 每项必须是非空字符串 argv")
            acceptance.append(list(cmd))
        outcome = str(item.get("outcome") or "").strip().lower()
        if outcome and outcome not in VALID_OUTCOMES:
            raise ValueError(f"任务 {tid} 的 outcome 不合法：{outcome}")
        tuning_used = bool(item.get("tuning_used", False))
        if split == "heldout" and tuning_used:
            raise ValueError(f"留出任务 {tid} 不得标注 tuning_used: true（会破坏盲测）")
        try:
            revision = float(item.get("manual_revision_minutes", 0) or 0)
            waiting = float(item.get("waiting_minutes", 0) or 0)
        except (TypeError, ValueError) as e:
            raise ValueError(f"任务 {tid} 的人工耗时字段必须是数字：{e}") from e
        tasks.append(EvalTask(
            id=tid, kind=kind, split=split,
            task_id=str(item.get("task_id") or "").strip(),
            baseline=str(item.get("baseline") or "").strip(),
            acceptance=acceptance, outcome=outcome,
            review_verdict=str(item.get("review_verdict") or "").strip(),
            manual_revision_minutes=max(0.0, revision),
            waiting_minutes=max(0.0, waiting),
            tuning_used=tuning_used))
    manual_rate = raw.get("manual_success_rate")
    manual_rev = raw.get("manual_revision_minutes")
    try:
        manual_success_rate = (float(manual_rate) if manual_rate is not None else None)
        manual_revision_minutes = (float(manual_rev) if manual_rev is not None else None)
    except (TypeError, ValueError) as e:
        raise ValueError(f"manual_* 字段必须是数字：{e}") from e
    return EvalManifest(name=name, version=version, baseline=baseline,
                        tasks=tasks, project=str(raw.get("project") or "").strip(),
                        manual_success_rate=manual_success_rate,
                        manual_revision_minutes=manual_revision_minutes)


def _task_outcome(project: Path, task_id: str) -> tuple[str, str]:
    if not task_id:
        return "", ""
    tasks_dir = project / "tasks"
    for candidate in (tasks_dir / f"{task_id}.md", tasks_dir / "done" / f"{task_id}.md"):
        if candidate.is_file():
            try:
                task = parse_task_file(candidate)
                return task.status, ""
            except Exception:  # noqa: BLE001
                return "unknown", "任务文件解析失败"
    return "", "未找到任务文件"


def _run_acceptance(command: list[str], cwd: Path,
                    allowed_commands: list[str] | None = None) -> dict:
    started = time.monotonic()
    if allowed_commands is not None:
        from orcsy.tools.cmd import check_command_allowed
        ok, reason = check_command_allowed(command, allowed_commands)
        if not ok:
            return {"command": list(command), "exit_code": None, "passed": False,
                    "duration_seconds": 0.0,
                    "output": f"验收命令不在项目命令白名单内：{reason}"}
    from orcsy.runtime.runner import app_side_exec_allowed, get_runner
    if get_runner() is not None and not app_side_exec_allowed():
        return _run_acceptance_via_runner(command, cwd, allowed_commands, started)
    return _run_acceptance_local(command, cwd, started)


def _run_acceptance_local(command: list[str], cwd: Path,
                          started: float) -> dict:
    """未配置 Runner（或显式放行）时在 App 进程内执行验收命令。"""
    try:
        proc = subprocess.run(
            command, cwd=cwd, shell=False, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=ACCEPTANCE_TIMEOUT,
        )
        out = (proc.stdout or "") + (("\n[stderr]\n" + proc.stderr) if proc.stderr else "")
        return {"command": list(command), "exit_code": proc.returncode,
                "passed": proc.returncode == 0,
                "duration_seconds": round(time.monotonic() - started, 2),
                "output": redact_text(out[-MAX_ACCEPTANCE_OUTPUT:], MAX_ACCEPTANCE_OUTPUT)}
    except FileNotFoundError:
        return {"command": list(command), "exit_code": None, "passed": False,
                "duration_seconds": round(time.monotonic() - started, 2),
                "output": f"命令不存在：{command[0]}"}
    except subprocess.TimeoutExpired:
        return {"command": list(command), "exit_code": None, "passed": False,
                "duration_seconds": round(time.monotonic() - started, 2),
                "output": f"验收命令超时（>{ACCEPTANCE_TIMEOUT}s）"}


def _run_acceptance_via_runner(command: list[str], cwd: Path,
                               allowed_commands: list[str] | None,
                               started: float) -> dict:
    """Runner 执行分支：验收命令在 Runner 内运行，不可用时 fail closed。"""
    from orcsy.runtime.runner import RunnerError, RunnerUnavailable, run_via_runner

    def _failed(output: str) -> dict:
        return {"command": list(command), "exit_code": None, "passed": False,
                "duration_seconds": round(time.monotonic() - started, 2),
                "output": redact_text(output[-MAX_ACCEPTANCE_OUTPUT:],
                                      MAX_ACCEPTANCE_OUTPUT)}

    try:
        result = run_via_runner(
            command, cwd=cwd, timeout=ACCEPTANCE_TIMEOUT,
            allowed_commands=allowed_commands)
    except RunnerUnavailable as exc:
        return _failed(f"Runner 不可用：{exc}。已配置 Runner，验收命令不会退回 App 进程执行。")
    except RunnerError as exc:
        return _failed(f"Runner 执行失败：{exc}")
    out = result.stdout + (("\n[stderr]\n" + result.stderr) if result.stderr else "")
    if result.cancelled:
        return _failed("验收命令已取消")
    if result.error:
        return _failed(f"Runner 执行失败：{result.error}")
    if result.timed_out:
        return _failed(f"验收命令超时（>{ACCEPTANCE_TIMEOUT}s）")
    return {"command": list(command), "exit_code": result.code,
            "passed": result.code == 0,
            "duration_seconds": round(time.monotonic() - started, 2),
            "output": redact_text(out[-MAX_ACCEPTANCE_OUTPUT:], MAX_ACCEPTANCE_OUTPUT)}


def build_report(manifest: EvalManifest, *, project: Path | None = None,
                 manifest_path: Path | None = None,
                 allowed_commands: list[str] | None = None) -> dict:
    project_dir = Path(project or manifest.project or ".").expanduser().resolve()
    rows = []
    warnings: list[str] = []
    for task in manifest.tasks:
        outcome, why = _task_outcome(project_dir, task.task_id)
        if task.outcome:
            outcome = task.outcome
        elif outcome:
            pass
        else:
            outcome = "unknown"
        acceptance = [_run_acceptance(cmd, project_dir, allowed_commands)
                      for cmd in task.acceptance]
        acceptance_ok = all(item["passed"] for item in acceptance) if acceptance else True
        review_ok = task.review_verdict != "fail"
        success = outcome == "done" and acceptance_ok and review_ok
        reason = ""
        if not success:
            if outcome != "done":
                reason = f"任务结果 {outcome or 'unknown'}" + (f"（{why}）" if why else "")
            elif not acceptance_ok:
                reason = "验收命令未全部通过"
            elif not review_ok:
                reason = "审查结论为 fail"
        if task.split == "heldout" and task.tuning_used:
            warnings.append(f"留出任务 {task.id} 标注 tuning_used=true")
        rows.append({
            "id": task.id, "kind": task.kind, "split": task.split,
            "task_id": task.task_id, "baseline": task.baseline or manifest.baseline,
            "outcome": outcome, "review_verdict": task.review_verdict,
            "acceptance": acceptance, "success": success, "reason": reason,
            "manual_revision_minutes": task.manual_revision_minutes,
            "waiting_minutes": task.waiting_minutes,
        })

    def _split_stats(split: str) -> dict:
        subset = [r for r in rows if r["split"] == split]
        success = sum(1 for r in subset if r["success"])
        return {"tasks": len(subset), "success": success,
                "success_rate": round(success / len(subset), 3) if subset else 0.0}

    total = len(rows)
    success = sum(1 for r in rows if r["success"])
    manual_revision = sum(r["manual_revision_minutes"] for r in rows)
    waiting = sum(r["waiting_minutes"] for r in rows)
    digest = hashlib.sha256(
        json.dumps(manifest.to_dict(), ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return {
        "format": FORMAT_VERSION,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "eval": manifest.name,
        "version": manifest.version,
        "manifest_sha256": digest,
        "baseline": manifest.baseline,
        "project": str(project_dir),
        "definitions": {
            "success": "任务 outcome=done 且验收命令全部通过且审查结论非 fail；"
                       "无验收命令时只看任务结果与审查",
            "blind": "未参与调参的任务集",
            "heldout": "完全留出、未用于调参的任务集",
            "manual_revision_minutes": "人工修订耗时（清单填报）",
            "waiting_minutes": "人工等待耗时（清单填报）",
        },
        "summary": {
            "tasks": total, "success": success,
            "success_rate": round(success / total, 3) if total else 0.0,
            "blind": _split_stats("blind"), "heldout": _split_stats("heldout"),
            "manual_revision_minutes_total": round(manual_revision, 1),
            "manual_revision_minutes_avg": round(manual_revision / total, 1) if total else 0.0,
            "waiting_minutes_total": round(waiting, 1),
            "waiting_minutes_avg": round(waiting / total, 1) if total else 0.0,
            "manual_success_rate": manifest.manual_success_rate,
            "manual_revision_minutes": manifest.manual_revision_minutes,
        },
        "tasks": rows,
        "warnings": warnings,
    }


def _write_redacted(path: Path, text: str, limit: int = 2_000_000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(redact_text(text[:limit], limit), encoding="utf-8")


def _policy_snapshot(config: object) -> dict:
    if config is None:
        return {"available": False}
    try:
        return {
            "available": True,
            "permissions": {"mode": config.permissions.mode,
                            "timeout_minutes": config.permissions.timeout_minutes},
            "operation_policy": {
                "enabled": config.operation_policy.enabled,
                "rules": dict(config.operation_policy.rules),
                "deny_patterns": list(config.operation_policy.deny_patterns),
            },
            "exec_sandbox": {
                "enabled": config.exec_sandbox.enabled,
                "scrub_env": config.exec_sandbox.scrub_env,
                "env_deny_patterns": list(config.exec_sandbox.env_deny_patterns),
                "env_allow": list(config.exec_sandbox.env_allow),
                "command_prefix": list(config.exec_sandbox.command_prefix),
            },
            "replan": {"enabled": config.replan.enabled,
                       "max_replans": config.replan.max_replans,
                       "time_multiplier": config.replan.time_multiplier},
            "review": {"max_review_rounds": config.review.max_review_rounds,
                       "allow_test_commands": config.review.allow_test_commands},
        }
    except Exception:  # noqa: BLE001
        return {"available": False}


def export_bundle(report: dict, manifest: EvalManifest, out_dir: Path, *,
                  config: object | None = None,
                  project_name: str = "") -> Path:
    """导出可复现工件包；返回目录路径。"""
    out = Path(out_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    _write_redacted(out / "report.json",
                    json.dumps(report, ensure_ascii=False, indent=2))
    _write_redacted(out / "manifest.json",
                    json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2))
    try:
        from orcsy.tools import tool_definitions_openai
        schema = json.dumps(tool_definitions_openai(), ensure_ascii=False, indent=2)
    except Exception:  # noqa: BLE001
        schema = "[]"
    _write_redacted(out / "tool_schema.json", schema)
    _write_redacted(out / "policy.json",
                    json.dumps(_policy_snapshot(config), ensure_ascii=False, indent=2))

    templates = Path(__file__).resolve().parents[1] / "templates"
    if templates.is_dir():
        for rel in (Path("AGENT.md"),):
            src = templates / rel
            if src.is_file():
                _write_redacted(out / "prompts" / rel.name,
                                src.read_text(encoding="utf-8"))
        roles = templates / "roles"
        if roles.is_dir():
            for src in sorted(roles.glob("*.md")):
                _write_redacted(out / "prompts" / "roles" / src.name,
                                src.read_text(encoding="utf-8"))

    try:
        from orcsy.runlog import get_run_store
        store = get_run_store()
        for task in manifest.tasks:
            if not task.task_id or not project_name:
                continue
            runs = store.list_runs(project=project_name, task_id=task.task_id, limit=5)
            for run in runs:
                rid = run.get("run_id") or ""
                if not rid:
                    continue
                base = out / "traces" / task.id / rid
                for artifact in ("meta.json", "diff.patch"):
                    try:
                        data, _ = store.read_artifact(project_name, rid, artifact)
                    except Exception:  # noqa: BLE001
                        continue
                    _write_redacted(base / artifact,
                                    data.decode("utf-8", errors="replace"), limit=500_000)
    except Exception:  # noqa: BLE001 — 轨迹是旁路
        pass

    reproduce = [
        f"# {manifest.name} 复现说明",
        "",
        f"- 报告格式：{FORMAT_VERSION}",
        f"- 评测版本：{manifest.version}",
        f"- 冻结基线：{manifest.baseline}",
        f"- 清单摘要：{report.get('manifest_sha256', '')}",
        f"- 项目：{report.get('project', '')}",
        "",
        "## 复现命令",
        "",
        "```bash",
        "orcsy eval --manifest manifest.json --project <项目路径> --out report.json",
        "```",
        "",
        "## 工件",
        "",
        "- `manifest.json`：任务集、基线、验收命令与盲测划分",
        "- `report.json`：成功率、人工修订/等待耗时与逐任务结果",
        "- `tool_schema.json`：本轮工具 schema",
        "- `policy.json`：风险/沙箱/重规划/审查策略快照（不含密钥）",
        "- `prompts/`：角色模板与 AGENT 模板",
        "- `traces/`：按任务归档的运行摘要与补丁（脱敏）",
        "",
        "> 导出前已对自由文本脱敏；仍请人工复核后再对外分享。",
    ]
    _write_redacted(out / "REPRODUCE.md", "\n".join(reproduce) + "\n")

    checksums = {}
    for path in sorted(out.rglob("*")):
        if path.is_file() and path.name != "checksums.json":
            checksums[path.relative_to(out).as_posix()] = hashlib.sha256(
                path.read_bytes()).hexdigest()
    (out / "checksums.json").write_text(
        json.dumps(checksums, ensure_ascii=False, indent=2), encoding="utf-8")
    return out
