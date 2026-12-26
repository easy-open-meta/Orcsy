"""并行测试运行器自身自检：发现/分片/端口识别/报告/CLI。"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))

import run_all  # noqa: E402


def check_discovery_and_sharding() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="runner-discover-"))
    try:
        (tmp / "test_a.py").write_text("port=5218\n", encoding="utf-8")
        (tmp / "test_b.py").write_text(
            "url = 'http://127.0.0.1:5218/api'\n", encoding="utf-8")
        (tmp / "test_c.py").write_text("# orcsy-test: serial\n", encoding="utf-8")
        (tmp / "e2e_one.py").write_text("", encoding="utf-8")
        (tmp / "helper.py").write_text("x = 1\n", encoding="utf-8")
        (tmp / "run_all.py").write_text("", encoding="utf-8")

        unit = run_all.discover_tests(tmp, tier="unit")
        assert [i.name for i in unit] == ["test_a.py", "test_b.py", "test_c.py"]
        assert unit[0].ports == frozenset({5218})
        assert unit[1].ports == frozenset({5218})
        assert unit[2].serial is True
        assert run_all.discover_tests(tmp, tier="e2e")[0].name == "e2e_one.py"
        shard = run_all.discover_tests(tmp, tier="unit", shard_index=1, shard_count=2)
        assert [i.name for i in shard] == ["test_a.py", "test_c.py"], shard
        assert run_all.discover_tests(tmp, tier="unit", name_filter="b")[0].name == "test_b.py"
        print("ok: 发现/层级过滤/端口识别/分片 ✅")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_shard_parser() -> None:
    assert run_all.parse_shard("2/3") == (2, 3)
    for bad in ("0/2", "3/2", "1/0", "x", "1/2/3"):
        try:
            run_all.parse_shard(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"非法分片应报错：{bad}")
    print("ok: 分片参数校验 ✅")


def check_reports() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="runner-report-"))
    try:
        results = [
            run_all.TestResult("test_ok.py", "passed", 0.2, 0, "ok", ""),
            run_all.TestResult("test_bad.py", "failed", 1.5, 1, "boom", "trace"),
            run_all.TestResult("test_slow.py", "timeout", 120.0, None, "", ""),
        ]
        run_all.write_json_report(results, tmp / "report.json", elapsed=3.0,
                                  meta={"jobs": 2, "tier": "unit"})
        data = json.loads((tmp / "report.json").read_text(encoding="utf-8"))
        assert data["totals"] == {
            "total": 3, "passed": 1, "failed": 1, "timeout": 1, "error": 0}
        assert data["jobs"] == 2 and len(data["tests"]) == 3
        assert "output_tail" in data["tests"][1]
        run_all.write_junit(results, tmp / "junit.xml", elapsed=3.0,
                            meta={"jobs": 2})
        root = ET.parse(tmp / "junit.xml").getroot()
        assert root.attrib["tests"] == "3"
        assert root.attrib["failures"] == "1"
        assert root.attrib["errors"] == "1"
        print("ok: JSON / JUnit 报告写出 ✅")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_cli_list_and_filter() -> None:
    runner = Path(run_all.__file__).resolve()
    res = subprocess.run(
        [sys.executable, str(runner), "--list", "--unit-only", "test_risk.py"],
        capture_output=True, text=True, encoding="utf-8", check=False)
    assert res.returncode == 0, res.stderr
    assert "test_risk.py" in res.stdout
    assert "test_risk.py\tunit" in res.stdout
    print("ok: CLI 列表模式 ✅")


def check_fail_fast_scheduler() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="runner-failfast-"))
    try:
        tests_dir = tmp / "tests"
        tests_dir.mkdir()
        (tests_dir / "test_00_fail.py").write_text(
            "import sys\nsys.exit(1)\n", encoding="utf-8")
        (tests_dir / "test_01_pass.py").write_text("print('ok')\n", encoding="utf-8")
        items = run_all.discover_tests(tests_dir, tier="unit")
        results = run_all.run_tests(
            items, timeout=10, jobs=1, fail_fast=True, cwd=tmp,
            env=run_all._base_env())
        assert list(results) == ["test_00_fail.py"], results
        assert results["test_00_fail.py"].status == "failed"
        print("ok: --fail-fast 首个失败后不再启动新用例 ✅")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    check_discovery_and_sharding()
    check_shard_parser()
    check_reports()
    check_cli_list_and_filter()
    check_fail_fast_scheduler()
    print("test_test_runner: 全部通过")


if __name__ == "__main__":
    main()
