"""模型推理档位（reasoning_effort）测试：仅按厂商模型列表回报能力启用档位。

覆盖：
- 厂商元数据解析（Magpie / OpenRouter 风格与嵌套形态）、无元数据一律不支持；
- 档位值安全校验（不再写死 low/medium/high，动态接受厂商回报值）；
- LLM 载荷映射：OpenAI 兼容 reasoning_effort、Anthropic thinking 预算比例；
- fetch_models 缓存能力、落盘复用与 /api/state 仅暴露当前配置引用的模型；
- 配置 / 审查 / 项目 / 预设 / 小组成员档位继承与存盘往返。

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
    load_config,
    normalize_llm_override,
    resolve_llm,
    save_config,
)
from orcsy.llm import LLMClient, LLMError, list_models
from orcsy.runtime.model_tiers import (
    ANTHROPIC_BUDGET_FRACTIONS,
    REASONING_EFFORT_VALUES,
    anthropic_thinking_budget,
    capability_key,
    extract_reasoning_levels,
    normalize_reasoning_effort,
    reasoning_tier_capability,
)


def check_metadata_and_validation() -> None:
    # 没有任何厂商回报：即使模型名是 GPT/Claude 也必须不支持（档位选择隐藏）
    for prov in ("openai", "anthropic"):
        for model in ("gpt-5", "o3-mini", "claude-sonnet-4-5", "deepseek-chat"):
            cap = reasoning_tier_capability(prov, model)
            assert cap["supported"] is False, (prov, model, cap)
            assert cap["values"] == []
        cap_bool = reasoning_tier_capability(
            prov, "gpt-5", {"reasoning": True, "supported_parameters": ["tools"]})
        assert cap_bool["supported"] is False, cap_bool
        cap_empty = reasoning_tier_capability(prov, "gpt-5", {"reasoning_levels": []})
        assert cap_empty["supported"] is False, cap_empty
        cap_bad = reasoning_tier_capability(prov, "gpt-5", {"reasoning_levels": "high level"})
        assert cap_bad["supported"] is False, cap_bad
    assert reasoning_tier_capability("openai", "", {"reasoning_levels": ["high"]})[
        "supported"] is False

    levels = extract_reasoning_levels({
        "reasoning_levels": ["low", "medium", "high"],
        "supported_reasoning_levels": [
            {"effort": "low"}, {"effort": "xhigh"}, {"effort": "HIGH"},
            {"name": "max"}, {"value": "minimal"}, {"id": "custom-level"},
            {"effort": "bad level"}, {"effort": "9bad"},
        ],
    })
    assert levels == ["low", "medium", "high", "xhigh", "max", "minimal",
                      "custom-level"], levels
    assert extract_reasoning_levels({
        "capabilities": {"reasoning_efforts": "minimal, high, none"},
    }) == ["minimal", "high", "none"]
    assert extract_reasoning_levels({
        "features": {"supported_reasoning_levels": ["auto", "high"]},
    }) == ["auto", "high"]
    assert extract_reasoning_levels({
        "model_capabilities": {"reasoning_levels": [{"value": "low"}]},
    }) == ["low"]
    assert extract_reasoning_levels({"reasoning_levels": "low;high"}) == ["low", "high"]
    assert extract_reasoning_levels("not-a-dict") == []

    cap = reasoning_tier_capability("openai", "m-rich", {
        "reasoning_levels": ["minimal", "low", "medium", "high", "xhigh", "max"],
    })
    assert cap == {
        "supported": True,
        "param": "reasoning_effort",
        "values": ["minimal", "low", "medium", "high", "xhigh", "max"],
        "needs_thinking": False,
        "source": "vendor",
    }, cap
    cap_a = reasoning_tier_capability("anthropic", "m-a", {
        "supported_reasoning_levels": [{"effort": "low"}, {"effort": "max"}],
    })
    assert cap_a["supported"] is True
    assert cap_a["param"] == "thinking.budget_tokens"
    assert cap_a["needs_thinking"] is True
    assert cap_a["values"] == ["low", "max"]

    # 校验是可安全传输的档位名（不再写死枚举），任意厂商回报的新值可保存
    assert normalize_reasoning_effort(None) == ""
    assert normalize_reasoning_effort("") == ""
    assert normalize_reasoning_effort("HIGH") == "high"
    assert normalize_reasoning_effort("XHigh") == "xhigh"
    assert normalize_reasoning_effort("max") == "max"
    assert normalize_reasoning_effort("vendor-custom") == "vendor-custom"
    assert normalize_reasoning_effort("low.2") == "low.2"
    for bad in ("high level", "9low", "-low", "a" * 33, "档位", 3):
        try:
            normalize_reasoning_effort(bad, context="llm")
            raise AssertionError(f"reasoning_effort={bad!r} 应报错")
        except ValueError as e:
            msg = str(e)
            assert "reasoning_effort" in msg and "厂商回报" in msg, msg

    assert REASONING_EFFORT_VALUES[0] == "none"
    assert len(REASONING_EFFORT_VALUES) >= 12

    cfg = _coerce_llm({"api_key": "sk-x", "reasoning_effort": "HIGH"})
    assert cfg.reasoning_effort == "high"
    cfg2 = _coerce_llm({"api_key": "sk-x", "reasoning_effort": "xhigh"})
    assert cfg2.reasoning_effort == "xhigh"
    assert _coerce_llm({"api_key": "sk-x"}).reasoning_effort == ""
    try:
        _coerce_llm({"api_key": "sk-x", "reasoning_effort": "high level"})
        raise AssertionError("非法 reasoning_effort 应报错")
    except ValueError as e:
        assert "reasoning_effort" in str(e), e

    glob = LLMConfig(api_key="sk-g", reasoning_effort="high")
    assert resolve_llm(glob, {"model": "x"}).reasoning_effort == "high"
    assert resolve_llm(glob, {"reasoning_effort": "low"}).reasoning_effort == "low"
    assert resolve_llm(glob, {"reasoning_effort": "ultra"}).reasoning_effort == "ultra"
    assert normalize_llm_override({"reasoning_effort": "max", "typo": 1}) == {
        "reasoning_effort": "max"}

    # 缓存键大小写 / 末尾斜杠归一化一致
    assert capability_key("OpenAI", "https://X/V1/", "GPT-5") == capability_key(
        "openai", " https://x/v1 ", "gpt-5")
    assert capability_key("", "", "") == "openai||"
    print("ok: 厂商元数据解析 / 无元数据隐藏 / 安全值校验 / 覆盖继承")


def check_payloads() -> None:
    # OpenAI 兼容面：只要配置了厂商回报档位就发送，不再按模型名过滤
    c = LLMClient(LLMConfig(api_key="k", model="any-vendor-model",
                            reasoning_effort="xhigh"))
    c.reset("sys")
    assert c._payload_openai(True)["reasoning_effort"] == "xhigh"

    c0 = LLMClient(LLMConfig(api_key="k", model="gpt-5"))
    c0.reset("sys")
    assert "reasoning_effort" not in c0._payload_openai(True)

    c_ds = LLMClient(LLMConfig(api_key="k", model="deepseek-chat",
                               reasoning_effort="max"))
    c_ds.reset("sys")
    assert c_ds._payload_openai(True)["reasoning_effort"] == "max"

    c_ex = LLMClient(LLMConfig(api_key="k", model="gpt-5",
                               reasoning_effort="high",
                               extra_body={"reasoning_effort": "low"}))
    c_ex.reset("sys")
    assert c_ex._payload_openai(True)["reasoning_effort"] == "low"

    # Anthropic：档位映射 thinking 预算比例，仍受 1024 <= budget < max_tokens 约束
    cases = (("minimal", 0.1), ("low", 0.25), ("medium", 0.5),
             ("high", 0.75), ("xhigh", 0.85), ("max", 0.9), ("ultra", 0.95))
    assert set(ANTHROPIC_BUDGET_FRACTIONS) >= {t for t, _ in cases}
    for tier, fraction in cases:
        ca = LLMClient(LLMConfig(provider="anthropic", api_key="k",
                                 model="claude-sonnet-4-5", max_tokens=16384,
                                 enable_thinking=True, reasoning_effort=tier))
        ca.reset("sys")
        ca.messages.append({"role": "user", "content": "hi"})
        p = ca._payload_anthropic(False)
        budget = p["thinking"]["budget_tokens"]
        assert budget == anthropic_thinking_budget(16384, tier), (tier, budget)
        assert budget == int(16384 * fraction), (tier, budget)
        assert 1024 <= budget < p["max_tokens"]
        assert "temperature" not in p

    # 缺省档位保持原有 medium（50%）行为
    ca_default = LLMClient(LLMConfig(provider="anthropic", api_key="k",
                                     model="claude-test", max_tokens=8192,
                                     enable_thinking=True))
    ca_default.reset("sys")
    ca_default.messages.append({"role": "user", "content": "hi"})
    assert ca_default._payload_anthropic(False)["thinking"]["budget_tokens"] == 4096

    # 未开启思考 / 明确 off 档位：不产生 thinking 参数并保留 temperature
    for tier in ("", "high", "off", "none", "disabled"):
        ca_off = LLMClient(LLMConfig(
            provider="anthropic", api_key="k", model="claude-test",
            max_tokens=8192, enable_thinking=False, reasoning_effort=tier))
        ca_off.reset("sys")
        ca_off.messages.append({"role": "user", "content": "hi"})
        off_payload = ca_off._payload_anthropic(False)
        assert "thinking" not in off_payload, tier
    for tier in ("off", "none", "disabled"):
        ca_disabled = LLMClient(LLMConfig(
            provider="anthropic", api_key="k", model="claude-test",
            max_tokens=8192, enable_thinking=True, reasoning_effort=tier))
        ca_disabled.reset("sys")
        ca_disabled.messages.append({"role": "user", "content": "hi"})
        p_off = ca_disabled._payload_anthropic(False)
        assert "thinking" not in p_off, (tier, p_off)
        assert "temperature" in p_off, (tier, p_off)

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

    # AI 生成提交说明同样透传 OpenAI reasoning_effort（任意模型）
    from orcsy import llm as llm_mod
    captured: list[dict] = []
    orig_post = llm_mod.LLMClient._post

    def fake_post(self, url, payload, headers):
        captured.append(payload)
        return {"choices": [{"message": {"content": "feat: tier"}}]}

    llm_mod.LLMClient._post = fake_post  # type: ignore[method-assign]
    try:
        llm_mod.generate_commit_message(
            "openai", "http://x/v1", "k", "vendor-model", "diff --git a x b x",
            reasoning_effort="xhigh")
        llm_mod.generate_commit_message(
            "openai", "http://x/v1", "k", "deepseek-chat", "diff --git a x b x")
    finally:
        llm_mod.LLMClient._post = orig_post  # type: ignore[method-assign]
    assert captured[0].get("reasoning_effort") == "xhigh"
    assert "reasoning_effort" not in captured[1]
    print("ok: OpenAI reasoning_effort / Anthropic thinking 预算档位 + 提交说明透传")


def check_list_models_and_cache() -> None:
    """fetch_models 按厂商回报缓存能力；落盘后重建 AppState 仍可读回。"""
    import httpx

    from orcsy.runtime.scheduler import Scheduler
    from orcsy.web import AppState

    tmp = Path(tempfile.mkdtemp(prefix="orcsy-tier-cache-"))
    try:
        cfg_file = tmp / "config.yaml"
        cfg_file.write_text(
            "llm:\n"
            "  provider: openai\n"
            "  api_key: sk-test\n"
            "  base_url: http://localhost:9/V1/\n"
            "  model: m-rich\n",
            encoding="utf-8",
        )
        cfg = load_config(cfg_file, require_api_key=False)
        st = AppState(cfg, Scheduler(cfg), log_path=str(tmp / "orcsy.log"))
        results = [
            {"id": "m-rich", "context_window": 128000, "max_output_tokens": 32000,
             "reasoning_levels": ["low", "medium", "high", "xhigh"],
             "supported_reasoning_levels": [{"effort": "low"}, {"effort": "xhigh"}]},
            {"id": "m-plain", "connection": {"reasoning": True}},
            {"id": "m-nested",
             "capabilities": {"reasoning_efforts": "minimal, max"}},
            {"id": "m-anthropic",
             "supported_reasoning_levels": [{"effort": "low"}, {"effort": "max"}]},
        ]
        orig_get = httpx.get
        calls: list[str] = []

        class FakeResp:
            status_code = 200

            def json(self):
                return {"data": results}

        def fake_get(url, headers=None, timeout=None, **kw):
            calls.append(url)
            return FakeResp()

        httpx.get = fake_get
        try:
            r = st.fetch_models({})
        finally:
            httpx.get = orig_get
        assert r["ok"], r
        assert calls and calls[0].endswith("/models"), calls
        by_id = {m["id"]: m for m in r["models"]}
        rich = by_id["m-rich"]["tier"]
        assert rich["supported"] and rich["values"] == [
            "low", "medium", "high", "xhigh"], rich
        assert by_id["m-plain"]["tier"]["supported"] is False
        assert by_id["m-plain"]["tier"]["values"] == []
        nested = by_id["m-nested"]["tier"]
        assert nested["supported"] and nested["values"] == ["minimal", "max"], nested
        anthropic_tier = by_id["m-anthropic"]["tier"]
        assert anthropic_tier["supported"]
        assert anthropic_tier["needs_thinking"] is False  # 按 openai 协议回报

        key = capability_key("openai", "http://localhost:9/V1/", "m-rich")
        assert key == "openai|http://localhost:9/v1|m-rich"
        caps_file = tmp / "state" / "model_capabilities.json"
        assert caps_file.is_file()
        full = st.full_state()
        caps = full["model_capabilities"]
        # 仅当前配置引用的模型出现在 state 中；未配置模型不暴露
        assert key in caps, caps
        assert "openai|http://localhost:9/v1|m-plain" not in caps
        assert "openai|http://localhost:9/v1|m-nested" not in caps
        assert caps[key]["values"] == ["low", "medium", "high", "xhigh"]

        # 重建 AppState：从落盘缓存读回能力
        st2 = AppState(load_config(cfg_file, require_api_key=False),
                       Scheduler(cfg), log_path=str(tmp / "orcsy.log"))
        caps2 = st2.full_state()["model_capabilities"]
        assert key in caps2 and caps2[key]["values"] == [
            "low", "medium", "high", "xhigh"], caps2

        # 厂商下一次列表不再回报档位：缓存被覆盖为不支持，state 同步收敛
        results = [{"id": "m-rich", "context_window": 128000}]
        httpx.get = fake_get
        try:
            r2 = st2.fetch_models({})
        finally:
            httpx.get = orig_get
        assert r2["ok"], r2
        assert st2.full_state()["model_capabilities"][key]["supported"] is False

        # Anthropic provider 同样只在厂商回报时支持，并映射 thinking 预算
        results = [{"id": "claude-rich",
                    "supported_reasoning_levels": [{"effort": "low"},
                                                   {"effort": "max"}]}]
        httpx.get = fake_get
        try:
            anth_models = list_models(
                "anthropic", "http://localhost:9/v1", "k")
        finally:
            httpx.get = orig_get
        anth_by_id = {m["id"]: m for m in anth_models}
        anth_cap = anth_by_id["claude-rich"]["tier"]
        assert anth_cap["supported"] is True, anth_cap
        assert anth_cap["param"] == "thinking.budget_tokens"
        assert anth_cap["needs_thinking"] is True
        assert anth_cap["values"] == ["low", "max"]
        assert anth_models == [{"id": "claude-rich", "context_window": None,
                                "max_output_tokens": None, "tier": anth_cap}]
        print("ok: Anthropic /models 同样按厂商回报生成 thinking 档位能力")
        print("ok: fetch_models 动态档位缓存 / 落盘复用 / state 配置过滤 / 列表更新收敛")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_configured_caps_scope() -> None:
    """全局 / 审查 / 预设 / 项目 / 项目审查 / 成员 的生效模型都能从缓存取回能力。"""
    from orcsy.runtime.scheduler import Scheduler
    from orcsy.web import AppState

    tmp = Path(tempfile.mkdtemp(prefix="orcsy-tier-scope-"))
    try:
        proj = tmp / "proj"
        proj.mkdir()
        cfg_file = tmp / "config.yaml"
        cfg_file.write_text(
            "llm:\n"
            "  provider: openai\n"
            "  api_key: sk-test\n"
            "  base_url: http://localhost:9/v1\n"
            "  model: m-global\n"
            "  reasoning_effort: high\n"
            "review:\n"
            "  enabled: true\n"
            "  llm:\n"
            "    provider: openai\n"
            "    base_url: http://localhost:9/v1\n"
            "    model: m-review\n"
            "    reasoning_effort: low\n"
            "agent_profiles:\n"
            "  fast:\n"
            "    name: Fast\n"
            "    role: custom\n"
            "    llm:\n"
            "      model: m-prof\n"
            "      reasoning_effort: medium\n"
            "projects:\n"
            "  - name: p\n"
            f"    path: {proj.as_posix()}\n"
            "    llm:\n"
            "      model: m-proj\n"
            "      reasoning_effort: max\n"
            "    review_llm:\n"
            "      model: m-proj-review\n"
            "      reasoning_effort: high\n"
            "    team:\n"
            "      enabled: true\n"
            "      members:\n"
            "        - id: backend\n"
            "          profile: fast\n"
            "          llm:\n"
            "            model: m-member\n"
            "            reasoning_effort: minimal\n"
            "        - id: qa\n"
            "          profile: fast\n",
            encoding="utf-8",
        )
        cfg = load_config(cfg_file, require_api_key=False)
        st = AppState(cfg, Scheduler(cfg), log_path=str(tmp / "orcsy.log"))
        assert st.config.llm.reasoning_effort == "high"
        assert st.config.review.llm.reasoning_effort == "low"
        assert st.config.agent_profiles["fast"].llm["reasoning_effort"] == "medium"
        assert st.config.projects[0].llm["reasoning_effort"] == "max"
        assert st.config.projects[0].review_llm["reasoning_effort"] == "high"
        assert st.config.projects[0].team.members[0].llm["reasoning_effort"] == "minimal"

        models = ("m-global", "m-review", "m-prof", "m-proj", "m-proj-review",
                  "m-member")
        base = "http://localhost:9/v1"
        cap = {"supported": True, "param": "reasoning_effort",
               "values": ["low", "high"], "needs_thinking": False,
               "source": "vendor"}
        for mid in models:
            st._model_caps[capability_key("openai", base, mid)] = dict(cap)
        st._model_caps[capability_key("openai", base, "unused-model")] = dict(cap)

        got = st._configured_model_caps()
        for mid in models:
            assert capability_key("openai", base, mid) in got, mid
        assert capability_key("openai", base, "unused-model") not in got

        # 审查模型在 config/review_cfg 中暴露档位（默认保留）
        full = st.full_state()
        assert full["llm"]["reasoning_effort"] == "high"
        assert full["review_cfg"]["reasoning_effort"] == "low"
        print("ok: 全局/审查/预设/项目/成员生效模型的能力范围解析")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_roundtrip_and_settings() -> None:
    y = _llm_to_yaml(LLMConfig(api_key="k", reasoning_effort="xhigh"))
    assert y["reasoning_effort"] == "xhigh"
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
            "  reasoning_effort: xhigh\n",
            encoding="utf-8",
        )
        from orcsy.runtime.scheduler import Scheduler
        from orcsy.web import AppState

        cfg = load_config(cfg_file, require_api_key=False)
        assert cfg.llm.reasoning_effort == "xhigh"
        save_config(cfg)
        assert load_config(cfg_file, require_api_key=False).llm.reasoning_effort == "xhigh"

        # Web save_settings：合法档位落盘并随 /api/state 暴露；非法档位拒绝且不半写
        state = AppState(cfg, Scheduler(cfg), log_path=str(tmp / "orcsy.log"))
        res = state.save_settings({"llm": {
            "provider": "openai", "model": "gpt-5", "base_url": "http://test/v1",
            "temperature": 0.2, "max_tokens": 4096, "max_context_tokens": 131072,
            "enable_thinking": False, "reasoning_effort": "max",
            "timeout_seconds": 120, "retry_count": 5, "retry_cooldown_seconds": 0,
            "extra_body": {}, "tool_protocol": "native",
        }})
        assert res.get("ok") is True, res
        assert state.config.llm.reasoning_effort == "max"
        assert state.full_state()["llm"]["reasoning_effort"] == "max"
        invalid_llm = {
            "provider": "openai", "model": "gpt-5", "base_url": "http://test/v1",
            "temperature": 0.2, "max_tokens": 4096, "max_context_tokens": 131072,
            "enable_thinking": False, "reasoning_effort": "buggy level",
            "timeout_seconds": 120, "retry_count": 5, "retry_cooldown_seconds": 0,
            "extra_body": {}, "tool_protocol": "native",
        }
        try:
            state.save_settings({"llm": invalid_llm})
            raise AssertionError("非法档位应被 save_settings 拒绝")
        except ValueError as e:
            assert "reasoning_effort" in str(e), e
        assert state.config.llm.reasoning_effort == "max"

        # 审查模型档位：保存/暴露；后续只改其它项不重置档位
        res = state.save_settings({"review": {
            "enabled": True,
            "llm": {"provider": "openai", "model": "any-vendor-model",
                    "base_url": "http://test/v1",
                    "reasoning_effort": "xhigh", "enable_thinking": False},
            "max_turns": 10,
        }})
        assert res.get("ok") is True, res
        assert state.config.review.llm.reasoning_effort == "xhigh"
        full = state.full_state()["review_cfg"]
        assert full["reasoning_effort"] == "xhigh"
        assert full["enable_thinking"] is False

        res = state.save_settings({"review": {
            "enabled": True,
            "llm": {"provider": "openai", "model": "any-vendor-model",
                    "base_url": "http://test/v1"},
            "max_turns": 12,
        }})
        assert res.get("ok") is True, res
        assert state.config.review.llm.reasoning_effort == "xhigh"
        assert state.config.review.llm.enable_thinking is False
        print("ok: 配置/审查保存往返 + full_state 暴露 + 非法值拒绝")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_override_roundtrip() -> None:
    """项目 / 角色预设 / 小组成员的 reasoning_effort 能读入、继承并写回。"""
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
            "      reasoning_effort: xhigh\n"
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
        assert proj_cfg.llm["reasoning_effort"] == "xhigh"
        member = proj_cfg.team.members[0]
        assert member.llm["reasoning_effort"] == "medium"

        # 继承链：全局 high → 项目 xhigh → 预设 low → 成员 medium；清空覆盖后回到上级
        eff_proj = resolve_llm(cfg.llm, proj_cfg.llm)
        eff_prof = resolve_llm(eff_proj, cfg.agent_profiles["fast"].llm)
        eff_member = resolve_llm(eff_prof, member.llm)
        assert eff_proj.reasoning_effort == "xhigh"
        assert eff_prof.reasoning_effort == "low"
        assert eff_member.reasoning_effort == "medium"
        assert resolve_llm(eff_prof, {"model": "x"}).reasoning_effort == "low"

        save_config(cfg)
        cfg2 = load_config(cfg_file, require_api_key=False)
        assert cfg2.llm.reasoning_effort == "high"
        assert cfg2.projects[0].llm["reasoning_effort"] == "xhigh"
        assert cfg2.agent_profiles["fast"].llm["reasoning_effort"] == "low"
        assert cfg2.projects[0].team.members[0].llm["reasoning_effort"] == "medium"
        print("ok: 项目/角色预设/小组成员档位继承链与存盘往返")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    check_metadata_and_validation()
    check_payloads()
    check_list_models_and_cache()
    check_configured_caps_scope()
    check_roundtrip_and_settings()
    check_override_roundtrip()
    print("\n模型档位（reasoning_effort）测试全部通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
