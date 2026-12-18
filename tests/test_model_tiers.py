"""模型推理档位（reasoning_effort）测试：能力识别、校验、载荷映射与保存往返。

运行：uv run python tests/test_model_tiers.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.config import (
    LLMConfig,
    _coerce_llm,
    _llm_to_yaml,
    normalize_llm_override,
    resolve_llm,
    save_config,
)
from orcsy.llm import LLMClient, LLMError
from orcsy.model_tiers import (
    REASONING_EFFORT_VALUES,
    anthropic_thinking_budget,
    is_openai_reasoning_model,
    normalize_reasoning_effort,
    reasoning_tier_capability,
)


def check_capability_and_validation() -> None:
    for model in ("gpt-5", "gpt-5-mini", "gpt-5.2", "openai/gpt-5-codex",
                  "o1", "o1-preview", "o3-mini", "o4-mini", "azure/o4-mini"):
        assert is_openai_reasoning_model(model), model
    for model in ("gpt-4o", "deepseek-chat", "claude-sonnet-4-5",
                  "o2-mini", "glm-4-plus", ""):
        assert not is_openai_reasoning_model(model), model

    cap = reasoning_tier_capability("openai", "gpt-5")
    assert cap["supported"] is True
    assert cap["param"] == "reasoning_effort"
    assert cap["values"] == list(REASONING_EFFORT_VALUES)
    assert cap["needs_thinking"] is False

    cap_a = reasoning_tier_capability("anthropic", "claude-sonnet-4-5")
    assert cap_a["supported"] is True
    assert cap_a["param"] == "thinking.budget_tokens"
    assert cap_a["needs_thinking"] is True

    assert not reasoning_tier_capability("openai", "deepseek-chat")["supported"]
    assert not reasoning_tier_capability("anthropic", "")["supported"]

    assert normalize_reasoning_effort(None) == ""
    assert normalize_reasoning_effort("HIGH") == "high"
    for bad in ("max", "xhigh", 3):
        try:
            normalize_reasoning_effort(bad, context="llm")
            raise AssertionError(f"reasoning_effort={bad!r} 应报错")
        except ValueError as e:
            assert "reasoning_effort" in str(e), e

    cfg = _coerce_llm({"api_key": "sk-x", "reasoning_effort": "HIGH"})
    assert cfg.reasoning_effort == "high"
    assert _coerce_llm({"api_key": "sk-x"}).reasoning_effort == ""
    try:
        _coerce_llm({"api_key": "sk-x", "reasoning_effort": "turbo"})
        raise AssertionError("非法 reasoning_effort 应报错")
    except ValueError as e:
        assert "reasoning_effort" in str(e), e

    glob = LLMConfig(api_key="sk-g", reasoning_effort="high")
    assert resolve_llm(glob, {"model": "x"}).reasoning_effort == "high"
    assert resolve_llm(glob, {"reasoning_effort": "low"}).reasoning_effort == "low"
    assert normalize_llm_override({"reasoning_effort": "medium", "typo": 1}) == {
        "reasoning_effort": "medium"}
    print("ok: 能力识别 / 值校验 / 覆盖继承")


def check_payloads() -> None:
    # OpenAI 推理模型：带 reasoning_effort；留空或未知模型不注入
    c = LLMClient(LLMConfig(api_key="k", model="gpt-5", reasoning_effort="high"))
    c.reset("sys")
    assert c._payload_openai(True)["reasoning_effort"] == "high"

    c0 = LLMClient(LLMConfig(api_key="k", model="gpt-5"))
    c0.reset("sys")
    assert "reasoning_effort" not in c0._payload_openai(True)

    c_ds = LLMClient(LLMConfig(api_key="k", model="deepseek-chat",
                               reasoning_effort="high"))
    c_ds.reset("sys")
    assert "reasoning_effort" not in c_ds._payload_openai(True)

    c_ex = LLMClient(LLMConfig(api_key="k", model="gpt-5",
                               reasoning_effort="high",
                               extra_body={"reasoning_effort": "low"}))
    c_ex.reset("sys")
    assert c_ex._payload_openai(True)["reasoning_effort"] == "low"

    # Anthropic：档位映射 thinking 预算比例，仍受 1024 <= budget < max_tokens 约束
    for tier, fraction in (("low", 0.25), ("medium", 0.5), ("high", 0.75)):
        ca = LLMClient(LLMConfig(provider="anthropic", api_key="k",
                                 model="claude-sonnet-4-5", max_tokens=8192,
                                 enable_thinking=True, reasoning_effort=tier))
        ca.reset("sys")
        ca.messages.append({"role": "user", "content": "hi"})
        p = ca._payload_anthropic(False)
        budget = p["thinking"]["budget_tokens"]
        assert budget == anthropic_thinking_budget(8192, tier), (tier, budget)
        assert budget == int(8192 * fraction), (tier, budget)
        assert 1024 <= budget < p["max_tokens"]
        assert "temperature" not in p

    # 缺省档位保持原有 medium（50%）行为
    ca_default = LLMClient(LLMConfig(provider="anthropic", api_key="k",
                                     model="claude-test", max_tokens=8192,
                                     enable_thinking=True))
    ca_default.reset("sys")
    ca_default.messages.append({"role": "user", "content": "hi"})
    assert ca_default._payload_anthropic(False)["thinking"]["budget_tokens"] == 4096

    # 未开启思考时档位不产生 thinking 参数
    ca_off = LLMClient(LLMConfig(provider="anthropic", api_key="k",
                                 model="claude-test", max_tokens=8192,
                                 enable_thinking=False, reasoning_effort="high"))
    ca_off.reset("sys")
    ca_off.messages.append({"role": "user", "content": "hi"})
    assert "thinking" not in ca_off._payload_anthropic(False)

    # max_tokens 过小仍明确报错
    try:
        cb = LLMClient(LLMConfig(provider="anthropic", api_key="k",
                                 model="claude-test", max_tokens=1024,
                                 enable_thinking=True))
        cb.reset("sys")
        cb.messages.append({"role": "user", "content": "hi"})
        cb._payload_anthropic(False)
        raise AssertionError("max_tokens=1024 开启思考应报错")
    except LLMError as e:
        assert "max_tokens" in str(e)

    # AI 生成提交说明同样透传 OpenAI reasoning_effort
    from orcsy import llm as llm_mod
    captured: list[dict] = []
    orig_post = llm_mod.LLMClient._post

    def fake_post(self, url, payload, headers):
        captured.append(payload)
        return {"choices": [{"message": {"content": "feat: tier"}}]}

    llm_mod.LLMClient._post = fake_post  # type: ignore[method-assign]
    try:
        llm_mod.generate_commit_message(
            "openai", "http://x/v1", "k", "gpt-5", "diff --git a x b x",
            reasoning_effort="high")
        llm_mod.generate_commit_message(
            "openai", "http://x/v1", "k", "deepseek-chat", "diff --git a x b x",
            reasoning_effort="high")
    finally:
        llm_mod.LLMClient._post = orig_post  # type: ignore[method-assign]
    assert captured[0].get("reasoning_effort") == "high"
    assert "reasoning_effort" not in captured[1]
    print("ok: OpenAI reasoning_effort / Anthropic thinking 预算档位 + 提交说明透传")


def check_roundtrip_and_settings() -> None:
    y = _llm_to_yaml(LLMConfig(api_key="k", reasoning_effort="low"))
    assert y["reasoning_effort"] == "low"
    y0 = _llm_to_yaml(LLMConfig(api_key="k"))
    assert "reasoning_effort" not in y0

    tmp = Path(tempfile.mkdtemp(prefix="orcsy-tier-"))
    try:
        cfg_file = tmp / "config.yaml"
        cfg_file.write_text(
            "llm:\n"
            "  provider: openai\n"
            "  api_key: sk-test\n"
            "  base_url: http://test/v1\n"
            "  model: gpt-5\n"
            "  reasoning_effort: high\n",
            encoding="utf-8",
        )
        from orcsy.config import AppConfig, WebConfig, load_config
        from orcsy.scheduler import Scheduler
        from orcsy.web import AppState

        cfg = load_config(cfg_file, require_api_key=False)
        assert cfg.llm.reasoning_effort == "high"
        save_config(cfg)
        assert load_config(cfg_file, require_api_key=False).llm.reasoning_effort == "high"

        # Web save_settings：合法档位落盘并随 /api/state 暴露；非法档位拒绝且不半写
        state = AppState(cfg, Scheduler(cfg), log_path=str(tmp / "orcsy.log"))
        res = state.save_settings({"llm": {
            "provider": "openai", "model": "gpt-5", "base_url": "http://test/v1",
            "temperature": 0.2, "max_tokens": 4096, "max_context_tokens": 131072,
            "enable_thinking": False, "reasoning_effort": "medium",
            "timeout_seconds": 120, "retry_count": 5, "retry_cooldown_seconds": 0,
            "extra_body": {}, "tool_protocol": "native",
        }})
        assert res.get("ok") is True, res
        assert state.config.llm.reasoning_effort == "medium"
        assert state.full_state()["llm"]["reasoning_effort"] == "medium"
        invalid_llm = {
            "provider": "openai", "model": "gpt-5", "base_url": "http://test/v1",
            "temperature": 0.2, "max_tokens": 4096, "max_context_tokens": 131072,
            "enable_thinking": False, "reasoning_effort": "turbo",
            "timeout_seconds": 120, "retry_count": 5, "retry_cooldown_seconds": 0,
            "extra_body": {}, "tool_protocol": "native",
        }
        try:
            state.save_settings({"llm": invalid_llm})
            raise AssertionError("非法档位应被 save_settings 拒绝")
        except ValueError as e:
            assert "reasoning_effort" in str(e), e
        assert state.config.llm.reasoning_effort == "medium"

        # 审查模型档位：保存/暴露；后续只改其它项不重置档位
        res = state.save_settings({"review": {
            "enabled": True,
            "llm": {"provider": "openai", "model": "o3-mini",
                    "base_url": "http://test/v1",
                    "reasoning_effort": "high", "enable_thinking": False},
            "max_turns": 10,
        }})
        assert res.get("ok") is True, res
        assert state.config.review.llm.reasoning_effort == "high"
        full = state.full_state()["review_cfg"]
        assert full["reasoning_effort"] == "high"
        assert full["enable_thinking"] is False

        res = state.save_settings({"review": {
            "enabled": True,
            "llm": {"provider": "openai", "model": "o3-mini",
                    "base_url": "http://test/v1"},
            "max_turns": 12,
        }})
        assert res.get("ok") is True, res
        assert state.config.review.llm.reasoning_effort == "high"
        assert state.config.review.llm.enable_thinking is False
        print("ok: 配置/审查保存往返 + full_state 暴露 + 非法值拒绝")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_override_roundtrip() -> None:
    """项目 / 角色预设 / 小组成员的 reasoning_effort 能读入、继承并写回。"""
    from orcsy.config import load_config

    tmp = Path(tempfile.mkdtemp(prefix="orcsy-tier-override-"))
    try:
        proj = tmp / "proj"
        proj.mkdir()
        cfg_file = tmp / "config.yaml"
        cfg_file.write_text(
            "llm:\n"
            "  api_key: sk-test\n"
            "  base_url: http://test/v1\n"
            "  model: gpt-5\n"
            "  reasoning_effort: high\n"
            "agent_profiles:\n"
            "  fast:\n"
            "    name: Fast\n"
            "    role: custom\n"
            "    llm:\n"
            "      model: gpt-5-mini\n"
            "      reasoning_effort: low\n"
            "projects:\n"
            "  - name: p\n"
            f"    path: {proj.as_posix()}\n"
            "    llm:\n"
            "      model: gpt-5\n"
            "      reasoning_effort: high\n"
            "    team:\n"
            "      enabled: true\n"
            "      members:\n"
            "        - id: backend\n"
            "          profile: fast\n"
            "          llm:\n"
            "            reasoning_effort: medium\n",
            encoding="utf-8",
        )
        cfg = load_config(cfg_file, require_api_key=False)
        assert cfg.llm.reasoning_effort == "high"
        assert cfg.agent_profiles["fast"].llm["reasoning_effort"] == "low"
        proj_cfg = cfg.projects[0]
        assert proj_cfg.llm["reasoning_effort"] == "high"
        member = proj_cfg.team.members[0]
        assert member.llm["reasoning_effort"] == "medium"

        # 继承链：全局 high → 项目 high → 预设 low → 成员 medium；清空覆盖后回到上级
        from orcsy.config import resolve_llm
        eff_proj = resolve_llm(cfg.llm, proj_cfg.llm)
        eff_prof = resolve_llm(eff_proj, cfg.agent_profiles["fast"].llm)
        eff_member = resolve_llm(eff_prof, member.llm)
        assert eff_proj.reasoning_effort == "high"
        assert eff_prof.reasoning_effort == "low"
        assert eff_member.reasoning_effort == "medium"
        assert resolve_llm(eff_prof, {"model": "x"}).reasoning_effort == "low"

        save_config(cfg)
        cfg2 = load_config(cfg_file, require_api_key=False)
        assert cfg2.llm.reasoning_effort == "high"
        assert cfg2.projects[0].llm["reasoning_effort"] == "high"
        assert cfg2.agent_profiles["fast"].llm["reasoning_effort"] == "low"
        assert cfg2.projects[0].team.members[0].llm["reasoning_effort"] == "medium"
        print("ok: 项目/角色预设/小组成员档位继承链与存盘往返")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    check_capability_and_validation()
    check_payloads()
    check_roundtrip_and_settings()
    check_override_roundtrip()
    print("\n模型档位（reasoning_effort）测试全部通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
