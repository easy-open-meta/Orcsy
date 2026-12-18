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
from typing import TYPE_CHECKING, Any

from . import masking, notify
from .auth import hash_new_password, is_password_hashed, verify_password
from .concurrency import configure_limiter
from .model_tiers import normalize_reasoning_effort
from .secret_store import (ALERT_SMTP_SECRET_REF, ALERT_WEBHOOK_SECRET_REF,
                           LLM_SECRET_REF, REVIEW_SECRET_REF,
                           get_secret_store, make_ref, prepare_llm_mapping)
from .config import (
    LOCAL_DEBUG_BROWSERS,
    _coerce_llm as _coerce_llm_cfg,
    BudgetConfig,
    CommandsConfig,
    EgressConfig,
    EnvConfig,
    GitConfig,
    LLMConfig,
    LocalDebugConfig,
    MaskingConfig,
    MirrorsConfig,
    NotifyConfig,
    PermissionsConfig,
    ResilienceConfig,
    ReviewConfig,
    SchedulerConfig,
    SubagentConfig,
    ToolsConfig,
    UpdateConfig,
    WebConfig,
    iter_project_review_conflicts,
    parse_alerts_config,
    validate_agent_profiles,
    validate_allowed_hosts,
    validate_commands_map,
    validate_code_graph,
    validate_lsp,
    validate_env_vars,
    validate_exec_sandbox,
    validate_harnesses,
    validate_transactional_sandbox,
    validate_masking_patterns,
    validate_mirrors,
    validate_operation_policy,
    validate_permission_mode,
    validate_replan,
    validate_tools_map,
    validate_web_security,
)
from .config import (
    ApprovalProviderConfig,
    ArchiveConfig,
    BackupConfig,
    _parse_storage_target,
    parse_approval_providers,
    parse_approvers,
    parse_risk_approval_config,
    parse_task_approval_config,
    parse_task_comments_config,
    resolve_storage_target,
)
from .egress import validate_extra_hosts
from .logging_setup import get_logger

if TYPE_CHECKING:
    from .web import AppState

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
        from .llm import configure_runtime_timeout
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
    # 日志保留天数：0 表示关闭自动归档与清理；体积上限同理（0 = 不限制）。
    # 都不能用 `or` 兜底——0 是显式关闭意图，不是「未填」
    # 日志级别/文件路径：level 立即生效（调整 console handler 级别，文件日志
    # 恒记 DEBUG 不受影响）；file 路径保存后热切换文件 handler，不再等重启。
    log_cfg = data.get("logging") or {}
    if "logging" in data:
        rd = int(log_cfg.get("retention_days", state.config.logging.retention_days))
        if not (0 <= rd <= 365):
            raise ValueError("日志保留天数应为 0~365（0 表示关闭自动归档清理）")
        state.config.logging.retention_days = rd
        raw_mb = log_cfg.get("max_total_mb")
        mb = (state.config.logging.max_total_mb if raw_mb is None
              else int(raw_mb))
        if not (0 <= mb <= 100000):
            raise ValueError("日志总占用上限应为 0~100000 MB（0 表示不限制）")
        state.config.logging.max_total_mb = mb
        raw_level = str(log_cfg.get("level", state.config.logging.level) or "").strip().upper()
        if raw_level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            raise ValueError("日志级别应为 DEBUG / INFO / WARNING / ERROR / CRITICAL")
        if raw_level != state.config.logging.level:
            state.config.logging.level = raw_level
            # 立即生效：只调 console 输出级别（file handler 恒 DEBUG，不动）
            import logging as _logging
            for h in _logging.getLogger("orcsy").handlers:
                if isinstance(h, _logging.StreamHandler) and not isinstance(
                        h, _logging.FileHandler):
                    h.setLevel(getattr(_logging, raw_level, _logging.INFO))
        raw_file = log_cfg.get("file")
        if raw_file is not None:
            new_file = str(raw_file).strip()
            if new_file:
                state.config.logging.file = new_file
                # 仅在显式修改文件路径时热切换；无关的 logging 保存（如只改
                # 保留天数）不碰 handler，避免测试/运行中无谓地打开新文件。
                try:
                    from .logging_setup import anchored_log_path, reconfigure_log_file
                    note = reconfigure_log_file(str(anchored_log_path(state.config)))
                    if note:
                        log.info(note)
                except Exception as e:  # noqa: BLE001 — 日志切换是旁路
                    log.warning("日志文件热切换失败（保留原文件）：%s", e)

    # 运行台账（V1-R1）：分块保存；改目录触发后台迁移（迁移中拒绝修改）
    if "runlog" in data:
        rl = data.get("runlog") or {}
        if not isinstance(rl, dict):
            raise ValueError("runlog 必须是键值对字典")
        from .runlog import get_run_store

        store = get_run_store()
        if store.is_migrating():
            raise ValueError("运行台账正在迁移，请等待完成后再修改设置")
        enabled = bool(rl.get("enabled", state.config.runlog.enabled))
        rd = int(rl.get("retention_days", state.config.runlog.retention_days))
        if not (0 <= rd <= 3650):
            raise ValueError("运行台账保留天数应为 0~3650（0 表示不按时间清理）")
        raw_mb = rl.get("max_total_mb")
        mb = (state.config.runlog.max_total_mb if raw_mb is None
              else int(raw_mb))
        if not (0 <= mb <= 100000):
            raise ValueError("运行台账总占用上限应为 0~100000 MB（0 表示不限制）")
        # 目录：留空 = 默认（配置文件同级 runs/）；非空必须是绝对路径。
        # 允许路径不存在（首次保存时自动创建）；已存在但不是目录则拒绝。
        new_dir = state.config.runlog.dir
        dir_explicit = state.config.runlog.dir_explicit
        if "dir" in rl:
            dir_explicit = True
            raw_dir = str(rl.get("dir") or "").strip()
            if raw_dir:
                if any(ch in raw_dir for ch in ("\r", "\n", "\x00")):
                    raise ValueError("运行台账目录不能包含换行或空字符")
                p = Path(raw_dir).expanduser()
                if not p.is_absolute():
                    raise ValueError("运行台账目录必须是绝对路径（或留空使用默认目录）")
                if p.exists() and not p.is_dir():
                    raise ValueError(f"运行台账目录已存在但不是文件夹：{p}")
                try:
                    current = store.root.resolve()
                    target = p.resolve()
                    if target != current and (target.is_relative_to(current)
                                              or current.is_relative_to(target)):
                        raise ValueError("新旧运行台账目录不能互相包含（会递归迁移）")
                except OSError:
                    pass
                for proj in state.config.projects:
                    try:
                        pj = Path(proj.path).resolve()
                    except OSError:
                        continue
                    if p.resolve() == pj or pj in p.resolve().parents:
                        raise ValueError(
                            f"运行台账目录不能位于受管项目内：{proj.name}")
                new_dir = str(p)
            else:
                new_dir = ""
        state.config.runlog.enabled = enabled
        state.config.runlog.retention_days = rd
        state.config.runlog.max_total_mb = mb
        state.config.runlog.dir = new_dir
        state.config.runlog.dir_explicit = dir_explicit

    # 预算硬闸：分块保存；0 表示不限制
    if "budget" in data:
        b = data.get("budget") or {}
        if not isinstance(b, dict):
            raise ValueError("budget 必须是键值对字典")
        try:
            max_task = int(b.get("max_tokens_per_task",
                                 state.config.budget.max_tokens_per_task) or 0)
            max_day = int(b.get("max_tokens_per_project_per_day",
                                state.config.budget.max_tokens_per_project_per_day) or 0)
            max_cost = float(b.get("max_cost_per_task_cny",
                                   state.config.budget.max_cost_per_task_cny) or 0)
            # 汇率只对「未填写」沿用原值：显式填 0 必须报错，不能被 `or` 吞成缺省
            raw_rate = b.get("usd_to_cny", state.config.budget.usd_to_cny)
            usd_rate = float(7.2 if raw_rate is None else raw_rate)
            rate_source = str(b.get("usd_to_cny_source",
                                    state.config.budget.usd_to_cny_source) or "auto"
                              ).strip().lower()
            if rate_source not in ("auto", "manual"):
                raise ValueError("汇率来源只能是 auto 或 manual")
        except (TypeError, ValueError) as e:
            raise ValueError(f"预算限额必须是数字：{e}") from e
        if not (0 <= max_task <= 1_000_000_000):
            raise ValueError("单任务 token 上限应为 0~1000000000")
        if not (0 <= max_day <= 10_000_000_000):
            raise ValueError("项目当日 token 上限应为 0~10000000000")
        if not (0 <= max_cost <= 1_000_000_000):
            raise ValueError("单任务成本上限应为 0~1000000000 元")
        if not (0.01 <= usd_rate <= 100_000):
            raise ValueError("美元→人民币汇率应为 0.01~100000")
        prices = state.config.budget.prices
        if "prices" in b:
            # 单价表可视化维护：严格校验——模型名非空、价格非负数字；
            # 非法值报错而不是静默丢弃（旧实现在非 dict 时静默保持原值，
            # 用户会以为保存成功但单价没生效）
            p_raw = b.get("prices")
            if not isinstance(p_raw, dict):
                raise ValueError("单价表必须是「模型名 → {prompt, completion}」字典")
            parsed_prices: dict[str, dict[str, Any]] = {}
            for p_name, p_val in p_raw.items():
                model = str(p_name or "").strip()
                if not model:
                    raise ValueError("单价表存在空模型名")
                if not isinstance(p_val, dict):
                    raise ValueError(
                        f"单价表 {model} 必须是 {{prompt, completion}} 字典")
                try:
                    pp = float(p_val.get("prompt", 0) or 0)
                    pc = float(p_val.get("completion", 0) or 0)
                    # 缓存单价必须保留：此前保存时被丢弃，看板一保存就回落成输入价
                    pcache = float(p_val.get("cache", pp) or 0)
                except (TypeError, ValueError) as e:
                    raise ValueError(f"单价表 {model} 的价格必须是数字：{e}") from e
                if not (0 <= pp <= 1_000_000 and 0 <= pc <= 1_000_000
                        and 0 <= pcache <= 1_000_000):
                    raise ValueError(
                        f"单价表 {model} 的价格应为 0~1000000 /百万 tokens")
                currency = str(p_val.get("currency") or "cny").strip().lower()
                if currency not in ("cny", "usd"):
                    raise ValueError(f"单价表 {model} 的币种只能是 cny 或 usd")
                entry: dict[str, Any] = {"prompt": pp, "completion": pc, "cache": pcache}
                if currency == "usd":
                    entry["currency"] = "usd"
                parsed_prices[model] = entry
            prices = parsed_prices
        state.config.budget = BudgetConfig(
            enabled=bool(b.get("enabled", state.config.budget.enabled)),
            max_tokens_per_task=max_task,
            max_tokens_per_project_per_day=max_day,
            max_cost_per_task_cny=max_cost,
            usd_to_cny=usd_rate,
            usd_to_cny_source=rate_source,
            prices=prices,
        )

    # 熔断停机（V1-R4）：分块保存；触发后项目暂停，默认人工恢复
    if "resilience" in data:
        r = data.get("resilience") or {}
        if not isinstance(r, dict):
            raise ValueError("resilience 必须是键值对字典")
        try:
            consec = int(r.get("max_consecutive_failures",
                               state.config.resilience.max_consecutive_failures) or 0)
            window = int(r.get("window_minutes",
                               state.config.resilience.window_minutes) or 0)
            rate = float(r.get("max_failure_rate",
                               state.config.resilience.max_failure_rate) or 0)
            samples = int(r.get("min_samples",
                                state.config.resilience.min_samples) or 0)
        except (TypeError, ValueError) as e:
            raise ValueError(f"熔断阈值必须是数字：{e}") from e
        if not (0 <= consec <= 100):
            raise ValueError("连续失败阈值应为 0~100（0 = 不按此规则）")
        if not (1 <= window <= 1440):
            raise ValueError("失败率统计窗口应为 1~1440 分钟")
        if not (0 <= rate <= 1):
            raise ValueError("失败率阈值应为 0~1（0 = 不按此规则）")
        if not (1 <= samples <= 1000):
            raise ValueError("最小样本数应为 1~1000")
        state.config.resilience = ResilienceConfig(
            enabled=bool(r.get("enabled", state.config.resilience.enabled)),
            max_consecutive_failures=consec,
            window_minutes=window,
            max_failure_rate=rate,
            min_samples=samples,
            auto_resume=bool(r.get("auto_resume",
                                   state.config.resilience.auto_resume)),
        )

    # 统一出口白名单（V1-R6）：分块保存；extra_hosts 只收主机名（可带端口）
    if "egress" in data:
        eg = data.get("egress") or {}
        if not isinstance(eg, dict):
            raise ValueError("egress 必须是键值对字典")
        mode = str(eg.get("mode", state.config.egress.mode) or "").strip().lower()
        if mode not in ("allowlist", "off"):
            raise ValueError("egress.mode 只能是 allowlist 或 off")
        extra = state.config.egress.extra_hosts
        if "extra_hosts" in eg:
            try:
                extra = validate_extra_hosts(eg.get("extra_hosts"),
                                             context="出网白名单 extra_hosts")
            except ValueError as e:
                raise ValueError(str(e)) from e
        state.config.egress = EgressConfig(
            mode=mode,
            extra_hosts=extra,
            audit=bool(eg.get("audit", state.config.egress.audit)),
        )

    # 软件更新源：分块保存，只带 update 的请求不触碰其它配置
    if "update" in data:
        upd = data.get("update") or {}
        repo = str(upd.get("repo") or "").strip()
        if repo and not repo.startswith(("http://", "https://")):
            raise ValueError("更新源仓库 URL 必须以 http(s):// 开头")
        channel = str(upd.get("channel", state.config.update.channel) or "latest").lower()
        if channel not in ("latest", "stable"):
            raise ValueError("update.channel 必须是 latest 或 stable")
        state.config.update = UpdateConfig(
            repo=repo,
            token=str(upd.get("token", state.config.update.token)),
            auto_check=bool(upd.get("auto_check", state.config.update.auto_check)),
            channel=channel,
        )

    # Agent 工具开关：分块保存，只带 tools 的请求生效；
    # 未知工具名/禁用 finish/非布尔值由 validate_tools_map 直接报错（400 透传看板）
    if "tools" in data:
        state.config.tools = ToolsConfig(
            enabled=validate_tools_map(data.get("tools"), context="tools"))

    # 任务结束提醒开关：分块保存，只带 notify 的请求不触碰其它配置
    if "notify" in data:
        not_cfg = data.get("notify") or {}
        state.config.notify = NotifyConfig(
            sound=bool(not_cfg.get("sound", state.config.notify.sound)),
            system=bool(not_cfg.get("system", state.config.notify.system)),
        )
        notify.configure(state.config.notify)

    # 外部告警（邮件 / Webhook）：分块保存；密码/签名密钥三态——
    # 缺键=保持、空串=清除、非空=写 SecretStore 并存 ref（无凭据库时回退明文）
    if "alerts" in data:
        al_raw = data.get("alerts") or {}
        if not isinstance(al_raw, dict):
            raise ValueError("alerts 配置必须是字典（键值对）。")
        al_raw = dict(al_raw)
        store = get_secret_store()
        for section, ref_value, plain_field, ref_field in (
                ("email", ALERT_SMTP_SECRET_REF, "password", "password_ref"),
                ("webhook", ALERT_WEBHOOK_SECRET_REF, "secret", "secret_ref")):
            sub = al_raw.get(section)
            if not isinstance(sub, dict):
                continue
            sub = dict(sub)
            if plain_field in sub:
                value = str(sub.get(plain_field) or "").strip()
                if value:
                    if store is not None:
                        store.set(ref_value, value)
                        sub[ref_field] = ref_value
                        sub[plain_field] = ""
                    else:
                        # SecretStore 未初始化（嵌入式/测试）：沿用明文语义
                        sub[ref_field] = ""
                        sub[plain_field] = value
                else:
                    sub[plain_field] = ""
                    sub[ref_field] = ""
                    if store is not None:
                        try:
                            store.delete(ref_value)
                        except Exception:  # noqa: BLE001 — 清除失败不阻断保存
                            pass
            al_raw[section] = sub
        state.config.alerts = parse_alerts_config(
            al_raw, current=state.config.alerts)

    # 任务审批门 / 评论区 @Agent：分块保存，缺省字段保持现值（非法值 400 透传看板）
    if "task_approval" in data:
        ta_raw = data.get("task_approval") or {}
        if not isinstance(ta_raw, dict):
            raise ValueError("task_approval 配置必须是字典（键值对）。")
        cur = state.config.task_approval
        state.config.task_approval = parse_task_approval_config({
            "enabled": ta_raw.get("enabled", cur.enabled),
            "timeout_minutes": ta_raw.get("timeout_minutes", cur.timeout_minutes),
            "timeout_action": ta_raw.get("timeout_action", cur.timeout_action),
        })
    if "task_comments" in data:
        tc_raw = data.get("task_comments") or {}
        if not isinstance(tc_raw, dict):
            raise ValueError("task_comments 配置必须是字典（键值对）。")
        cur = state.config.task_comments
        state.config.task_comments = parse_task_comments_config({
            "enabled": tc_raw.get("enabled", cur.enabled),
            "max_concurrent": tc_raw.get("max_concurrent", cur.max_concurrent),
            "max_per_task": tc_raw.get("max_per_task", cur.max_per_task),
            "max_per_task_daily": tc_raw.get("max_per_task_daily", cur.max_per_task_daily),
            "max_turns": tc_raw.get("max_turns", cur.max_turns),
        })

    # 数据脱敏：分块保存，只带 masking 的请求不触碰其它配置；自定义正则
    # 校验（条数/长度/可编译）400 透传看板
    if "masking" in data:
        m_cfg = data.get("masking") or {}
        state.config.masking = MaskingConfig(
            enabled=bool(m_cfg.get("enabled", state.config.masking.enabled)),
            enhanced_rules=bool(m_cfg.get("enhanced_rules",
                                          state.config.masking.enhanced_rules)),
            custom_patterns=validate_masking_patterns(
                m_cfg.get("custom_patterns",
                          state.config.masking.custom_patterns),
                context="masking.custom_patterns"),
        )
        masking.configure(state.config.masking)

    # 命令白名单开关：分块保存；键必须是默认白名单成员（400 透传看板）
    if "commands" in data:
        state.config.commands = CommandsConfig(
            enabled=validate_commands_map(data.get("commands"), context="commands"))

    # Agent 子进程环境变量（代理/国内镜像）：分块保存，键名与保留变量校验。
    # 兼容 {vars:{...}} 与平铺 {...} 两种前端/手写形态；path_autofix 键缺失
    # =保持原值（mirror_apply 等只带 vars 的保存不得静默重置开关），显式
    # 提供才更新——平铺形态键全部按环境变量处理，与 config.py 加载侧同规则
    if "env" in data:
        raw_env = data.get("env")
        if isinstance(raw_env, dict):
            env_map = raw_env.get("vars") if "vars" in raw_env else raw_env
        else:
            env_map = raw_env
        path_autofix = state.config.env.path_autofix
        if (isinstance(raw_env, dict) and "vars" in raw_env
                and "path_autofix" in raw_env):
            path_autofix = bool(raw_env.get("path_autofix"))
        state.config.env = EnvConfig(
            vars=validate_env_vars(env_map, context="env.vars"),
            path_autofix=path_autofix)

    # 镜像源管理：分块保存（整块替换语义）；类别/URL 校验 400 透传看板
    if "mirrors" in data:
        mirrors_clean = validate_mirrors(data.get("mirrors"), context="mirrors")
        state.config.mirrors = MirrorsConfig(
            custom=mirrors_clean["custom"], disabled=mirrors_clean["disabled"])

    # 访问权限：分块保存；模式枚举与超时范围校验（400 透传看板）
    if "permissions" in data:
        perm = data.get("permissions") or {}
        mode = validate_permission_mode(
            perm.get("mode", state.config.permissions.mode))
        # 不能用 `or` 兜底：0 是非法值该报错，而不是被当成「未填」回退现值
        raw_timeout = perm.get("timeout_minutes")
        if raw_timeout is None:
            timeout = state.config.permissions.timeout_minutes
        else:
            try:
                timeout = int(raw_timeout)
            except (TypeError, ValueError):
                raise ValueError("审批超时必须是整数（分钟）") from None
        if not (1 <= timeout <= 1440):
            raise ValueError("审批超时应为 1~1440 分钟")
        state.config.permissions = PermissionsConfig(mode=mode, timeout_minutes=timeout)

    # 操作级风险策略（SEC-02）：分块保存；非法风险档/决策/glob 返回 400
    if "operation_policy" in data:
        state.config.operation_policy = validate_operation_policy(
            data.get("operation_policy"))
    if "harnesses" in data:
        state.config.harnesses = validate_harnesses(data.get("harnesses"))
    if "transactional_sandbox" in data:
        state.config.transactional_sandbox = validate_transactional_sandbox(
            data.get("transactional_sandbox"))
    if "exec_sandbox" in data:
        state.config.exec_sandbox = validate_exec_sandbox(data.get("exec_sandbox"))
    if "code_graph" in data:
        state.config.code_graph = validate_code_graph(data.get("code_graph"))
    if "lsp" in data:
        state.config.lsp = validate_lsp(data.get("lsp"))
        from .lsp import configure_lsp
        configure_lsp(state.config.lsp)
    if "replan" in data:
        state.config.replan = validate_replan(data.get("replan"))

    # 任务审查（Review Agent）：分块保存；模型三态 api_key 同 llm 全局节；
    # 保存后全项目互斥复检（全局审查模型换了，可能与任何项目的任务模型撞名）。
    # 先校验后赋值：复检失败抛 400 时配置保持原值（防半写）
    if "review" in data:
        rev = data.get("review") or {}
        rev_llm_raw = rev.get("llm")
        if rev_llm_raw is not None and not isinstance(rev_llm_raw, dict):
            raise ValueError("review.llm 必须是键值对字典或 null（null=清除绑定）")
        rev_llm = None
        if isinstance(rev_llm_raw, dict) and rev_llm_raw:
            rev_data = dict(rev_llm_raw)
            # api_key 三态（H2 配套）：键缺失=保持原值；空串=清除；非空=换新
            if ("api_key" not in rev_data and state.config.review.llm):
                rev_data["api_key"] = state.config.review.llm.api_key
            rev_data.setdefault(
                "api_key_ref",
                state.config.review.llm.api_key_ref if state.config.review.llm else "")
            # 未随请求提交的档位/思考开关保持原值，避免修改其它审查项时被静默重置
            if state.config.review.llm:
                rev_data.setdefault(
                    "enable_thinking",
                    state.config.review.llm.enable_thinking)
                rev_data.setdefault(
                    "reasoning_effort",
                    state.config.review.llm.reasoning_effort)
            rev_llm = _coerce_llm_cfg(rev_data, require_api_key=False,
                                      context="review.llm")
            if "api_key" in rev_llm_raw:
                store = get_secret_store()
                entered = str(rev_llm_raw.get("api_key") or "").strip()
                if entered and store is not None:
                    store.set(REVIEW_SECRET_REF, entered)
                    rev_llm.api_key_ref = REVIEW_SECRET_REF
                elif not entered:
                    rev_llm.api_key_ref = ""
                    if store is not None:
                        store.delete(REVIEW_SECRET_REF)
                else:
                    rev_llm.api_key_ref = ""
        rev_turns = int(rev.get("max_turns", state.config.review.max_turns))
        if not (rev_turns == -1 or 1 <= rev_turns <= 100):
            raise ValueError(f"review.max_turns 应为 -1（不设上限）或 1~100（当前：{rev_turns}）")
        rev_rounds = int(rev.get("max_review_rounds",
                                 state.config.review.max_review_rounds))
        if not (rev_rounds == -1 or 1 <= rev_rounds <= 10):
            raise ValueError(f"review.max_review_rounds 应为 -1（不设上限）或 1~10（当前：{rev_rounds}）")
        rev_max_issues = int(rev.get("max_issues", state.config.review.max_issues))
        if not (1 <= rev_max_issues <= 500):
            raise ValueError(f"review.max_issues 应为 1~500（当前：{rev_max_issues}）")
        rev_security_fail_on = str(
            rev.get("security_fail_on", state.config.review.security_fail_on)
        ).strip().lower()
        if rev_security_fail_on not in ("major", "blocker"):
            raise ValueError("review.security_fail_on 必须是 major 或 blocker")
        new_review = ReviewConfig(
            enabled=bool(rev.get("enabled", state.config.review.enabled)),
            llm=rev_llm,
            max_turns=rev_turns,
            max_review_rounds=rev_rounds,
            allow_test_commands=bool(rev.get(
                "allow_test_commands", state.config.review.allow_test_commands)),
            squash_merge=bool(rev.get("squash_merge", state.config.review.squash_merge)),
            security_enabled=bool(rev.get(
                "security_enabled", state.config.review.security_enabled)),
            security_fail_on=rev_security_fail_on,
            max_issues=rev_max_issues,
            require_evidence=bool(rev.get(
                "require_evidence", state.config.review.require_evidence)),
            require_rework_verification=bool(rev.get(
                "require_rework_verification",
                state.config.review.require_rework_verification)),
            verify_repro=bool(rev.get(
                "verify_repro", state.config.review.verify_repro)),
        )
        # 全项目互斥复检：审查模型与任一启用审查项目的生效任务模型撞名即拒绝
        # （含小组各启用成员的生效模型——成员经 全局→项目→预设→成员 继承链取值，
        # 撞名会让该成员审查在运行期被静默跳过，必须在保存期拦住）
        for p in state.config.projects:
            conflicts = iter_project_review_conflicts(
                state.config.llm, new_review, state.config.agent_profiles,
                state.config.tools, p)
            if conflicts:
                raise ValueError("\n".join(conflicts))
        state.config.review = new_review  # 复检全过才落盘

    # 子代理并发预算：分块保存，只带 subagent 的请求生效；
    # 改完立刻同步进程级配额池（无需重启/等下一轮调度）
    if "subagent" in data:
        sub_raw = data.get("subagent") or {}
        try:
            sub_max = int(sub_raw.get("max_parallel",
                                      state.config.subagent.max_parallel))
        except (TypeError, ValueError):
            raise ValueError("子代理并发上限必须是整数") from None
        if not (1 <= sub_max <= 16):
            raise ValueError("子代理并发上限应为 1~16")
        state.config.subagent = SubagentConfig(
            max_parallel=sub_max,
            adaptive=bool(sub_raw.get("adaptive",
                                      state.config.subagent.adaptive)),
        )
        configure_limiter(state.config.subagent.max_parallel,
                          state.config.subagent.adaptive)

    # 本地调试配置：分块保存，只带 local_debug 的请求生效
    if "local_debug" in data:
        dbg_raw = data.get("local_debug") or {}
        dbg_browser = str(dbg_raw.get("browser", state.config.local_debug.browser)).strip().lower()
        if dbg_browser not in LOCAL_DEBUG_BROWSERS:
            raise ValueError(f"local_debug.browser 只能是 {' / '.join(LOCAL_DEBUG_BROWSERS)}（当前：{dbg_browser}）")
        dbg_nav = int(dbg_raw.get("navigation_timeout_seconds", state.config.local_debug.navigation_timeout_seconds))
        if not (5 <= dbg_nav <= 300):
            raise ValueError("页面导航超时应为 5~300 秒")
        dbg_srv = int(dbg_raw.get("service_ready_timeout_seconds", state.config.local_debug.service_ready_timeout_seconds))
        if not (5 <= dbg_srv <= 600):
            raise ValueError("服务就绪超时应为 5~600 秒")
        dbg_max = int(dbg_raw.get("max_services", state.config.local_debug.max_services))
        if not (1 <= dbg_max <= 10):
            raise ValueError("单任务最大后台服务数应为 1~10")
        dbg_ret = int(dbg_raw.get("artifacts_retention_days", state.config.local_debug.artifacts_retention_days))
        if not (0 <= dbg_ret <= 365):
            raise ValueError("工件保留天数应为 0~365 天")

        hosts_raw = dbg_raw.get("allowed_hosts")
        if hosts_raw is not None:
            dbg_hosts = validate_allowed_hosts(hosts_raw, context="local_debug.allowed_hosts")
        else:
            dbg_hosts = state.config.local_debug.allowed_hosts

        state.config.local_debug = LocalDebugConfig(
            browser=dbg_browser,
            browser_executable=str(dbg_raw.get("browser_executable", state.config.local_debug.browser_executable) or "").strip(),
            headless=bool(dbg_raw.get("headless", state.config.local_debug.headless)),
            allowed_hosts=dbg_hosts,
            navigation_timeout_seconds=dbg_nav,
            service_ready_timeout_seconds=dbg_srv,
            max_services=dbg_max,
            artifacts_retention_days=dbg_ret,
        )

    # Git 自动化工作流配置（任务完成后的提交与合并开关）
    if "git" in data:
        git_raw = data.get("git") or {}
        state.config.git = GitConfig(
            commit_and_merge=bool(git_raw.get("commit_and_merge", state.config.git.commit_and_merge)),
            author_name=str(git_raw.get("author_name") or "").strip(),
            author_email=str(git_raw.get("author_email") or "").strip(),
        )

    # 全局 Agent 角色预设池（分块保存；llm.api_key 三态脱敏保护）
    if "agent_profiles" in data:
        profs_in = data.get("agent_profiles") or {}
        if not isinstance(profs_in, dict):
            raise ValueError("agent_profiles 必须是字典")
        cleaned_profs: dict = {}
        for pid, item in profs_in.items():
            if not isinstance(item, dict):
                raise ValueError(f"agent_profiles.{pid} 必须是字典")
            p_item = dict(item)
            old_prof = state.config.agent_profiles.get(pid)
            m_llm = p_item.get("llm")
            if isinstance(m_llm, dict):
                p_item["llm"] = prepare_llm_mapping(
                    dict(m_llm), make_ref("profile", pid, "llm"),
                    fallback=old_prof.llm if old_prof is not None else None,
                    store=get_secret_store())
            cleaned_profs[pid] = p_item
        new_profs = validate_agent_profiles(cleaned_profs, state.config.llm, context="agent_profiles")
        # 校验删除安全性：若已有启用的小组成员引用该预设，拒绝删除以防配置悬空
        for p in state.config.projects:
            if p.team:
                for m in p.team.members:
                    if m.profile and m.profile not in new_profs:
                        raise ValueError(
                            f"预设 '{m.profile}' 正被项目 '{p.name}' 的小组成员 '{m.id}' 引用，"
                            f"请先在项目设置中解绑该预设后再删除。"
                        )
        # 预设模型变更经成员继承链可能撞名审查模型：与 review 节同口径全项目复检
        for p in state.config.projects:
            conflicts = iter_project_review_conflicts(
                state.config.llm, state.config.review, new_profs,
                state.config.tools, p)
            if conflicts:
                raise ValueError("\n".join(conflicts))
        state.config.agent_profiles = new_profs

    # 存储目标注册表（分块保存；敏感字段三态：缺失保持/空清除/非空换新）
    if "storage_targets" in data:
        t_in = data.get("storage_targets") or {}
        if not isinstance(t_in, dict):
            raise ValueError("storage_targets 必须是字典")
        old_targets = state.config.storage_targets
        merged_targets: dict = {}
        for name, item in t_in.items():
            if not isinstance(item, dict):
                raise ValueError(f"storage_targets.{name} 必须是字典")
            merged = dict(item)
            old = old_targets.get(str(name))
            for secret in ("password", "access_key", "secret_key", "session_token"):
                if old is not None and secret not in merged:
                    merged[secret] = getattr(old, secret, "")
            merged_targets[str(name)] = merged
        state.config.storage_targets = {
            str(name): _parse_storage_target(str(name), raw)
            for name, raw in merged_targets.items()
        }

    # 配置备份目标：整体写回（漏写会被看板任意保存静默重置）
    if "backup" in data:
        b_raw = data.get("backup") or {}
        target = str(b_raw.get("target") or state.config.backup.target or "local")
        resolve_storage_target(state.config.storage_targets, target)
        state.config.backup = BackupConfig(
            enabled=bool(b_raw.get("enabled", state.config.backup.enabled)),
            target=target,
            keep_last=max(1, min(int(b_raw.get("keep_last", state.config.backup.keep_last)), 100)),
            schedule_enabled=bool(b_raw.get("schedule_enabled", state.config.backup.schedule_enabled)),
            schedule_interval=max(1, min(int(b_raw.get("schedule_interval", state.config.backup.schedule_interval)), 1000)),
            schedule_unit=str(b_raw.get("schedule_unit") or state.config.backup.schedule_unit or "days").lower(),
        )
        if state.config.backup.schedule_unit not in ("hours", "days", "weeks", "months"):
            raise ValueError("backup.schedule_unit 只能是 hours / days / weeks / months")

    # 项目归档目标：整体写回
    if "archive" in data:
        a_raw = data.get("archive") or {}
        target = str(a_raw.get("target") or state.config.archive.target or "local")
        resolve_storage_target(state.config.storage_targets, target)
        state.config.archive = ArchiveConfig(
            enabled=bool(a_raw.get("enabled", state.config.archive.enabled)),
            target=target,
            include_runs=bool(a_raw.get("include_runs", state.config.archive.include_runs)),
            keep_last=max(1, min(int(a_raw.get("keep_last", state.config.archive.keep_last)), 100)),
        )

    # 外部审批 Provider / approvers / quorum 三项一起校验，全部成功才写回，
    # 避免「Provider 已删、quorum 复检失败」把配置留在半更新状态。
    new_providers = state.config.approval_providers
    new_approvers = state.config.approvers
    providers_changed = False
    if "approval_providers" in data:
        raw_providers = data.get("approval_providers") or {}
        if not isinstance(raw_providers, dict):
            raise ValueError("approval_providers 配置必须是字典（名称: 配置）。")
        merged: dict[str, dict] = {}
        for pname, item in raw_providers.items():
            if not isinstance(item, dict):
                raise ValueError(f"approval_providers.{pname} 必须是字典。")
            payload = dict(item)
            existing = state.config.approval_providers.get(str(pname))
            if existing is not None:
                for field in ("token", "callback_secret", "app_secret"):
                    if field not in payload:
                        payload[field] = getattr(existing, field)
            merged[str(pname)] = payload
        new_providers = parse_approval_providers(merged)
        providers_changed = True

    # approvers：email → Provider 身份；无密钥，整体替换
    if "approvers" in data:
        new_approvers = parse_approvers(data.get("approvers"))
        providers_changed = True

    # 风险审批：分块更新，缺省字段保持现值（策略/人数/白名单按等级合并）
    new_risk = state.config.risk_approval
    if "risk_approval" in data:
        r_raw = data.get("risk_approval") or {}
        if not isinstance(r_raw, dict):
            raise ValueError("risk_approval 配置必须是字典（键值对）。")
        current = state.config.risk_approval
        policy = dict(current.policy)
        if "policy" in r_raw:
            if not isinstance(r_raw["policy"], dict):
                raise ValueError("risk_approval.policy 必须是字典（low/medium/high）。")
            policy.update(r_raw["policy"])
        quorum = dict(current.quorum)
        if "quorum" in r_raw:
            if not isinstance(r_raw["quorum"], dict):
                raise ValueError("risk_approval.quorum 必须是字典（等级: 人数）。")
            quorum.update(r_raw["quorum"])
        allowed = {
            level: list(emails)
            for level, emails in current.allowed_approvers.items()
        }
        if "allowed_approvers" in r_raw:
            if not isinstance(r_raw["allowed_approvers"], dict):
                raise ValueError(
                    "risk_approval.allowed_approvers 必须是字典（等级: email 列表）。")
            allowed.update(r_raw["allowed_approvers"])
        new_risk = parse_risk_approval_config({
            "enabled": r_raw.get("enabled", current.enabled),
            "policy": policy,
            "timeout_minutes": r_raw.get("timeout_minutes", current.timeout_minutes),
            "extra_high_risk_paths": r_raw.get(
                "extra_high_risk_paths", current.extra_high_risk_paths),
            "provider": r_raw.get("provider", current.provider),
            "quorum": quorum,
            "allowed_approvers": allowed,
            "callback_url": r_raw.get("callback_url", current.callback_url),
            "poll_interval_seconds": r_raw.get(
                "poll_interval_seconds", current.poll_interval_seconds),
        }, providers=new_providers, approvers=new_approvers)
    elif providers_changed:
        # 只改 Provider/approvers 时也要复检现有 quorum 配置，避免删掉被引用的
        # Provider 或 email 后留下悬空配置。
        current = state.config.risk_approval
        new_risk = parse_risk_approval_config({
            "enabled": current.enabled,
            "policy": current.policy,
            "timeout_minutes": current.timeout_minutes,
            "extra_high_risk_paths": current.extra_high_risk_paths,
            "provider": current.provider,
            "quorum": current.quorum,
            "allowed_approvers": current.allowed_approvers,
            "callback_url": current.callback_url,
            "poll_interval_seconds": current.poll_interval_seconds,
        }, providers=new_providers, approvers=new_approvers)

    state.config.approval_providers = new_providers
    state.config.approvers = new_approvers
    state.config.risk_approval = new_risk

    state.scheduler.reload_config(state.config)
    state._apply_config(state.config)
    state._save_config(state.config)

    # 新保留天数立即生效：顺手做一次归档/清理
    if "logging" in data:
        from .logging_setup import rotate_and_cleanup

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


__all__ = [
    "save_settings",
]
