#!/usr/bin/env python3
"""Create a disposable demo project and config for trying Orcsy end to end.

Usage:
    uv run python tools/seed_demo.py
    uv run python tools/seed_demo.py --dir /tmp/orcsy-demo --force

The script copies tools/demo_project into <run-dir>/project, initializes a git
repository, and writes <run-dir>/config.yaml with the project already registered.
It never writes an API key: edit the generated config before starting Orcsy.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIR = ROOT / "demo-run"
TEMPLATE_DIR = ROOT / "tools" / "demo_project"


def _run(argv: list[str], cwd: Path) -> None:
    proc = subprocess.run(argv, cwd=cwd, text=True, capture_output=True)
    if proc.returncode != 0:
        raise SystemExit(
            f"command failed: {' '.join(argv)}\n{proc.stdout}\n{proc.stderr}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create a demo project + config for Orcsy (source checkout)."
    )
    parser.add_argument(
        "--dir",
        default=str(DEFAULT_DIR),
        help=f"run directory (default: {DEFAULT_DIR})",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite the run directory if it already exists",
    )
    args = parser.parse_args(argv)

    run_dir = Path(args.dir).expanduser().resolve()
    if run_dir.exists() and any(run_dir.iterdir()):
        if not args.force:
            raise SystemExit(f"{run_dir} already exists and is not empty; pass --force to overwrite")
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)

    project = run_dir / "project"
    shutil.copytree(TEMPLATE_DIR, project)

    _run(["git", "init", "-b", "main"], cwd=project)
    _run(["git", "config", "user.name", "Orcsy Demo"], cwd=project)
    _run(["git", "config", "user.email", "demo@localhost"], cwd=project)
    _run(["git", "add", "."], cwd=project)
    _run(["git", "commit", "-m", "initial demo project"], cwd=project)

    example = (ROOT / "config.example.yaml").read_text(encoding="utf-8")
    if "projects: []" not in example:
        raise SystemExit("config.example.yaml no longer contains 'projects: []'; update this script")
    project_entry = (
        "projects:\n"
        "  - name: demo-calc\n"
        f"    path: {json.dumps(project.as_posix())}\n"
        "    enabled: true\n"
        "    max_tasks_per_cycle: 1\n"
    )
    config_path = run_dir / "config.yaml"
    config_path.write_text(example.replace("projects: []", project_entry, 1), encoding="utf-8")

    print(f"Demo project: {project}")
    print(f"Demo config:  {config_path}")
    print()
    print("Next:")
    print(f"  1. Edit {config_path} and set llm.api_key / base_url / model")
    print(f'  2. uv run orcsy validate --config "{config_path}"')
    print(f'  3. uv run orcsy web --config "{config_path}"')
    print()
    print('Open http://127.0.0.1:5116, click "Scan now", then approve the commit when the tasks finish.')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
