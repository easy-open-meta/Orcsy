"""稳定前缀与 KV Cache 计量（CTX-02）自检：提示词顺序、前缀指纹、用量解析。

运行：uv run python tests/test_prompt_cache.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.config import LLMConfig, ProjectConfig
from orcsy.llm import LLMClient
from orcsy.runtime.prompts import PROMPT_CACHE_VERSION, build_system_prompt, prompt_cache_info
from orcsy.runtime.usage import UsageStore


def _prompt(name: str, architecture: str, notes: str) -> str:
    return build_system_prompt(
        ProjectConfig(name=name, path=Path("C:/proj")),
        "## 指南\n\n- 跑测试\n",
        True,
        architecture=architecture,
        notes=notes,
    )


def check_prompt_order_and_prefix() -> None:
    base = _prompt("demo", "## 架构\n分层", "## 经验\n跑 pytest")
    arch_at = base.find("# Project Architecture")
    notes_at = base.find("# Project Notes")
    guide_at = base.find("# Development Guide")
    workspace_at = base.find("## Workspace")
    assert guide_at != -1 and workspace_at != -1
    assert arch_at > workspace_at and notes_at > workspace_at, "动态记忆必须在稳定内容之后"
    assert arch_at < notes_at  # 架构在前、经验最后（两者都在尾部）

    info = prompt_cache_info(base)
    assert info["version"] == PROMPT_CACHE_VERSION
    assert 0 < info["prefix_chars"] < info["system_chars"]
    assert len(info["prefix_hash"]) == 16

    # 只改动态记忆：稳定前缀哈希不变；改项目名/指南：前缀哈希变化
    changed_memory = _prompt("demo", "## 架构\n新分层", "## 经验\n新经验")
    assert prompt_cache_info(changed_memory)["prefix_hash"] == info["prefix_hash"]
    changed_project = _prompt("demo2", "## 架构\n分层", "## 经验\n跑 pytest")
    assert prompt_cache_info(changed_project)["prefix_hash"] != info["prefix_hash"]
    print("① 提示词顺序（动态记忆尾部）/ 稳定前缀指纹 ✅")


def check_llm_cache_usage() -> None:
    client = LLMClient(LLMConfig(api_key="k", base_url="http://localhost:9", model="m"))
    events: list[dict] = []
    client.event_sink = lambda kind, **data: events.append({"kind": kind, **data})

    client._acc_usage({"usage": {"prompt_tokens": 100, "completion_tokens": 10,
                                 "prompt_tokens_details": {"cached_tokens": 60}}},
                      "openai")
    assert client.usage["cached_tokens"] == 60
    assert client.usage["cache_write_tokens"] == 0
    assert events[-1]["cached_tokens"] == 60

    client._acc_usage({"usage": {"input_tokens": 50, "output_tokens": 5,
                                 "cache_read_input_tokens": 20,
                                 "cache_creation_input_tokens": 30}},
                      "anthropic")
    assert client.usage["cached_tokens"] == 80
    assert client.usage["cache_write_tokens"] == 30
    assert client.usage["prompt_tokens"] == 150
    assert events[-1]["cache_write_tokens"] == 30
    print("② OpenAI/Anthropic 缓存命中与写入 token 解析 ✅")


def check_usage_store() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store = UsageStore(Path(tmp) / "usage.jsonl")
        entry = store.record("p", "t1", "done", 2, 120, 15,
                             cached_tokens=70, cache_write_tokens=5)
        assert entry["cached_tokens"] == 70 and entry["cache_write_tokens"] == 5
        reloaded = UsageStore(Path(tmp) / "usage.jsonl")
        assert reloaded._entries[0]["cached_tokens"] == 70
        summary = reloaded.summary()
        assert summary["total"]["cached_tokens"] == 70
        assert summary["total"]["cache_write_tokens"] == 5
        assert summary["projects"][0]["cached_tokens"] == 70
    print("③ 用量台账持久化缓存 token 字段 ✅")


def main() -> int:
    check_prompt_order_and_prefix()
    check_llm_cache_usage()
    check_usage_store()
    print("\n稳定前缀与 KV Cache 计量（CTX-02）全部自检通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
