"""看板设置保存服务（从 orcsy/web.AppState.save_settings 逐字拆分，阶段 3.5）。

职责：全局配置的分块保存与校验——llm/scheduler/web/logging/update/tools/
notify/masking/commands/env/mirrors/permissions/review/subagent/local_debug/git/
agent_profiles 各节的校验规则、api_key 三态语义、模型上限钳制与互斥复检，
以及保存后的 reload_config → _apply_config → _save_config 热重载编排。

绞杀者第一刀：函数体逐字搬移（`self.` → `state.`），显式接收 AppState；
后续再评估收窄为「配置变更事务」式窄接口。校验错误顺序与消息文本与
拆分前逐字一致。日志沿用 `orcsy.web` 流。
"""

from __future__ import annotations

import ipaddress
from pathlib import Path
from typing import TYPE_CHECKING

from orcsy.config import (
    LLMConfig,
    SchedulerConfig,
    WebConfig,
    iter_project_review_conflicts,
    validate_web_security,
)
from orcsy.runtime.logging_setup import get_logger
from orcsy.runtime.model_tiers import normalize_reasoning_effort
from orcsy.security.auth import hash_new_password, is_password_hashed, verify_password
from orcsy.security.secret_store import (
    LLM_SECRET_REF,
    get_secret_store,
)

if TYPE_CHECKING:
    from orcsy.web import AppState

from orcsy.web.settings_service.misc_sections import apply_misc_sections
from orcsy.web.settings_service.profile_sections import apply_profile_sections
from orcsy.web.settings_service.review_section import apply_review_section
from orcsy.web.settings_service.runtime_sections import apply_runtime_sections

log = get_logger("web")


def save_settings(state: AppState, data: dict) -> dict:
    sched = data.get("scheduler") or {}
    web = data.get("web") or {}

    # 分块保存：只带 scheduler/web/logging 的请求不校验/覆盖 llm
    llm = data.get("llm") or {}
    save_llm = "llm" in data
    # 模型上限钳制提示（save_llm 分支填充；分块保存时保持为空）
    clamped: list[str] = []
    provider = str(llm.get("provider", state.config.llm.provider)).strip().lower()
    if save_llm and provider not in ("openai", "anthropic"):
        raise ValueError(f"provider 不合法：{provider}（openai / anthropic）")
    model = str(llm.get("model", "")).strip()
    if save_llm and not model:
        raise ValueError("model 不能为空")
    base_url = str(llm.get("base_url", "")).strip()
    if save_llm and not base_url.startswith(("http://", "https://")):
        raise ValueError("base_url 必须以 http(s):// 开头")
    interval = int(sched.get("interval_seconds") or state.config.scheduler.interval_seconds)
    if not (30 <= interval <= 86400):
        raise ValueError("扫描间隔应为 30~86400 秒")
    parallel = int(sched.get("max_parallel_agents") or state.config.scheduler.max_parallel_agents)
    if not (1 <= parallel <= 16):
        raise ValueError("并行 Agent 数应为 1~16")
    port = int(web.get("port") or state.config.web.port)
    if not (1 <= port <= 65535):
        raise ValueError("端口应为 1~65535")

    max_tokens = int(llm.get("max_tokens") or state.config.llm.max_tokens or 8192)
    max_context = int(llm.get("max_context_tokens")
                      or state.config.llm.max_context_tokens or 131072)
    if save_llm:
        # 输出/上下文上限优先跟随模型上报规格（看板拉取模型列表时缓存在
        # _model_meta）：超出自动钳到模型值——模型服务端的限制才是真上限，
        # 写死的 20 万/200 万只是没拉过模型列表时的兜底
        spec = state._model_meta.get(model) or {}
        out_cap = spec.get("max_output_tokens")
        ctx_cap = spec.get("context_window")
        if isinstance(out_cap, int) and out_cap > 0 and max_tokens > out_cap:
            max_tokens = out_cap
            clamped.append(f"max_tokens 已按模型上限调整为 {out_cap}")
        if isinstance(ctx_cap, int) and ctx_cap > 0 and max_context > ctx_cap:
            max_context = ctx_cap
            clamped.append(f"上下文窗口已按模型上限调整为 {ctx_cap}")
        tokens_cap = out_cap if isinstance(out_cap, int) and out_cap > 0 else 200000
        if not (256 <= max_tokens <= tokens_cap):
            raise ValueError(f"最大输出 max_tokens 应为 256~{tokens_cap}")
        ctx_cap_eff = ctx_cap if isinstance(ctx_cap, int) and ctx_cap > 0 else 2_000_000
        if not (4096 <= max_context <= ctx_cap_eff):
            raise ValueError(f"上下文窗口 max_context_tokens 应为 4096~{ctx_cap_eff}")
        # 超时 ≤0（如 -1）归一为 -1 = 不超时（挂起靠「强制停止」打断）；
        # 不能用 `or` 兜底——0 是显式意图该归一，而不是被当成「未填」回退 300
        raw_ts = llm.get("timeout_seconds")
        ts = 300 if raw_ts is None else int(raw_ts)
        if ts <= 0:
            ts = -1
        # api_key 三态（H2 脱敏的配套）：键缺失=保持原值（看板不再回显明文，
        # 未输入新密钥时前端不带该键——若按旧的「缺失=清空」语义，改任意
        # 设置保存一次就会把已配好的密钥抹掉）；空字符串=清除；非空=换新密钥
        api_key = state.config.llm.api_key
        api_key_ref = state.config.llm.api_key_ref
        if "api_key" in llm:
            api_key = str(llm.get("api_key") or "").strip()
            store = get_secret_store()
            if api_key and store is not None:
                store.set(LLM_SECRET_REF, api_key)
                api_key_ref = LLM_SECRET_REF
            elif not api_key:
                api_key_ref = ""
                if store is not None:
                    store.delete(LLM_SECRET_REF)
            else:
                # SecretStore 未初始化（嵌入式/测试）：退回旧明文语义，避免
                # 新 Key 因旧 ref 被 _llm_to_yaml 丢掉。
                api_key_ref = ""
        # extra_body 三态：键缺失=保持原值；必须是对象（前端 textarea 解析为
        # JSON 对象后上报，非法 JSON 在前端就拦截）
        raw_extra = llm.get("extra_body")
        if raw_extra is None:
            extra_body = dict(state.config.llm.extra_body)
        elif isinstance(raw_extra, dict):
            extra_body = dict(raw_extra)
        else:
            raise ValueError("llm.extra_body 必须是 JSON 对象（键值对）。")
        protocol = str(llm.get("tool_protocol")
                       or state.config.llm.tool_protocol)
        if protocol not in ("native", "text"):
            raise ValueError(f"llm.tool_protocol 只能是 native 或 text（当前：{protocol}）。")
        reasoning_effort = normalize_reasoning_effort(
            llm.get("reasoning_effort", state.config.llm.reasoning_effort))
        try:
            retry_count = int(llm.get("retry_count", state.config.llm.retry_count))
            retry_cooldown = int(llm.get("retry_cooldown_seconds",
                                         state.config.llm.retry_cooldown_seconds))
        except (TypeError, ValueError) as e:
            raise ValueError(f"重试次数/冷却时间必须是整数：{e}") from e
        if not 0 <= retry_count <= 19:
            raise ValueError("llm.retry_count 应为 0~19（0 = 不重试）")
        if not 0 <= retry_cooldown <= 3600:
            raise ValueError("llm.retry_cooldown_seconds 应为 0~3600 秒（0 = 内置退避）")
        from orcsy.llm import configure_runtime_timeout
        configure_runtime_timeout(ts)
        new_llm = LLMConfig(
            provider=provider,
            api_key=api_key, api_key_ref=api_key_ref,
            base_url=base_url, model=model,
            temperature=float(llm.get("temperature", 0.2)),
            max_tokens=max_tokens,
            max_context_tokens=max_context,
            enable_thinking=bool(llm.get("enable_thinking",
                                         state.config.llm.enable_thinking)),
            reasoning_effort=reasoning_effort,
            timeout_seconds=ts,
            retry_count=retry_count,
            retry_cooldown_seconds=retry_cooldown,
            extra_body=extra_body,
            tool_protocol=protocol,  # type: ignore[arg-type]
        )
        # 全局任务模型变更也可能撞名审查模型（项目/成员经继承链生效）：
        # 与 review 节同口径全项目复检，失败不替换现值（防半写）
        for p in state.config.projects:
            conflicts = iter_project_review_conflicts(
                new_llm, state.config.review, state.config.agent_profiles,
                state.config.tools, p)
            if conflicts:
                raise ValueError("\n".join(conflicts))
        state.config.llm = new_llm
    state.config.scheduler = SchedulerConfig(
        interval_seconds=interval, max_parallel_agents=parallel,
        run_once=state.config.scheduler.run_once,
    )
    # host/port 变更需重启生效，其余立即生效
    # auth_password 三态：键缺失=保持原值；空字符串=清除（关闭鉴权）；非空=设置新密码（密文存储）
    auth_password = state.config.web.auth_password
    pwd_cleared = False  # 本次请求是否主动清空了密码（关鉴权）
    if "auth_password" in web:
        new_pwd = str(web.get("auth_password") or "").strip()
        if not new_pwd:
            if auth_password:
                auth_password = ""
                pwd_cleared = True
                state._invalidate_sessions()
        elif not auth_password or not verify_password(new_pwd, auth_password):
            # 原本无密码：任何非空新值都是「首次设置」——verify_password 对空密文
            # 恒真（免密语义），不能当作「与现值一致」而跳过，否则首次设密码
            # 静默不生效（「一键开放手机访问」与设置页首次设密码都会踩中）
            auth_password = hash_new_password(new_pwd)
            state._invalidate_sessions()  # 密码变更后旧会话全部作废
    elif auth_password and not is_password_hashed(auth_password):
        auth_password = hash_new_password(auth_password)

    # api_keys 三态：键缺失=保持原值；显式提供=按新值更新（列表或逗号分隔串）；留空=清空
    api_keys = list(state.config.web.api_keys)
    if "api_keys" in web:
        raw_keys = web.get("api_keys")
        if isinstance(raw_keys, list):
            api_keys = [str(k).strip() for k in raw_keys if str(k).strip()]
        elif isinstance(raw_keys, str):
            api_keys = [k.strip() for k in raw_keys.split(",") if k.strip()]
        elif raw_keys is None:
            api_keys = []

    cors_origins = list(state.config.web.cors_origins)
    if "cors_origins" in web:
        raw_cors = web.get("cors_origins")
        if isinstance(raw_cors, list):
            cors_origins = [str(o).strip() for o in raw_cors if str(o).strip()] or ["*"]
        elif isinstance(raw_cors, str):
            cors_origins = [o.strip() for o in raw_cors.split(",") if o.strip()] or ["*"]

    # trusted_proxies 三态：键缺失=保持原值；列表/逗号分隔串=更新；null=清空（不采信转发头）
    trusted_proxies = list(state.config.web.trusted_proxies)
    if "trusted_proxies" in web:
        raw_tp = web.get("trusted_proxies")
        if isinstance(raw_tp, list):
            trusted_proxies = [str(x).strip() for x in raw_tp if str(x).strip()]
        elif isinstance(raw_tp, str):
            trusted_proxies = [x.strip() for x in raw_tp.split(",") if x.strip()]
        elif raw_tp is None:
            trusted_proxies = []

    # public_url 三态：键缺失=保持原值；空串=清除；非空=更新
    public_url = state.config.web.public_url
    if "public_url" in web:
        public_url = str(web.get("public_url") or "").strip()

    cfg_host = str(web.get("host") or state.config.web.host)
    # 用户主动清除页面密码（关鉴权）时自动关掉手机远程连接：非回环绑定
    # （0.0.0.0 / 局域网 IP）下看板暴露在无鉴权状态，等同把机器交给同网段
    # 任何人。有 api_keys 兜底（仍受 API Key 鉴权）时保留远程绑定；无凭据
    # 则把 host 收回本机回环，并在返回消息里明确告知用户。
    host_reset_note = ""
    h = cfg_host.strip().lower()
    try:
        _is_loopback = h == "localhost" or ipaddress.ip_address(h).is_loopback
    except ValueError:
        _is_loopback = False  # 解析不了的主机名按非回环从严处理
    if pwd_cleared and not auth_password and not api_keys and not _is_loopback:
        host_reset_note = f"（已关闭手机远程连接：host 由 {h} 收回 127.0.0.1）"
        cfg_host = "127.0.0.1"
    # 非回环绑定必须带登录密码或 API Key（M1）：host 与密码都已定案后校验，
    # 不合规抛 ValueError → 400 透传看板，配置不落盘
    validate_web_security(cfg_host, auth_password, context="看板保存的 web 配置", api_keys=api_keys)
    state.config.web = WebConfig(
        host=cfg_host,
        port=port,
        open_browser=bool(web.get("open_browser", state.config.web.open_browser)),
        auth_password=auth_password,
        api_keys=api_keys,
        cors_origins=cors_origins,
        trusted_proxies=trusted_proxies,
        public_url=public_url,
    )

    apply_runtime_sections(state, data)
    apply_review_section(state, data)
    apply_misc_sections(state, data)
    apply_profile_sections(state, data)

    state.scheduler.reload_config(state.config)
    state._apply_config(state.config)
    state._save_config(state.config)

    # 新保留天数立即生效：顺手做一次归档/清理
    if "logging" in data:
        from orcsy.runtime.logging_setup import rotate_and_cleanup

        log_path = (Path(state.log_path) if state.log_path
                    else Path(state.config.logging.file))
        try:
            msg = rotate_and_cleanup(log_path,
                                     state.config.logging.retention_days,
                                     state.config.logging.max_total_mb)
            if msg:
                log.info("日志维护：%s", msg)
        except OSError as e:
            log.warning("日志归档/清理失败：%s", e)

    log.info("Web 保存配置：model=%s interval=%ss", state.config.llm.model, interval)
    note = f"（{'；'.join(clamped)}）" if clamped else ""
    return {"ok": True,
            "message": f"配置已保存并生效（看板 host/port 变更下次启动生效）{host_reset_note}{note}"}


def list_settings_profiles() -> dict:
    """GET /api/settings/profiles：3 档预设元信息与开关差异。"""
    from orcsy.config.profiles import profiles_payload
    return {"ok": True, **profiles_payload()}


def apply_settings_profile(state: AppState, profile_name: str, *,
                           actor: str = "unknown", ip: str = "") -> dict:
    """POST /api/settings/apply-profile：应用场景预设、热重载并写审计日志。

    预设不改写用户已填写的 llm 凭据（含 api_key_ref）与 projects 列表；
    保存仍走标准 save_config 字段，不新增配置版本。
    """
    from orcsy.config.profiles import apply_profile, describe_profile

    spec = describe_profile(profile_name)  # 非法预设名 → ValueError
    name = spec["name"]
    new_cfg = apply_profile(state.config, name)
    state.scheduler.reload_config(new_cfg)
    state._apply_config(new_cfg)
    state._save_config(new_cfg)
    detail = {"profile": name, "enabled": spec["enabled"], "disabled": spec["disabled"]}
    try:
        from orcsy.runtime.audit import get_audit_log
        get_audit_log().record(
            "settings.apply_profile", actor=actor or "unknown", ip=ip,
            target=name, detail=detail)
    except Exception:  # noqa: BLE001 — 审计失败不影响预设应用
        log.warning("审计写入失败（忽略）：settings.apply_profile", exc_info=True)
    log.info("Web 应用配置预设：%s", name)
    return {"ok": True, "profile": name, "applied": detail,
            "message": f"已应用配置预设「{spec['title']}」"}


__all__ = [
    "apply_settings_profile",
    "list_settings_profiles",
    "save_settings",
]
