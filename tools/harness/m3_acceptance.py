#!/usr/bin/env python3
"""M3 真机验收：用真实 CLI（Claude Code / Codex）跑 Orcsy Harness 链路。

验收场景（每个 CLI 独立执行）：
  1. task      完整 TaskExecutor 任务：真实编码 + Orcsy 重算 diff + 合入工作区
  2. stop      长任务中途 stop_event → cancelled，且 CLI 进程被回收
  3. abnormal  异常退出：Claude 用不存在模型、Codex 用非法参数 → error
  4. no-cred   空配置目录（未登录）→ error
  5. no-net    配置指向不可达端点 → 不假完成；CLI 重试时间较长时由
               Harness `timeout_seconds` 终止（本脚本默认 150s 上限）

用法（在 Linux 真机或容器内，先确保 CLI 已安装并配置好凭据目录）：
    python tools/harness/m3_acceptance.py --cli claude \
        --exe /usr/lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe \
        --home /root/m3/claude-config --model deepseek-v4-1-flash-261017

    python tools/harness/m3_acceptance.py --cli codex \
        --exe /opt/codex/bin/codex --home /root/m3/codex-home

可用 `--only task,stop,abnormal,no-cred,no-net` 单场景复跑。

注意：本脚本会消耗真实模型额度；凭据只从 `--home` 读取，不打印、不写入 Orcsy 配置。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from orcsy.config import LLMConfig, ProjectConfig, ReviewConfig
from orcsy.executor import TaskExecutor
from orcsy.git.ops import Git
from orcsy.integrations.harness import HarnessSpec, run_harness
from orcsy.tasks.model import parse_task_file

PROJECT_FILES = {
    "calc.py": (
        "def divide(a, b):\n"
        "    return a / b\n"
    ),
    "test_calc.py": (
        "import unittest\n"
        "from calc import divide\n\n\n"
        "class TestDivide(unittest.TestCase):\n"
        "    def test_divide(self):\n"
        "        self.assertEqual(divide(6, 3), 2)\n\n"
        "    def test_zero_raises(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            divide(1, 0)\n"
    ),
}

TASK_BODY = """---
title: divide 除零抛 ValueError
priority: P1
status: open
---

## 需求
`calc.py` 的 `divide(a, b)` 在 `b == 0` 时应抛出 `ValueError`，而不是
`ZeroDivisionError`。同步补充/保持 `test_calc.py` 的用例，确保全部通过。
"""


def _adapter_module(cli: str) -> str:
    return {"claude": "orcsy.harness_adapters.claude_code",
            "codex": "orcsy.harness_adapters.codex"}[cli]


def build_spec(args, *, home: str, model: str = "",
               timeout: int | None = None,
               extra_adapter_args: list[str] | None = None) -> HarnessSpec:
    """按 CLI 生成 Harness spec；executable 是当前 Python，adapter 走 -m。"""
    adapter_args = ["-m", _adapter_module(args.cli)]
    if args.cli == "claude":
        adapter_args += ["--claude", args.exe, "--claude-home", home,
                         "--allowed-tools", "Bash(python:*)",
                         "--allowed-tools", "Bash(sleep:*)"]
    else:
        adapter_args += ["--codex", args.exe, "--codex-home", home,
                         "--codex-arg=--skip-git-repo-check"]
    if model:
        adapter_args += ["--model", model]
    adapter_args += extra_adapter_args or []
    return HarnessSpec(
        executable=sys.executable, args=adapter_args, input="stdin",
        output="jsonl", timeout_seconds=timeout or args.timeout,
        model_identity=model or "real-cli", reports_usage=True)


def _clone_home(src: str, dst: Path, *, cli: str, base_url: str) -> Path:
    """复制凭据目录并把模型端点改成不可达地址（模拟断网）。"""
    shutil.copytree(src, dst)
    if cli == "claude":
        path = dst / "settings.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data.setdefault("env", {})["ANTHROPIC_BASE_URL"] = base_url
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    else:
        path = dst / "config.toml"
        lines = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("base_url"):
                line = f'base_url = "{base_url.rstrip("/")}/v1"'
            lines.append(line)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return dst


def _make_project(tmp: Path) -> ProjectConfig:
    root = tmp / "app"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        '[project]\nname="app"\ndependencies=[]\n', encoding="utf-8")
    for name, body in PROJECT_FILES.items():
        (root / name).write_text(body, encoding="utf-8")
    (root / "tasks").mkdir()
    (root / "AGENT.md").write_text("## 项目指引\n\n小项目，直接改代码并跑测试。\n",
                                   encoding="utf-8")
    git = Git(root)
    git.init()
    git.run("add", ".")
    git.run("commit", "-m", "init")
    return ProjectConfig(name="app", path=root, tasks_dir="tasks",
                         guide_file="AGENT.md", runner="external",
                         harness="real")


def scenario_task(args, spec: HarnessSpec) -> dict:
    with tempfile.TemporaryDirectory(prefix="orcsy-m3-task-") as td:
        tmp = Path(td)
        proj = _make_project(tmp)
        task_path = proj.path / "tasks" / "P1-divide.md"
        task_path.write_text(TASK_BODY, encoding="utf-8")
        task = parse_task_file(task_path)
        ex = TaskExecutor(
            proj, LLMConfig(api_key="unused", base_url="http://127.0.0.1:9",
                            model="unused"),
            review_cfg=ReviewConfig(enabled=False), review_llm=None,
            worktree_isolation=True, per_task_worktree=True,
            runner="external", harness_spec=spec, harness_id="real")
        started = time.monotonic()
        result = ex.run_task(task, guide_content="## 项目指引\n")
        elapsed = round(time.monotonic() - started, 1)
        test = subprocess.run(
            [sys.executable, "-m", "unittest", "-q", "test_calc"],
            cwd=str(proj.path), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120, check=False)
        body = (proj.path / "calc.py").read_text(encoding="utf-8")
        ok = (result.outcome == "done"
              and (result.evidence or {}).get("harness", {}).get("status") == "completed"
              and test.returncode == 0 and "ValueError" in body)
        return {"scenario": "task", "ok": ok, "elapsed_s": elapsed,
                "outcome": result.outcome,
                "harness": (result.evidence or {}).get("harness"),
                "test_exit": test.returncode,
                "summary": (result.notes or "")[-500:]}


def scenario_stop(args, spec: HarnessSpec) -> dict:
    work = Path(tempfile.mkdtemp(prefix="orcsy-m3-stop-"))
    prompt = ("只执行一条命令：sleep 120。不要读取或修改任何文件，命令结束后再回复。")
    stop = threading.Event()
    box: dict = {}

    def _run() -> None:
        box["result"] = run_harness(spec, work_root=work, prompt=prompt,
                                    stop_event=stop)

    thread = threading.Thread(target=_run, daemon=True)
    started = time.monotonic()
    thread.start()
    time.sleep(args.stop_after)
    stop.set()
    thread.join(timeout=args.timeout + 30)
    result = box.get("result")
    elapsed = round(time.monotonic() - started, 1)
    leftover = _pids_matching(args.exe)
    shutil.rmtree(work, ignore_errors=True)
    ok = bool(result and result.status == "cancelled" and not leftover)
    return {"scenario": "stop", "ok": ok, "elapsed_s": elapsed,
            "status": result.status if result else "no-result",
            "leftover_pids": leftover,
            "summary": result.summary if result else ""}


def _pids_matching(exe: str) -> list[int]:
    """扫描 /proc，找出 argv[0] 就是该 CLI 的残留进程（Linux）。"""
    if not Path("/proc").is_dir():
        return []
    out = []
    needle = os.path.basename(exe)
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or entry.name == str(os.getpid()):
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        argv0 = raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        if needle and os.path.basename(argv0) == needle:
            out.append(int(entry.name))
    return out


def scenario_failure(name: str, args, spec: HarnessSpec,
                     expect_fast: bool = True) -> dict:
    work = Path(tempfile.mkdtemp(prefix=f"orcsy-m3-{name}-"))
    started = time.monotonic()
    result = run_harness(spec, work_root=work, prompt="修复一个不存在的文件并跑测试。")
    elapsed = round(time.monotonic() - started, 1)
    shutil.rmtree(work, ignore_errors=True)
    ok = result.status in ("error", "blocked", "timeout")
    if expect_fast:
        ok = ok and elapsed < 180
    return {"scenario": name, "ok": ok, "elapsed_s": elapsed,
            "status": result.status, "protocol_error": result.protocol_error,
            "summary": (result.summary or "")[:400],
            "diagnostics": (result.diagnostics or "")[-300:]}


def run_cli(args) -> int:
    if not Path(args.exe).is_file():
        print(f"✗ CLI 不存在：{args.exe}")
        return 2
    if not Path(args.home).is_dir():
        print(f"✗ 凭据目录不存在：{args.home}")
        return 2

    good = build_spec(args, home=args.home, model=args.model)
    selected = {s.strip() for s in args.only.split(",") if s.strip()} if args.only else {
        "task", "stop", "abnormal", "no-cred", "no-net"}
    reports: list[dict] = []
    if "task" in selected:
        reports.append(scenario_task(args, good))
    if "stop" in selected:
        reports.append(scenario_stop(args, good))

    fast_timeout = min(args.timeout, 150)
    if "abnormal" in selected:
        if args.cli == "claude":
            # 不存在的模型：CLI 立即返回 is_error，验证不会误判为 completed
            abnormal = build_spec(args, home=args.home,
                                  model="definitely-not-a-model-xyz",
                                  timeout=fast_timeout)
        else:
            # Codex 对未知模型会回退到配置模型，改用非法参数制造确定性退出码
            abnormal = build_spec(
                args, home=args.home, model=args.model, timeout=fast_timeout,
                extra_adapter_args=["--codex-arg=--definitely-not-a-flag"])
        reports.append(scenario_failure("abnormal", args, abnormal))

    if "no-cred" in selected:
        with tempfile.TemporaryDirectory(prefix="orcsy-m3-nocred-") as td:
            no_cred = build_spec(args, home=td, model=args.model,
                                 timeout=fast_timeout)
            reports.append(scenario_failure("no-cred", args, no_cred))

    if "no-net" in selected:
        with tempfile.TemporaryDirectory(prefix="orcsy-m3-nonet-") as td:
            home = _clone_home(args.home, Path(td) / "home", cli=args.cli,
                               base_url="http://127.0.0.1:1")
            no_net = build_spec(args, home=str(home), model=args.model,
                                timeout=fast_timeout)
            reports.append(scenario_failure("no-net", args, no_net))

    print(json.dumps({"cli": args.cli, "exe": args.exe, "version": _version(args.exe),
                      "reports": reports}, ensure_ascii=False, indent=2))
    return 0 if all(r["ok"] for r in reports) else 1


def _version(exe: str) -> str:
    try:
        proc = subprocess.run([exe, "--version"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=10,
                              check=False)
        text = (proc.stdout or "").strip() or (proc.stderr or "").strip()
        return (text.splitlines() or [""])[0][:80]
    except (OSError, subprocess.SubprocessError):
        return ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M3 真机验收")
    parser.add_argument("--cli", required=True, choices=["claude", "codex"])
    parser.add_argument("--exe", required=True, help="CLI 可执行文件绝对路径")
    parser.add_argument("--home", required=True,
                        help="已登录的配置目录（Claude: CLAUDE_CONFIG_DIR；Codex: CODEX_HOME）")
    parser.add_argument("--model", default="", help="可选：显式模型 id")
    parser.add_argument("--timeout", type=int, default=900, help="单场景超时秒数")
    parser.add_argument("--stop-after", type=float, default=8.0,
                        help="stop 场景等待多少秒后触发停止")
    parser.add_argument("--only", default="",
                        help="可选：只跑指定场景（逗号分隔：task,stop,abnormal,no-cred,no-net）")
    args = parser.parse_args(argv)
    return run_cli(args)


if __name__ == "__main__":
    sys.exit(main())
