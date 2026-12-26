"""盲测评测资产与工件导出（ECO-01/02）自检。

运行：uv run python tests/test_evaluation.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.runtime.evaluation import build_report, export_bundle, load_manifest


def _task(project: Path, task_id: str, *, status: str, done: bool = False) -> None:
    base = project / "tasks" / ("done" if done else "")
    base.mkdir(parents=True, exist_ok=True)
    (base / f"{task_id}.md").write_text(
        f"---\ntitle: {task_id}\npriority: P2\nstatus: {status}\n---\n\n正文\n",
        encoding="utf-8")


def _manifest(project: Path, root: Path, *,
              heldout_tuning: bool = False,
              acceptance_cmd: str = "") -> Path:
    if not acceptance_cmd:
        acceptance_cmd = json.dumps([sys.executable, "-c", "print('ok')"])
    path = root / "eval.yaml"
    path.write_text(
        "name: demo-eval\nversion: 1\n"
        f"baseline: {'a' * 40}\n"
        f"project: {str(project).replace(chr(92), '/')}\n"
        "manual_success_rate: 0.5\nmanual_revision_minutes: 20\n"
        "tasks:\n"
        "  - id: fix-null\n    kind: bugfix\n    split: blind\n"
        "    task_id: P2-fix\n    acceptance:\n"
        f"      - {acceptance_cmd}\n"
        "    manual_revision_minutes: 10\n    waiting_minutes: 5\n"
        "  - id: add-tests\n    kind: tests\n    split: heldout\n"
        f"    tuning_used: {'true' if heldout_tuning else 'false'}\n"
        "    task_id: P2-blocked\n    outcome: blocked\n"
        "    manual_revision_minutes: 20\n",
        encoding="utf-8")
    return path


def check_report() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        project = root / "proj"
        _task(project, "P2-fix", status="done", done=True)
        _task(project, "P2-blocked", status="blocked")
        manifest = load_manifest(_manifest(project, root))
        report = build_report(manifest, project=project)
        summary = report["summary"]
        assert summary["tasks"] == 2 and summary["success"] == 1
        assert summary["success_rate"] == 0.5
        assert summary["blind"]["success_rate"] == 1.0
        assert summary["heldout"]["success_rate"] == 0.0
        assert summary["waiting_minutes_total"] == 5
        assert summary["manual_revision_minutes_total"] == 30
        rows = {r["id"]: r for r in report["tasks"]}
        assert rows["fix-null"]["success"] and rows["fix-null"]["acceptance"][0]["passed"]
        assert not rows["add-tests"]["success"] and "blocked" in rows["add-tests"]["reason"]
        assert report["format"] == "orcsy-eval-report-1" and report["manifest_sha256"]
    print("① 评测报告：成功率 / 盲测与留出 / 人工耗时 / 验收命令 ✅")


def check_failed_acceptance_and_guard() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        project = root / "proj"
        _task(project, "P2-fix", status="done", done=True)
        _task(project, "P2-blocked", status="blocked")
        manifest_path = _manifest(
            project, root,
            acceptance_cmd=json.dumps([sys.executable, "-c",
                                       "import sys; sys.exit(3)"]))
        manifest = load_manifest(manifest_path)
        report = build_report(manifest, project=project)
        row = next(r for r in report["tasks"] if r["id"] == "fix-null")
        assert not row["success"] and "验收命令" in row["reason"], row
        assert row["acceptance"][0]["exit_code"] == 3

        # 看板入口传项目命令白名单：不在白名单的验收命令必须拒绝执行
        rejected = build_report(manifest, project=project, allowed_commands=[])
        rejected_row = next(r for r in rejected["tasks"] if r["id"] == "fix-null")
        assert not rejected_row["success"]
        assert "白名单" in rejected_row["acceptance"][0]["output"]

        try:
            load_manifest(_manifest(project, root, heldout_tuning=True))
        except ValueError as e:
            assert "tuning_used" in str(e)
        else:
            raise AssertionError("留出任务参与调参应被拒绝")
    print("② 验收失败 / 留出集调参守卫 ✅")


def check_export() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        project = root / "proj"
        _task(project, "P2-fix", status="done", done=True)
        _task(project, "P2-blocked", status="blocked")
        manifest = load_manifest(_manifest(project, root))
        report = build_report(manifest, project=project)
        out = export_bundle(report, manifest, root / "bundle")
        for name in ("report.json", "manifest.json", "tool_schema.json",
                     "policy.json", "REPRODUCE.md", "checksums.json"):
            assert (out / name).is_file(), name
        assert (out / "prompts" / "AGENT.md").is_file()
        assert (out / "prompts" / "roles" / "backend.md").is_file()
        checksums = json.loads((out / "checksums.json").read_text(encoding="utf-8"))
        assert "report.json" in checksums and len(checksums["report.json"]) == 64
        manifest_out = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        assert manifest_out["name"] == "demo-eval"
        policy = json.loads((out / "policy.json").read_text(encoding="utf-8"))
        assert "api_key" not in json.dumps(policy)
    print("③ 工件导出：报告/清单/schema/策略/提示词/校验和 ✅")


def check_starter_template() -> None:
    # ECO-03：随附起步清单必须能直接通过 load_manifest 校验（防格式漂移）。
    from orcsy.runtime.templates import TEMPLATES_DIR
    text = (TEMPLATES_DIR / "eval.yaml").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "eval.yaml"
        path.write_text(text, encoding="utf-8")
        manifest = load_manifest(path)
    assert manifest.name == "demo-eval" and manifest.version == 1
    assert manifest.baseline, "起步样例必须自带占位基线"
    assert len(manifest.tasks) == 2, "起步样例应恰有 2 个填好的示例任务"
    for task in manifest.tasks:
        assert task.kind in ("bugfix", "tests", "review", "feature")
        assert task.split in ("blind", "heldout")
        assert task.acceptance and all(
            all(isinstance(x, str) and x.strip() for x in cmd)
            for cmd in task.acceptance)
    print("④ 起步清单模板：随附样例直接通过清单校验（ECO-03） ✅")


def main() -> int:
    check_report()
    check_failed_acceptance_and_guard()
    check_export()
    check_starter_template()
    print("\n盲测评测资产与工件导出（ECO-01/02）与起步清单模板（ECO-03）全部自检通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
