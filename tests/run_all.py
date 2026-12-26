"""批量测试回归运行器。

工程化执行 `tests/` 目录下所有的直跑式测试文件（test_*.py 和 e2e_*.py）：
每个文件在独立子进程中运行以隔离模块级单例状态，支持并行调度（自动避开
固定端口冲突）、分片、失败即停以及 JUnit XML / JSON 报告。

用法：
    uv run python tests/run_all.py                        # 运行全部测试
    uv run python tests/run_all.py --unit-only --jobs 4   # 仅单元/子系统测试，并行 4 路
    uv run python tests/run_all.py --e2e-only             # 仅端到端测试
    uv run python tests/run_all.py masking                # 按名称过滤运行匹配的测试
    uv run python tests/run_all.py --list                 # 只列出将执行的测试
    uv run python tests/run_all.py --shard 1/2 --junit-xml reports/unit.xml
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree as ET

# 测试文件里显式绑定的本机端口：同一时刻不让两个使用相同端口的测试并行，
# 避免固定端口（如 5218）的用例在并行时互相抢占。
_PORT_RE = re.compile(
    r"(?:port\s*=\s*|PORT\s*=\s*|127\.0\.0\.1:|localhost:)(\d{4,5})\b")
# 会操作系统级防火墙/会话的用例必须独占运行。
_SERIAL_TESTS = frozenset({"test_windows_sandbox.py"})
_SERIAL_MARKER = "# orcsy-test: serial"


@dataclass(frozen=True)
class TestItem:
    name: str
    path: Path
    tier: str
    ports: frozenset[int] = field(default_factory=frozenset)
    serial: bool = False


@dataclass
class TestResult:
    name: str
    status: str
    duration: float
    returncode: int | None
    stdout: str = ""
    stderr: str = ""

    @property
    def passed(self) -> bool:
        return self.status == "passed"

    def output(self) -> str:
        parts = []
        if self.stdout:
            parts.append(self.stdout.rstrip())
        if self.stderr:
            parts.append(self.stderr.rstrip())
        return "\n".join(parts)


def parse_shard(value: str) -> tuple[int, int]:
    """解析 `INDEX/COUNT`（INDEX 从 1 开始）分片参数。"""
    try:
        index_s, count_s = value.split("/", 1)
        index, count = int(index_s), int(count_s)
    except (ValueError, AttributeError) as exc:
        raise ValueError(f"分片格式应为 INDEX/COUNT（如 1/2）：{value!r}") from exc
    if count < 1 or index < 1 or index > count:
        raise ValueError(f"分片越界：{value!r}（要求 1 <= INDEX <= COUNT）")
    return index, count


def test_tier(path: Path) -> str:
    return "e2e" if path.name.startswith("e2e_") else "unit"


def discover_tests(
    tests_dir: Path,
    *,
    tier: str = "all",
    name_filter: str = "",
    shard_index: int = 1,
    shard_count: int = 1,
) -> list[TestItem]:
    """按文件名约定发现测试并应用 tier / 过滤 / 分片。"""
    items: list[TestItem] = []
    for p in sorted(tests_dir.glob("*.py")):
        if p.name == "run_all.py":
            continue
        if not (p.name.startswith("test_") or p.name.startswith("e2e_")):
            continue
        item_tier = test_tier(p)
        if tier != "all" and item_tier != tier:
            continue
        if name_filter and name_filter.lower() not in p.name.lower():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            text = ""
        ports = frozenset(
            int(m) for m in _PORT_RE.findall(text) if 1024 <= int(m) <= 65535)
        serial = p.name in _SERIAL_TESTS or _SERIAL_MARKER in text
        items.append(TestItem(p.name, p, item_tier, ports, serial))
    if shard_count > 1:
        items = [it for i, it in enumerate(items) if i % shard_count == shard_index - 1]
    return items


def _base_env() -> dict[str, str]:
    env = os.environ.copy()
    # 测试进程不启动自动更新网络线程：AppState 的 daemon 线程会在退出时与
    # OpenSSL finalize 竞争，导致断言通过后偶发 SIGSEGV（-11）。
    env.setdefault("ORCSY_SKIP_UPDATE_CHECK", "1")
    # 凭据固定 0600 文件后端：避免测试把假 Key 写进真实 OS 凭据库。
    env.setdefault("ORCSY_SECRET_BACKEND", "file")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    return env


def _as_text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def run_one(item: TestItem, *, timeout: int, cwd: Path,
            env: dict[str, str]) -> TestResult:
    t0 = time.monotonic()
    try:
        res = subprocess.run(
            [sys.executable, str(item.path)],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            env=env,
        )
        elapsed = time.monotonic() - t0
        status = "passed" if res.returncode == 0 else "failed"
        return TestResult(item.name, status, elapsed, res.returncode,
                          res.stdout or "", res.stderr or "")
    except subprocess.TimeoutExpired as exc:
        elapsed = time.monotonic() - t0
        return TestResult(
            item.name, "timeout", elapsed, None,
            _as_text(exc.stdout), _as_text(exc.stderr))
    except Exception as exc:  # noqa: BLE001
        elapsed = time.monotonic() - t0
        return TestResult(item.name, "error", elapsed, None, "", f"运行时异常：{exc}")


def _status_label(result: TestResult, timeout: int) -> str:
    if result.status == "passed":
        return f"✓ PASS ({result.duration:.2f}s)"
    if result.status == "failed":
        suffix = f", exit code {result.returncode}" if result.returncode is not None else ""
        return f"✗ FAIL ({result.duration:.2f}s{suffix})"
    if result.status == "timeout":
        return f"✗ TIMEOUT (>{timeout}s)"
    return f"✗ ERROR ({result.duration:.2f}s)"


def write_junit(results: list[TestResult], path: Path, *, elapsed: float,
                meta: dict) -> None:
    """写出兼容 CI 测试报告面板的 JUnit XML。"""
    failures = sum(1 for r in results if r.status == "failed")
    errors = sum(1 for r in results if r.status in ("timeout", "error"))
    suite = ET.Element("testsuite", {
        "name": "orcsy-tests",
        "tests": str(len(results)),
        "failures": str(failures),
        "errors": str(errors),
        "skipped": "0",
        "time": f"{elapsed:.3f}",
    })
    props = ET.SubElement(suite, "properties")
    for key, value in meta.items():
        ET.SubElement(props, "property", {"name": str(key), "value": str(value)})
    for r in results:
        tc = ET.SubElement(suite, "testcase", {
            "classname": f"tests.{Path(r.name).stem}",
            "name": r.name,
            "time": f"{r.duration:.3f}",
        })
        if r.status in ("failed", "timeout", "error"):
            tag = "failure" if r.status == "failed" else "error"
            node = ET.SubElement(tc, tag, {"message": r.status, "type": r.status})
            node.text = r.output()[-20000:]
        if r.stdout:
            ET.SubElement(tc, "system-out").text = r.stdout
        if r.stderr:
            ET.SubElement(tc, "system-err").text = r.stderr
    ET.indent(suite, space="  ")
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)


def write_json_report(results: list[TestResult], path: Path, *, elapsed: float,
                      meta: dict) -> None:
    totals = {
        "total": len(results),
        "passed": sum(1 for r in results if r.status == "passed"),
        "failed": sum(1 for r in results if r.status == "failed"),
        "timeout": sum(1 for r in results if r.status == "timeout"),
        "error": sum(1 for r in results if r.status == "error"),
    }
    tests = []
    for r in results:
        entry = asdict(r)
        if r.status == "passed":
            entry.pop("stdout", None)
            entry.pop("stderr", None)
        else:
            entry["output_tail"] = r.output()[-4000:]
        tests.append(entry)
    payload = {
        "schema": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "duration_seconds": round(elapsed, 3),
        **meta,
        "totals": totals,
        "tests": tests,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def write_test_log(result: TestResult, log_dir: Path, *, timeout: int) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    parts = [
        f"=== {result.name} ===",
        f"status: {result.status}",
        f"duration: {result.duration:.3f}s",
        f"returncode: {result.returncode}",
        "",
        f"--- stdout ---\n{result.stdout}",
        f"--- stderr ---\n{result.stderr}",
    ]
    if result.status == "timeout":
        parts.insert(4, f"timeout: >{timeout}s")
    (log_dir / f"{Path(result.name).stem}.log").write_text(
        "\n".join(parts) + "\n", encoding="utf-8")


def run_tests(
    items: list[TestItem],
    *,
    timeout: int,
    jobs: int,
    fail_fast: bool,
    cwd: Path,
    env: dict[str, str],
    log_dir: Path | None = None,
) -> dict[str, TestResult]:
    """带端口/独占资源冲突检测的并行调度。"""
    pending = list(items)
    order = {it.name: idx for idx, it in enumerate(items, start=1)}
    total = len(items)
    active: dict[concurrent.futures.Future, TestItem] = {}
    active_ports: Counter[int] = Counter()
    serial_active = False
    stop_launching = False
    results: dict[str, TestResult] = {}

    def can_start(item: TestItem) -> bool:
        if serial_active:
            return False
        if item.serial:
            return not active
        return all(active_ports[p] == 0 for p in item.ports)

    def launch(pool: concurrent.futures.ThreadPoolExecutor, item: TestItem) -> None:
        nonlocal serial_active
        fut = pool.submit(run_one, item, timeout=timeout, cwd=cwd, env=env)
        active[fut] = item
        for port in item.ports:
            active_ports[port] += 1
        if item.serial:
            serial_active = True

    def finish(result: TestResult, item: TestItem) -> None:
        nonlocal serial_active
        for port in item.ports:
            active_ports[port] -= 1
        if item.serial:
            serial_active = False
        results[result.name] = result
        idx = order.get(item.name, 0)
        print(f"[{idx:02d}/{total:02d}] 正在执行 {result.name:<35} ... "
              f"{_status_label(result, timeout)}", flush=True)
        if log_dir is not None:
            write_test_log(result, log_dir, timeout=timeout)

    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        while pending or active:
            if not stop_launching:
                launched = True
                while pending and len(active) < jobs and launched:
                    launched = False
                    for i, item in enumerate(pending):
                        if not can_start(item):
                            continue
                        pending.pop(i)
                        launch(pool, item)
                        launched = True
                        break
                if not active and not launched and pending:
                    # 兜底防死锁：空队列时任何用例都可启动。
                    launch(pool, pending.pop(0))
            if not active:
                continue
            done, _ = concurrent.futures.wait(
                active, return_when=concurrent.futures.FIRST_COMPLETED)
            for fut in done:
                item = active.pop(fut)
                try:
                    result = fut.result()
                except Exception as exc:  # noqa: BLE001
                    result = TestResult(
                        item.name, "error", 0.0, None, "", f"运行时异常：{exc}")
                finish(result, item)
                if fail_fast and not result.passed:
                    stop_launching = True
                    pending.clear()
    return results


def print_summary(results: list[TestResult], *, elapsed: float,
                  jobs: int, timeout: int) -> int:
    ordered = list(results)
    failed = [r for r in ordered if not r.passed]
    passed = len(ordered) - len(failed)
    print("=" * 70)
    print(f"测试完成：{passed} 通过, {len(failed)} 失败，总耗时 {elapsed:.2f}s"
          f"（并行 {jobs} 路）")
    if ordered:
        slowest = sorted(ordered, key=lambda r: r.duration, reverse=True)[:5]
        print("最慢用例：" + "，".join(
            f"{r.name} {r.duration:.2f}s" for r in slowest))
    if failed:
        print("\n失败用例明细：")
        for r in failed:
            print("-" * 50)
            print(f"【{r.name}】")
            print(r.output()[-4000:])
        return 1
    print("全部测试通过！✓")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Orcsy 批量回归测试套件")
    parser.add_argument("filter", nargs="?", default="", help="可选：过滤测试文件名子串")
    tier_group = parser.add_mutually_exclusive_group()
    tier_group.add_argument("--unit-only", action="store_true",
                            help="仅运行 test_*.py（单元/子系统测试）")
    tier_group.add_argument("--e2e-only", action="store_true",
                            help="仅运行 e2e_*.py（端到端测试）")
    parser.add_argument("--timeout", type=int, default=120,
                        help="单个测试最大超时时间（秒，默认 120）")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1),
                        help="并行执行的测试文件数（默认 min(4, CPU 核数)）")
    parser.add_argument("--fail-fast", action="store_true",
                        help="首个失败后不再启动新测试")
    parser.add_argument("--retries", type=int, default=0,
                        help="对失败用例整轮重跑的次数（默认 0）")
    parser.add_argument("--shard", metavar="INDEX/COUNT",
                        help="分片运行，如 1/3（INDEX 从 1 开始）")
    parser.add_argument("--junit-xml", type=Path, help="写出 JUnit XML 测试报告")
    parser.add_argument("--json-report", type=Path, help="写出 JSON 测试报告")
    parser.add_argument("--log-dir", type=Path, help="保存每个测试的完整 stdout/stderr 日志")
    parser.add_argument("--list", action="store_true", help="只列出将执行的测试并退出")
    args = parser.parse_args(argv)

    if args.jobs < 1:
        parser.error("--jobs 必须 >= 1")
    if args.timeout < 1:
        parser.error("--timeout 必须 >= 1")
    if args.retries < 0:
        parser.error("--retries 必须 >= 0")
    try:
        shard_index, shard_count = parse_shard(args.shard) if args.shard else (1, 1)
    except ValueError as exc:
        parser.error(str(exc))

    tier = "unit" if args.unit_only else "e2e" if args.e2e_only else "all"
    tests_dir = Path(__file__).resolve().parent
    items = discover_tests(
        tests_dir, tier=tier, name_filter=args.filter,
        shard_index=shard_index, shard_count=shard_count)
    if not items:
        print(f"未找到匹配的测试文件（过滤器：{args.filter!r}）")
        return 0
    if args.list:
        for item in items:
            flags = []
            if item.ports:
                flags.append("ports=" + ",".join(str(p) for p in sorted(item.ports)))
            if item.serial:
                flags.append("serial")
            suffix = f"\t{' '.join(flags)}" if flags else ""
            print(f"{item.name}\t{item.tier}{suffix}")
        return 0

    print("=" * 70)
    print(f"Orcsy 自动化回归测试：共 {len(items)} 个测试文件")
    print(f"解释器：{sys.executable}")
    print(f"层级：{tier}　并行：{args.jobs}　超时：{args.timeout}s"
          + (f"　分片：{shard_index}/{shard_count}" if shard_count > 1 else ""))
    print("=" * 70)

    env = _base_env()
    t0 = time.monotonic()
    results = run_tests(
        items, timeout=args.timeout, jobs=args.jobs, fail_fast=args.fail_fast,
        cwd=tests_dir.parent, env=env, log_dir=args.log_dir)
    failed_names = [r.name for r in results.values() if not r.passed]
    for attempt in range(1, max(1, args.retries + 1)):
        if not failed_names or attempt > args.retries:
            break
        failed_items = [it for it in items if it.name in failed_names]
        print(f"\n重跑失败用例（第 {attempt}/{args.retries} 轮，共 {len(failed_items)} 个）")
        retry_results = run_tests(
            failed_items, timeout=args.timeout, jobs=args.jobs, fail_fast=False,
            cwd=tests_dir.parent, env=env, log_dir=args.log_dir)
        for result in retry_results.values():
            results[result.name] = result
        failed_names = [r.name for r in retry_results.values() if not r.passed]
    elapsed = time.monotonic() - t0
    ordered = [results[it.name] for it in items if it.name in results]
    meta = {
        "tier": tier,
        "jobs": args.jobs,
        "timeout_seconds": args.timeout,
        "shard": f"{shard_index}/{shard_count}",
    }
    if args.junit_xml is not None:
        write_junit(ordered, args.junit_xml, elapsed=elapsed, meta=meta)
        print(f"JUnit 报告：{args.junit_xml}")
    if args.json_report is not None:
        write_json_report(ordered, args.json_report, elapsed=elapsed, meta=meta)
        print(f"JSON 报告：{args.json_report}")
    return print_summary(ordered, elapsed=elapsed, jobs=args.jobs, timeout=args.timeout)


if __name__ == "__main__":
    sys.exit(main())
