"""CTX-02 固定基准：跨项目共享前缀 + 单项目前缀缓存命中率。

运行：uv run python tests/test_prompt_cache_benchmark.py

这是确定性基准（不调用真实 Provider）：
- 共享前缀：不同项目名/指南/记忆下，`# 角色` 之前的通用协议必须完全一致；
- 前缀命中率：固定指南 + 变化的架构/经验记忆，稳定前缀字符数 / 系统提示词
  字符数应达到 95% 参考目标。真实 Provider 的 token 缓存命中率由 usage 字段
  另行记录，本基准只验证提示词结构没有把动态内容插到前缀中间。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.config import ProjectConfig
from orcsy.runtime.prompts import build_system_prompt, prompt_cache_info


def _guide(lines: int = 500) -> str:
    return "# Guide\n\n" + "\n".join(
        f"- rule {i}: keep the change small and run the project tests"
        for i in range(lines))


def _prompt(name: str, guide: str, arch: str, notes: str) -> str:
    return build_system_prompt(
        ProjectConfig(name=name, path=Path("/bench") / name),
        guide, True, architecture=arch, notes=notes)


def check_cross_project_shared_prefix() -> None:
    guide = _guide()
    a = _prompt("alpha", guide, "## 架构\nA", "## 经验\nA")
    b = _prompt("beta", guide, "## 架构\nB", "## 经验\nB")
    ia, ib = prompt_cache_info(a), prompt_cache_info(b)
    assert ia["shared_prefix_chars"] > 1500, ia
    assert ia["shared_prefix_hash"] == ib["shared_prefix_hash"], (ia, ib)
    assert ia["prefix_hash"] != ib["prefix_hash"], "项目专属内容应改变完整前缀"
    print(f"① 跨项目共享前缀：{ia['shared_prefix_chars']} 字符，哈希一致 ✅")


def check_prefix_hit_ratio() -> None:
    guide = _guide(500)
    base = _prompt("alpha", guide, "## 架构\nA", "## 经验\nA")
    info = prompt_cache_info(base)
    ratio = info["prefix_chars"] / info["system_chars"]
    assert ratio >= 0.95, f"固定基准前缀占比 {ratio:.2%} 低于 95%"
    # 记忆变化只影响尾部：前缀哈希不变，命中率仍达标
    changed = _prompt("alpha", guide, "## 架构\nB", "## 经验\nB")
    changed_info = prompt_cache_info(changed)
    assert changed_info["prefix_hash"] == info["prefix_hash"]
    changed_ratio = changed_info["prefix_chars"] / changed_info["system_chars"]
    assert changed_ratio >= 0.95, changed_ratio
    print(f"② 单项目固定基准：前缀占比 {ratio:.2%}（>=95%），"
          f"记忆变化后 {changed_ratio:.2%} ✅")


def main() -> int:
    check_cross_project_shared_prefix()
    check_prefix_hit_ratio()
    print("\nCTX-02 固定基准通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
