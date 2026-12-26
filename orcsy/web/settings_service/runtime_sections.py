"""应用日志/运行台账/预算/熔断/出口/更新/工具/提醒/告警/任务审批/脱敏/命令/环境/镜像/权限/沙箱/LSP/重规划等分块保存。（从 settings_service.save_settings 拆出）。"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import orcsy.integrations.notify as notify
import orcsy.security.masking as masking
from orcsy.config import (
    BudgetConfig,
    CommandsConfig,
    EgressConfig,
    EnvConfig,
    MaskingConfig,
    MirrorsConfig,
    NotifyConfig,
    PermissionsConfig,
    ResilienceConfig,
    ToolsConfig,
    UpdateConfig,
    parse_alerts_config,
    parse_task_approval_config,
    parse_task_comments_config,
    validate_code_graph,
    validate_commands_map,
    validate_env_vars,
    validate_exec_sandbox,
    validate_harnesses,
    validate_lsp,
    validate_masking_patterns,
    validate_mirrors,
    validate_operation_policy,
    validate_permission_mode,
    validate_replan,
    validate_tools_map,
    validate_transactional_sandbox,
)
from orcsy.runtime.logging_setup import get_logger
from orcsy.security.egress import validate_extra_hosts
from orcsy.security.secret_store import (
    ALERT_SMTP_SECRET_REF,
    ALERT_WEBHOOK_SECRET_REF,
    get_secret_store,
)

if TYPE_CHECKING:
    from orcsy.web import AppState

log = get_logger("web")


def apply_runtime_sections(state: AppState, data: dict) -> None:
    """应用日志/运行台账/预算/熔断/出口/更新/工具/提醒/告警/任务审批/脱敏/命令/环境/镜像/权限/沙箱/LSP/重规划等分块保存。"""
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
                    from orcsy.runtime.logging_setup import anchored_log_path, reconfigure_log_file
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
        from orcsy.runlog import get_run_store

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
        from orcsy.runtime.lsp import configure_lsp
        configure_lsp(state.config.lsp)
    if "replan" in data:
        state.config.replan = validate_replan(data.get("replan"))
