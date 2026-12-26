"""ruff 检查的「基线不回升」门禁。

仓库在接入 CI 之前已经积压了一批 ruff 告警（规则集见 pyproject.toml）。一次性
全量清理会把大量机械改动和功能改动混在同一个diff里，没法评审，所以这里按
「文件 × 规则」记录现存量，只拦新增：

- 基线里已有的文件：每条规则的告警数不得超过基线；
- 新文件、基线里没有的「文件 × 规则」组合：必须为 0；
- 告警数下降时提示刷新基线（不强制，避免清理告警反而卡住）。

用法（仓库根目录；ruff 版本须与 .github/workflows/ci.yml 里的保持一致）：

    uvx ruff@0.17.8 check . --output-format json --output-file ruff-report.json
    uv run python tools/lint_budget.py ruff-report.json            # 校验；有回升退出 1
    uv run python tools/lint_budget.py ruff-report.json --update   # 清理告警后刷新基线
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "tools" / "lint_baseline.json"


def load_report(path: Path) -> Counter[tuple[str, str]]:
    """读 ruff 的 JSON 报告，归一成 (仓库相对路径, 规则代码) → 条数。"""
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SystemExit(f"无法读取 ruff 报告 {path}：{e}") from None
    if not isinstance(items, list):
        raise SystemExit(f"ruff 报告格式不对（应为数组）：{path}")
    counts: Counter[tuple[str, str]] = Counter()
    for item in items:
        raw = str(item.get("filename") or "")
        code = str(item.get("code") or "")
        try:
            rel = Path(raw).resolve().relative_to(ROOT).as_posix()
        except ValueError:
            rel = raw.replace("\\", "/")
        counts[(rel, code)] += 1
    return counts


def load_baseline() -> dict[str, dict[str, int]]:
    if not BASELINE.is_file():
        return {}
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    return {file: dict(rules) for file, rules in data.get("files", {}).items()}


def dump_baseline(counts: Counter[tuple[str, str]]) -> None:
    files: dict[str, dict[str, int]] = {}
    for (file, code), n in sorted(counts.items()):
        files.setdefault(file, {})[code] = n
    payload = {"ruff": "0.17.8", "files": files}
    BASELINE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("--")]
    update = "--update" in argv[1:]
    if len(args) != 1:
        print(__doc__)
        return 2
    counts = load_report(Path(args[0]))

    if update:
        dump_baseline(counts)
        total = sum(counts.values())
        print(f"基线已更新：{len({f for f, _ in counts})} 个文件，共 {total} 条告警 → {BASELINE.relative_to(ROOT).as_posix()}")
        return 0

    baseline = load_baseline()
    regressions: list[tuple[str, str, int, int]] = []
    for (file, code), n in sorted(counts.items()):
        allowed = baseline.get(file, {}).get(code, 0)
        if n > allowed:
            regressions.append((file, code, allowed, n))
    improved: list[tuple[str, str, int, int]] = []
    for file, rules in sorted(baseline.items()):
        for code, allowed in sorted(rules.items()):
            n = counts.get((file, code), 0)
            if n < allowed:
                improved.append((file, code, allowed, n))

    total = sum(counts.values())
    base_total = sum(n for rules in baseline.values() for n in rules.values())
    print(f"ruff 告警：当前 {total} 条，基线 {base_total} 条"
          f"（{len({f for f, _ in counts})} / {len(baseline)} 个文件）")
    if regressions:
        print("\n新增 ruff 告警（基线只降不升）：")
        for file, code, allowed, n in regressions:
            where = "新文件" if file not in baseline else f"基线 {allowed}"
            print(f"  {file}: {code} ×{n}（{where}）")
        print("\n请修掉这些告警；确属误报用行内 noqa 并写明原因。")
        return 1
    if improved:
        print(f"\n有 {len(improved)} 组告警低于基线，可运行 "
              f"`uv run python tools/lint_budget.py ruff-report.json --update` 刷新基线。")
    print("ruff 基线校验通过 ✓")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
