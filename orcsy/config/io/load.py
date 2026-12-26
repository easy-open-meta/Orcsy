"""配置加载与默认值/校验应用。"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import yaml

from orcsy.config.io.migrate import migrate_config_raw
from orcsy.config.resolve import (
    _coerce_llm,
    assert_review_model_distinct,
    iter_project_review_conflicts,
    resolve_commands,
    resolve_llm,
    resolve_review_llm,
    review_enabled_for,
    validate_agent_profiles,
    validate_project_team,
    validate_web_security,
)
from orcsy.config.schema import (
    DEFAULT_UPDATE_REPO,
    LOCAL_DEBUG_BROWSERS,
    AppConfig,
    ArchiveConfig,
    BackupConfig,
    BudgetConfig,
    CommandsConfig,
    EgressConfig,
    EnvConfig,
    GitConfig,
    LocalDebugConfig,
    LoggingConfig,
    MaskingConfig,
    MirrorsConfig,
    NotifyConfig,
    PermissionsConfig,
    ProjectConfig,
    ResilienceConfig,
    ReviewConfig,
    RunLogConfig,
    SchedulerConfig,
    StorageTargetConfig,
    SubagentConfig,
    ToolsConfig,
    UpdateConfig,
    WebConfig,
    _parse_storage_target,
    parse_alerts_config,
    parse_approval_providers,
    parse_approvers,
    parse_risk_approval_config,
    parse_task_approval_config,
    parse_task_comments_config,
    resolve_storage_target,
    validate_allowed_hosts,
    validate_code_graph,
    validate_code_graph_override,
    validate_env_vars,
    validate_exec_sandbox,
    validate_harnesses,
    validate_lsp,
    validate_masking_patterns,
    validate_operation_policy,
    validate_permission_mode,
    validate_project_ci,
    validate_project_quality,
    validate_replan,
    validate_replan_override,
    validate_transactional_sandbox,
)
from orcsy.integrations.issues import IssueError, normalize_repo
from orcsy.integrations.mirrors import validate_mirrors
from orcsy.runtime.concurrency import configure_limiter
from orcsy.runtime.knowledge import normalize_knowledge_refs
from orcsy.runtime.tool_specs import validate_commands_map, validate_tools_map
from orcsy.security.egress import MODES as EGRESS_MODES
from orcsy.security.egress import validate_extra_hosts
from orcsy.task_sources import SourceError, normalize_task_sources


def _load_log():
    """加载期日志器（惰性导入：config 处于依赖底层，避免模块级循环导入）。"""
    from orcsy.runtime.logging_setup import get_logger
    return get_logger("config")


def load_config(path: Path, require_api_key: bool = True) -> AppConfig:
    """解析 YAML 配置文件为 AppConfig，缺失字段回退到默认值。

    require_api_key=False 时允许空密钥（Web 模式先起界面，模型可后配）。
    """
    if not path.exists():
        raise FileNotFoundError(
            f"配置文件不存在：{path}\n"
            f"请先复制 config.example.yaml 为 config.yaml 并填写模型 API 信息。"
        )

    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        # OneDrive「文档」目录的云端占位文件在 OneDrive 未运行/离线时
        # exists() 为真但读取报 EINVAL——给出可行动的提示而非裸 traceback
        raise FileNotFoundError(
            f"配置文件无法读取：{path}\n错误：{e}\n"
            f"若该文件位于 OneDrive「文档」目录，请确认 OneDrive 正在运行且文件已下载到本地。"
        ) from e

    raw: dict[str, Any] = yaml.safe_load(text) or {}
    # S1 稳定化：旧世代配置先走注册表迁移到当前世代（含 config_version 登记）
    raw = migrate_config_raw(raw, context=str(path))

    from orcsy.security.secret_store import SecretStoreError, configure_secret_store, resolve_llm_secret
    configure_secret_store(path.parent)
    llm = _coerce_llm(raw.get("llm") or {}, require_api_key=require_api_key)
    try:
        llm = resolve_llm_secret(llm)
    except SecretStoreError as e:
        if require_api_key:
            raise
        # Key 可选的入口（看板/备份/重置密码…）不因引用解析不了而起不来：ref 留在配置里，
        # 本次按「尚未配置 API Key」运行，在看板重新填写即可；调度/校验仍严格报错。
        msg = f"{e}；本次按「尚未配置 API Key」运行"
        _load_log().warning(msg)
        # load_config 可能早于 setup_logging：同时打到 stderr
        print("警告：" + msg, file=sys.stderr)

    sched_raw = raw.get("scheduler") or {}
    scheduler = SchedulerConfig(
        interval_seconds=int(sched_raw.get("interval_seconds", 300)),
        max_parallel_agents=int(sched_raw.get("max_parallel_agents", 1)),
        run_once=bool(sched_raw.get("run_once", False)),
    )

    log_raw = raw.get("logging") or {}
    logging_cfg = LoggingConfig(
        level=str(log_raw.get("level", "INFO")).upper(),
        file=log_raw.get("file", "logs/orcsy.log"),
        retention_days=max(0, min(int(log_raw.get("retention_days", 7)), 365)),
        # 0 = 不限制；上限给个 sanity 夹取（100GB）
        max_total_mb=max(0, min(int(log_raw.get("max_total_mb", 200)), 100000)),
    )

    runlog_raw = raw.get("runlog") or {}
    runlog = RunLogConfig(
        enabled=bool(runlog_raw.get("enabled", True)),
        dir=str(runlog_raw.get("dir") or "").strip(),
        dir_explicit=("dir" in runlog_raw),
        retention_days=max(0, min(int(runlog_raw.get("retention_days", 30)), 3650)),
        max_total_mb=max(0, min(int(runlog_raw.get("max_total_mb", 500)), 100000)),
    )

    budget_raw = raw.get("budget") or {}
    if not isinstance(budget_raw, dict):
        raise ValueError("budget 配置必须是字典（键值对）。")
    try:
        b_task = int(budget_raw.get("max_tokens_per_task", 0) or 0)
        b_day = int(budget_raw.get("max_tokens_per_project_per_day", 0) or 0)
        b_cost = float(budget_raw.get("max_cost_per_task_cny", 0) or 0)
    except (TypeError, ValueError) as e:
        raise ValueError(f"budget 限额必须是数字：{e}") from e
    if not (0 <= b_task <= 1_000_000_000):
        raise ValueError("budget.max_tokens_per_task 应为 0~1000000000")
    if not (0 <= b_day <= 10_000_000_000):
        raise ValueError("budget.max_tokens_per_project_per_day 应为 0~10000000000")
    if not (0 <= b_cost <= 1_000_000_000):
        raise ValueError("budget.max_cost_per_task_cny 应为 0~1000000000")
    # 美元→人民币汇率：usd 单价折算用；缺省 7.2，必须为正。
    # 只对「未填写」取缺省——显式填 0/负数要报错，不能被 `or 缺省` 悄悄吞掉
    raw_rate = budget_raw.get("usd_to_cny")
    try:
        b_rate = float(7.2 if raw_rate is None else raw_rate)
    except (TypeError, ValueError) as e:
        raise ValueError(f"budget.usd_to_cny 必须是数字：{e}") from e
    if not (0.01 <= b_rate <= 100_000):
        raise ValueError("budget.usd_to_cny 应为 0.01~100000")
    # 汇率来源：auto（缺省）/ manual
    b_rate_source = str(budget_raw.get("usd_to_cny_source") or "auto").strip().lower()
    if b_rate_source not in ("auto", "manual"):
        raise ValueError("budget.usd_to_cny_source 只能是 auto 或 manual")
    prices: dict[str, dict[str, Any]] = {}
    prices_raw = budget_raw.get("prices") or {}
    if not isinstance(prices_raw, dict):
        raise ValueError("budget.prices 必须是「模型名 → {prompt, completion, cache}」字典")
    for model_name, price in prices_raw.items():
        if not isinstance(price, dict):
            raise ValueError(f"budget.prices.{model_name} 必须是字典")
        try:
            p_prompt = float(price.get("prompt", 0) or 0)
            p_completion = float(price.get("completion", 0) or 0)
            p_cache = float(price.get("cache", p_prompt) or 0)
        except (TypeError, ValueError) as e:
            raise ValueError(f"budget.prices.{model_name} 单价必须是数字：{e}") from e
        if not (0 <= p_prompt <= 1_000_000 and 0 <= p_completion <= 1_000_000
                and 0 <= p_cache <= 1_000_000):
            raise ValueError(f"budget.prices.{model_name} 单价超出合理范围")
        # 币种：cny（缺省）/ usd；缺省不落盘，旧配置往返字节不变
        currency = str(price.get("currency") or "cny").strip().lower()
        if currency not in ("cny", "usd"):
            raise ValueError(f"budget.prices.{model_name}.currency 只能是 cny 或 usd")
        entry: dict[str, Any] = {"prompt": p_prompt, "completion": p_completion,
                                 "cache": p_cache}
        if currency == "usd":
            entry["currency"] = "usd"
        prices[str(model_name)] = entry
    budget = BudgetConfig(
        enabled=bool(budget_raw.get("enabled", False)),
        max_tokens_per_task=b_task,
        max_tokens_per_project_per_day=b_day,
        max_cost_per_task_cny=b_cost,
        prices=prices,
        usd_to_cny=b_rate,
        usd_to_cny_source=b_rate_source,
    )

    res_raw = raw.get("resilience") or {}
    if not isinstance(res_raw, dict):
        raise ValueError("resilience 配置必须是字典（键值对）。")
    try:
        r_consec = int(res_raw.get("max_consecutive_failures", 3) or 0)
        r_window = int(res_raw.get("window_minutes", 120) or 0)
        r_rate = float(res_raw.get("max_failure_rate", 0.6) or 0)
        r_samples = int(res_raw.get("min_samples", 5) or 0)
    except (TypeError, ValueError) as e:
        raise ValueError(f"resilience 阈值必须是数字：{e}") from e
    if not (0 <= r_consec <= 100):
        raise ValueError("resilience.max_consecutive_failures 应为 0~100")
    if not (1 <= r_window <= 1440):
        raise ValueError("resilience.window_minutes 应为 1~1440")
    if not (0 <= r_rate <= 1):
        raise ValueError("resilience.max_failure_rate 应为 0~1")
    if not (1 <= r_samples <= 1000):
        raise ValueError("resilience.min_samples 应为 1~1000")
    resilience = ResilienceConfig(
        enabled=bool(res_raw.get("enabled", True)),
        max_consecutive_failures=r_consec,
        window_minutes=r_window,
        max_failure_rate=r_rate,
        min_samples=r_samples,
        auto_resume=bool(res_raw.get("auto_resume", False)),
    )

    # 统一出口白名单（V1-R6）：mode/额外主机/拒绝审计开关
    eg_raw = raw.get("egress") or {}
    if not isinstance(eg_raw, dict):
        raise ValueError("egress 配置必须是字典（键值对）。")
    eg_mode = str(eg_raw.get("mode") or "allowlist").strip().lower()
    if eg_mode not in EGRESS_MODES:
        raise ValueError(f"egress.mode 只能是 {' / '.join(EGRESS_MODES)}（当前：{eg_mode}）")
    try:
        eg_extra = validate_extra_hosts(eg_raw.get("extra_hosts"),
                                        context="egress.extra_hosts")
    except ValueError as e:
        raise ValueError(str(e)) from e
    egress = EgressConfig(
        mode=eg_mode,
        extra_hosts=eg_extra,
        audit=bool(eg_raw.get("audit", True)),
    )

    web_raw = raw.get("web") or {}
    api_keys_in = web_raw.get("api_keys")
    api_keys: list[str] = []
    if isinstance(api_keys_in, list):
        api_keys = [str(k).strip() for k in api_keys_in if str(k).strip()]
    elif isinstance(api_keys_in, str):
        api_keys = [k.strip() for k in api_keys_in.split(",") if k.strip()]
    single_key = str(web_raw.get("api_key") or "").strip()
    if single_key and single_key not in api_keys:
        api_keys.append(single_key)

    cors_raw = web_raw.get("cors_origins")
    cors_origins: list[str] = ["*"]
    if isinstance(cors_raw, list):
        cors_origins = [str(o).strip() for o in cors_raw if str(o).strip()] or ["*"]
    elif isinstance(cors_raw, str):
        cors_origins = [o.strip() for o in cors_raw.split(",") if o.strip()] or ["*"]

    # 受信任代理：列表或逗号分隔字符串皆收；未配置时保持默认（信任本机回环，
    # 覆盖同机 Nginx/Caddy/FRP 反代部署）；显式空列表 = 完全不采信转发头
    tp_raw = web_raw.get("trusted_proxies")
    trusted_proxies: list[str] = ["127.0.0.1", "::1"]
    if isinstance(tp_raw, list):
        trusted_proxies = [str(x).strip() for x in tp_raw if str(x).strip()]
    elif isinstance(tp_raw, str):
        trusted_proxies = [x.strip() for x in tp_raw.split(",") if x.strip()]

    web = WebConfig(
        host=str(web_raw.get("host", "127.0.0.1")),
        port=int(web_raw.get("port", 5116)),
        open_browser=bool(web_raw.get("open_browser", True)),
        auth_password=str(web_raw.get("auth_password") or ""),
        api_keys=api_keys,
        cors_origins=cors_origins,
        trusted_proxies=trusted_proxies,
        public_url=str(web_raw.get("public_url") or "").strip(),
    )
    # 非回环绑定 + 无鉴权的组合直接拒绝启动（M1）：错误经 _config_fatal 呈现，
    # 文案给出两条可行动出路（设密码/Key / 改回 127.0.0.1）
    validate_web_security(web.host, web.auth_password, context="配置文件", api_keys=web.api_keys)

    upd_raw = raw.get("update") or {}
    upd_channel = str(upd_raw.get("channel") or "latest").strip().lower()
    if upd_channel not in ("latest", "stable"):
        raise ValueError("update.channel 必须是 latest 或 stable")
    update = UpdateConfig(
        # 缺失/留空都回退官方源：老配置文件（没有 update 节）也享受零配置检查更新
        repo=str(upd_raw.get("repo") or DEFAULT_UPDATE_REPO).strip() or DEFAULT_UPDATE_REPO,
        token=str(upd_raw.get("token") or ""),
        auto_check=bool(upd_raw.get("auto_check", True)),
        channel=upd_channel,
    )

    # 全局工具开关：加载期即校验（未知工具名/禁用 finish 立刻暴露，风格同 llm）
    try:
        tools = ToolsConfig(enabled=validate_tools_map(raw.get("tools"), context="tools"))
    except ValueError as e:
        raise ValueError(str(e)) from e

    # 全局命令白名单开关：键必须是默认白名单成员，加载期即校验
    commands = CommandsConfig(
        enabled=validate_commands_map(raw.get("commands"), context="commands"))

    # Agent 子进程自定义环境变量（代理/国内镜像等），加载期即校验。
    # YAML 形态两种都收：env: {vars: {KEY: value}}（看板保存结构）与
    # env: {KEY: value}（手写平铺）——平铺形态此前会被读成空、下次保存静默丢失
    env_raw = raw.get("env") or {}
    if not isinstance(env_raw, dict):
        raise ValueError("env 配置必须是字典（含 vars 键值对）。")
    env_map = env_raw.get("vars") if "vars" in env_raw else env_raw
    # path_autofix 只认规范形态（env.vars 嵌套）：平铺形态的键全部是环境变量，
    # 多出的 path_autofix 键按变量处理（宁可不生效也不误读）
    env = EnvConfig(
        vars=validate_env_vars(env_map, context="env.vars"),
        path_autofix=bool(env_raw.get("path_autofix", False)) if "vars" in env_raw else False,
    )

    # 镜像源管理（内置 + 用户添加源，HTTP 测速选最快），加载期即校验
    mirrors_clean = validate_mirrors(raw.get("mirrors"), context="mirrors")
    mirrors = MirrorsConfig(custom=mirrors_clean["custom"],
                            disabled=mirrors_clean["disabled"])

    # 任务审查（Review Agent）：llm 默认 None = 审查未启用（默认态，行为同旧版）。
    # 加载期即校验字段类型与范围；互斥校验在项目循环里逐项目做（依赖各自
    # 生效的任务模型）
    rev_raw = raw.get("review") or {}
    if not isinstance(rev_raw, dict):
        raise ValueError("review 配置必须是字典（键值对）。")
    rev_llm_raw = rev_raw.get("llm")
    if rev_llm_raw is not None and not isinstance(rev_llm_raw, dict):
        raise ValueError("review.llm 必须是键值对字典或 null。")
    rev_llm = (resolve_llm_secret(_coerce_llm(
        rev_llm_raw, require_api_key=False, context="review.llm"))
        if rev_llm_raw else None)
    try:
        rev_rounds = int(rev_raw.get("max_review_rounds", 2))
        rev_turns = int(rev_raw.get("max_turns", 10))
        rev_max_issues = int(rev_raw.get("max_issues", 100))
    except (TypeError, ValueError) as e:
        raise ValueError(f"review 数值字段有误：{e}") from e
    if not (rev_rounds == -1 or 1 <= rev_rounds <= 10):
        raise ValueError(f"review.max_review_rounds 应为 -1（不设上限）或 1~10（当前：{rev_rounds}）")
    if not (rev_turns == -1 or 1 <= rev_turns <= 100):
        raise ValueError(f"review.max_turns 应为 -1（不设上限）或 1~100（当前：{rev_turns}）")
    if not (1 <= rev_max_issues <= 500):
        raise ValueError(f"review.max_issues 应为 1~500（当前：{rev_max_issues}）")
    rev_security_fail_on = str(
        rev_raw.get("security_fail_on", "major")).strip().lower()
    if rev_security_fail_on not in ("major", "blocker"):
        raise ValueError("review.security_fail_on 必须是 major 或 blocker")
    review_cfg = ReviewConfig(
        enabled=bool(rev_raw.get("enabled", True)),
        llm=rev_llm,
        max_turns=rev_turns,
        max_review_rounds=rev_rounds,
        allow_test_commands=bool(rev_raw.get("allow_test_commands", True)),
        squash_merge=bool(rev_raw.get("squash_merge", True)),
        security_enabled=bool(rev_raw.get("security_enabled", True)),
        security_fail_on=rev_security_fail_on,
        max_issues=rev_max_issues,
        require_evidence=bool(rev_raw.get("require_evidence", True)),
        require_rework_verification=bool(
            rev_raw.get("require_rework_verification", True)),
        verify_repro=bool(rev_raw.get("verify_repro", True)),
    )

    # 子代理并发预算：厂商并发上限既不公开也无法查询，只能按 429 反馈自适应。
    # 这里是「初始上限」；adaptive 打开时撞 429 会自动减半、成功后逐步爬回
    sub_raw = raw.get("subagent") or {}
    if not isinstance(sub_raw, dict):
        raise ValueError("subagent 配置必须是字典（键值对）。")
    try:
        sub_max = int(sub_raw.get("max_parallel", 4))
    except (TypeError, ValueError) as e:
        raise ValueError(f"subagent.max_parallel 必须是整数：{e}") from e
    if not (1 <= sub_max <= 16):
        raise ValueError(
            f"subagent.max_parallel 应为 1~16（当前：{sub_max}）")
    subagent_cfg = SubagentConfig(
        max_parallel=sub_max,
        adaptive=bool(sub_raw.get("adaptive", True)),
    )

    # 本地调试配置（驱动 Chrome/Edge 与开发服务）
    debug_raw = raw.get("local_debug") or {}
    if not isinstance(debug_raw, dict):
        raise ValueError("local_debug 配置必须是字典（键值对）。")
    dbg_browser = str(debug_raw.get("browser", "auto")).strip().lower()
    if dbg_browser not in LOCAL_DEBUG_BROWSERS:
        raise ValueError(
            f"local_debug.browser 只能是 {' / '.join(LOCAL_DEBUG_BROWSERS)}（当前：{dbg_browser}）"
        )
    try:
        dbg_nav_timeout = int(debug_raw.get("navigation_timeout_seconds", 30))
        dbg_srv_timeout = int(debug_raw.get("service_ready_timeout_seconds", 60))
        dbg_max_srv = int(debug_raw.get("max_services", 3))
        dbg_retention = int(debug_raw.get("artifacts_retention_days", 7))
    except (TypeError, ValueError) as e:
        raise ValueError(f"local_debug 数值字段有误：{e}") from e
    if not (5 <= dbg_nav_timeout <= 300):
        raise ValueError(
            f"local_debug.navigation_timeout_seconds 应为 5~300 秒（当前：{dbg_nav_timeout}）"
        )
    if not (5 <= dbg_srv_timeout <= 600):
        raise ValueError(
            f"local_debug.service_ready_timeout_seconds 应为 5~600 秒（当前：{dbg_srv_timeout}）"
        )
    if not (1 <= dbg_max_srv <= 10):
        raise ValueError(f"local_debug.max_services 应为 1~10（当前：{dbg_max_srv}）")
    if not (0 <= dbg_retention <= 365):
        raise ValueError(
            f"local_debug.artifacts_retention_days 应为 0~365 天（当前：{dbg_retention}）"
        )

    dbg_hosts_raw = debug_raw.get("allowed_hosts")
    if dbg_hosts_raw is None:
        dbg_hosts = ["localhost", "127.0.0.1", "::1"]
    else:
        dbg_hosts = validate_allowed_hosts(
            dbg_hosts_raw, context="local_debug.allowed_hosts"
        )

    local_debug_cfg = LocalDebugConfig(
        browser=dbg_browser,
        browser_executable=str(debug_raw.get("browser_executable") or "").strip(),
        headless=bool(debug_raw.get("headless", True)),
        allowed_hosts=dbg_hosts,
        navigation_timeout_seconds=dbg_nav_timeout,
        service_ready_timeout_seconds=dbg_srv_timeout,
        max_services=dbg_max_srv,
        artifacts_retention_days=dbg_retention,
    )

    # 全局访问权限：模式枚举 + 超时范围，加载期即校验
    perm_raw = raw.get("permissions") or {}
    if not isinstance(perm_raw, dict):
        raise ValueError("permissions 配置必须是字典（键值对）。")
    try:
        perm_timeout = int(perm_raw.get("timeout_minutes", 30))
    except (TypeError, ValueError) as e:
        raise ValueError(f"permissions.timeout_minutes 必须是整数：{e}") from e
    if not (1 <= perm_timeout <= 1440):
        raise ValueError(f"permissions.timeout_minutes 应为 1~1440 分钟（当前：{perm_timeout}）")
    permissions = PermissionsConfig(
        mode=validate_permission_mode(perm_raw.get("mode", "full_access")),
        timeout_minutes=perm_timeout,
    )
    operation_policy = validate_operation_policy(raw.get("operation_policy"))
    exec_sandbox = validate_exec_sandbox(raw.get("exec_sandbox"))
    transactional_sandbox = validate_transactional_sandbox(
        raw.get("transactional_sandbox"))
    code_graph = validate_code_graph(raw.get("code_graph"))
    lsp = validate_lsp(raw.get("lsp"))
    replan = validate_replan(raw.get("replan"))

    # 任务结束提醒开关：布尔直取，缺失/非法一律回退默认（旁路功能不做强校验）
    not_raw = raw.get("notify") or {}
    if not isinstance(not_raw, dict):
        raise ValueError("notify 配置必须是字典（键值对）。")
    notify = NotifyConfig(
        sound=bool(not_raw.get("sound", True)),
        system=bool(not_raw.get("system", True)),
    )
    # 外部告警（邮件 / Webhook）：整节解析/校验；缺省关闭，不影响历史行为
    alerts_cfg = parse_alerts_config(raw.get("alerts"))

    # 数据脱敏：发送模型厂商前本地掩除（默认开启高置信规则）；自定义正则
    # 加载期即校验（条数/长度/可编译），写错立刻暴露而不是等首个任务
    mask_raw = raw.get("masking") or {}
    if not isinstance(mask_raw, dict):
        raise ValueError("masking 配置必须是字典（键值对）。")
    masking_cfg = MaskingConfig(
        enabled=bool(mask_raw.get("enabled", True)),
        enhanced_rules=bool(mask_raw.get("enhanced_rules", False)),
        custom_patterns=validate_masking_patterns(
            mask_raw.get("custom_patterns"), context="masking.custom_patterns"),
    )

    # Git 自动化工作流：默认关闭自动代码提交与合并（改动直接留在工作区供人工检查）
    git_raw = raw.get("git") or {}
    if not isinstance(git_raw, dict):
        raise ValueError("git 配置必须是字典（键值对）。")
    git_cfg = GitConfig(
        commit_and_merge=bool(git_raw.get("commit_and_merge", False)),
        author_name=str(git_raw.get("author_name") or "").strip(),
        author_email=str(git_raw.get("author_email") or "").strip(),
    )

    # 全局 Agent 角色预设池（可选，未配置时单兵模式照常运行）
    agent_profiles = validate_agent_profiles(
        raw.get("agent_profiles"), llm, context="agent_profiles"
    )
    harnesses = validate_harnesses(raw.get("harnesses"))

    projects: list[ProjectConfig] = []
    for i, item in enumerate(raw.get("projects") or []):
        p_path = Path(str(item.get("path", ""))).expanduser()
        if not p_path.is_absolute():
            # 相对路径以配置文件所在目录为基准，避免受启动工作目录影响
            p_path = (path.parent / p_path).resolve()
        p_name = str(item.get("name") or p_path.name or f"project-{i + 1}")
        p_llm = item.get("llm")
        if p_llm is not None and not isinstance(p_llm, dict):
            raise ValueError(f"项目 {p_name} 的 llm 配置必须是字典（键值对）。")
        if p_llm:
            # 加载期即解析校验：typo / 非法值立刻暴露，而不是等首个任务执行时才炸
            resolve_llm(llm, p_llm, context=f"项目 {p_name} 的 llm")
        p_repo = item.get("repo")
        if p_repo is not None and not isinstance(p_repo, dict):
            raise ValueError(f"项目 {p_name} 的 repo 配置必须是字典（键值对）。")
        if p_repo:
            # repo 无继承语义，加载即归一化（补 provider、洗 token），存取一致
            try:
                p_repo = normalize_repo(p_repo, context=f"项目 {p_name} 的 repo")
            except IssueError as e:
                raise ValueError(str(e)) from e
        # 第三方任务源：加载即清洗（id/type/base_url/scope 校验、pull 钳制），存取一致；
        # 缺省 None（不落盘），显式 [] 往返保留
        p_sources_raw = item.get("task_sources")
        p_sources: list[dict[str, Any]] | None = None
        if p_sources_raw is not None:
            try:
                p_sources = normalize_task_sources(
                    p_sources_raw, context=f"项目 {p_name} 的 task_sources")
            except SourceError as e:
                raise ValueError(str(e)) from e
        p_tools_raw = item.get("tools")
        if p_tools_raw is not None and not isinstance(p_tools_raw, dict):
            raise ValueError(f"项目 {p_name} 的 tools 配置必须是字典（工具名: true/false）。")
        # 加载期即校验（未知工具名/禁用 finish 立刻暴露，同 llm 绑定的 eager-validate）
        p_tools = validate_tools_map(p_tools_raw, context=f"项目 {p_name} 的 tools") or None
        # 项目级访问权限模式覆盖：缺省/空 = 跟随全局；非法值加载期即报错
        p_perm_raw = item.get("permission_mode")
        p_perm = (validate_permission_mode(p_perm_raw,
                                           context=f"项目 {p_name} 的 permission_mode")
                  if p_perm_raw else None)
        # 项目级审查配置：开关（None=跟随全局）、模型绑定（部分覆盖全局
        # review.llm）、返工次数（None=跟随全局 max_review_rounds）
        p_review_enabled_raw = item.get("review_enabled")
        if p_review_enabled_raw is not None and not isinstance(p_review_enabled_raw, bool):
            raise ValueError(f"项目 {p_name} 的 review_enabled 必须是布尔值或 null")
        p_review_llm_raw = item.get("review_llm")
        if p_review_llm_raw is not None and not isinstance(p_review_llm_raw, dict):
            raise ValueError(f"项目 {p_name} 的 review_llm 配置必须是字典（键值对）。")
        if p_review_llm_raw:
            # 加载期即解析校验（typo/非法值立刻暴露，同任务模型 llm 绑定）
            resolve_review_llm(review_cfg, p_review_llm_raw,
                               context=f"项目 {p_name} 的 review_llm")
        p_review_rounds_raw = item.get("review_max_rounds")
        p_review_rounds = None
        if p_review_rounds_raw is not None:
            try:
                p_review_rounds = int(p_review_rounds_raw)
            except (TypeError, ValueError) as e:
                raise ValueError(f"项目 {p_name} 的 review_max_rounds 必须是整数：{e}") from e
            if not (p_review_rounds == -1 or 1 <= p_review_rounds <= 10):
                raise ValueError(
                    f"项目 {p_name} 的 review_max_rounds 应为 -1（不设上限）或 1~10（当前：{p_review_rounds}）")
        premerge_enabled = item.get("premerge_test_enabled", False)
        if not isinstance(premerge_enabled, bool):
            raise ValueError(f"项目 {p_name} 的 premerge_test_enabled 必须是布尔值")
        premerge_command = item.get("premerge_test_command")
        if premerge_command is not None:
            if (not isinstance(premerge_command, list) or not premerge_command
                    or any(not isinstance(arg, str) or not arg.strip() or "\x00" in arg
                           for arg in premerge_command)):
                raise ValueError(f"项目 {p_name} 的 premerge_test_command 必须是非空字符串 argv 列表")
        if premerge_enabled and not premerge_command:
            raise ValueError(f"项目 {p_name} 启用合入前重测时必须配置 premerge_test_command")
        if premerge_enabled:
            from orcsy.tools.cmd import check_command_allowed
            project_allowed = (item.get("allowed_commands")
                               if isinstance(item.get("allowed_commands"), list) else None)
            allowed, reason = check_command_allowed(
                premerge_command, project_allowed if project_allowed is not None
                else resolve_commands(commands, ProjectConfig(name=p_name, path=p_path)))
            if not allowed:
                raise ValueError(f"项目 {p_name} 的合入前重测命令不允许：{reason}")
        # 合入前 CI 门禁 / 确定性质量门：加载期校验结构、argv 与命令白名单
        p_ci_allowed = (item.get("allowed_commands")
                        if isinstance(item.get("allowed_commands"), list) else None)
        p_ci = validate_project_ci(
            item.get("ci"), context=f"项目 {p_name} 的 ci",
            allowed_commands=(p_ci_allowed if p_ci_allowed is not None
                              else resolve_commands(commands,
                                                    ProjectConfig(name=p_name, path=p_path))))
        p_quality = validate_project_quality(
            item.get("quality_gate"), context=f"项目 {p_name} 的 quality_gate")
        p_code_graph = validate_code_graph_override(
            item.get("code_graph"), context=f"项目 {p_name} 的 code_graph")
        p_replan = validate_replan_override(
            item.get("replan"), context=f"项目 {p_name} 的 replan")
        p_knowledge = normalize_knowledge_refs(
            item.get("knowledge_refs"), context=f"项目 {p_name} 的 knowledge_refs")
        p_runner = str(item.get("runner") or "builtin").strip().lower()
        if p_runner not in ("builtin", "external"):
            raise ValueError(
                f"项目 {p_name} 的 runner 只能是 builtin / external（当前：{p_runner}）")
        p_harness = str(item.get("harness") or "").strip()
        if p_runner == "external":
            if not p_harness:
                raise ValueError(f"项目 {p_name} 选择 external runner 时必须配置 harness")
            if p_harness not in harnesses:
                raise ValueError(
                    f"项目 {p_name} 的 harness 引用了不存在的注册项：{p_harness!r}")
        elif p_harness:
            raise ValueError(f"项目 {p_name} 的 harness 仅在 runner=external 时可用")
        projects.append(
            ProjectConfig(
                name=p_name,
                path=p_path,
                enabled=bool(item.get("enabled", True)),
                tasks_dir=str(item.get("tasks_dir", "tasks")),
                guide_file=str(item.get("guide_file", "AGENT.md")),
                max_tasks_per_cycle=int(item.get("max_tasks_per_cycle", 1)),
                allowed_branch=item.get("allowed_branch"),
                max_agent_turns=int(item.get("max_agent_turns", 40)),
                allowed_commands=(
                    [str(c) for c in item["allowed_commands"]]
                    if isinstance(item.get("allowed_commands"), list) else None
                ),
                premerge_test_enabled=premerge_enabled,
                premerge_test_command=list(premerge_command) if premerge_command else None,
                ci=p_ci,
                quality_gate=p_quality,
                code_graph=p_code_graph,
                replan=p_replan,
                knowledge_refs=p_knowledge,
                runner=p_runner,
                harness=p_harness,
                llm=p_llm or None,
                repo=p_repo or None,
                task_sources=p_sources,
                tools=p_tools,
                permission_mode=p_perm,
                review_enabled=p_review_enabled_raw,
                review_llm=p_review_llm_raw or None,
                review_max_rounds=p_review_rounds,
                debug_allowed_hosts=(
                    validate_allowed_hosts(
                        item.get("debug_allowed_hosts"),
                        context=f"项目 {p_name} 的 debug_allowed_hosts",
                    )
                    if item.get("debug_allowed_hosts") is not None
                    else None
                ),
                commit_and_merge=(
                    bool(item.get("commit_and_merge"))
                    if item.get("commit_and_merge") is not None
                    else None
                ),
                team=validate_project_team(
                    item.get("team"),
                    agent_profiles,
                    llm,
                    context=f"项目 {p_name} 的 team",
                    harnesses=harnesses,
                ),
            )
        )
        # 项目级审查模型互斥校验（R4）：审查模型已配置且与该项目生效任务模型
        # 同名即报错拒启（未配置审查模型 = 审查未启用，无冲突可言）
        p_task_llm = resolve_llm(llm, p_llm or None, context=f"项目 {p_name} 的 llm")
        p_review_llm = resolve_review_llm(
            review_cfg, p_review_llm_raw or None, context=f"项目 {p_name} 的 review_llm")
        if p_review_llm is not None and review_enabled_for(review_cfg, projects[-1]):
            assert_review_model_distinct(
                p_task_llm, p_review_llm, context=f"项目 {p_name} 的 review")
            # 成员级互斥（2026-12-13）：成员生效模型与审查模型撞名时运行期会
            # 跳过该成员审查。加载期只记 error 不拒启——0.40.x 及更早版本可加载
            # 的旧配置升级后不能因此起不来；看板各保存入口一律拒绝（同名冲突
            # 修复前无法保存任何相关配置），看板项目卡片同步给出 warning。
            # （项目级撞名在上面已拒启，此处只会剩成员级冲突。）
            for msg in iter_project_review_conflicts(
                    llm, review_cfg, agent_profiles, tools, projects[-1]):
                _load_log().error(
                    "审查模型互斥（成员级）：%s（该成员审查将被跳过；请调整其任务模型"
                    "或审查模型，看板保存相关配置时会强制拦截）", msg)

    storage_raw = raw.get("storage_targets") or {}
    if not isinstance(storage_raw, dict):
        raise ValueError("storage_targets 配置必须是字典（键值对）。")
    storage_targets: dict[str, StorageTargetConfig] = {}
    for name, t_raw in storage_raw.items():
        storage_targets[str(name)] = _parse_storage_target(str(name), t_raw)

    backup_raw = raw.get("backup") or {}
    if not isinstance(backup_raw, dict):
        raise ValueError("backup 配置必须是字典（键值对）。")
    backup_cfg = BackupConfig(
        enabled=bool(backup_raw.get("enabled", False)),
        target=str(backup_raw.get("target") or "local"),
        keep_last=max(1, min(int(backup_raw.get("keep_last", 10)), 100)),
        schedule_enabled=bool(backup_raw.get("schedule_enabled", False)),
        schedule_interval=max(1, min(int(backup_raw.get("schedule_interval", 1)), 1000)),
        schedule_unit=str(backup_raw.get("schedule_unit") or "days").lower(),
    )
    if backup_cfg.schedule_unit not in ("hours", "days", "weeks", "months"):
        raise ValueError("backup.schedule_unit 只能是 hours / days / weeks / months")

    archive_raw = raw.get("archive") or {}
    if not isinstance(archive_raw, dict):
        raise ValueError("archive 配置必须是字典（键值对）。")
    archive_cfg = ArchiveConfig(
        enabled=bool(archive_raw.get("enabled", False)),
        target=str(archive_raw.get("target") or "local"),
        include_runs=bool(archive_raw.get("include_runs", False)),
        keep_last=max(1, min(int(archive_raw.get("keep_last", 10)), 100)),
    )
    # 目标引用必须可解析（local 为内置隐含目标）
    resolve_storage_target(storage_targets, backup_cfg.target)
    resolve_storage_target(storage_targets, archive_cfg.target)

    approval_providers = parse_approval_providers(raw.get("approval_providers"))
    approvers = parse_approvers(raw.get("approvers"))
    risk_approval_cfg = parse_risk_approval_config(
        raw.get("risk_approval"), providers=approval_providers,
        approvers=approvers)

    cfg = AppConfig(llm=llm, scheduler=scheduler, logging=logging_cfg,
                    runlog=runlog, budget=budget, resilience=resilience,
                    egress=egress, web=web,
                    update=update, tools=tools, commands=commands, env=env,
                    permissions=permissions, notify=notify, masking=masking_cfg,
                    alerts=alerts_cfg,
                    operation_policy=operation_policy,
                    exec_sandbox=exec_sandbox,
                    transactional_sandbox=transactional_sandbox,
                    code_graph=code_graph,
                    lsp=lsp,
                    replan=replan,
                    mirrors=mirrors,
                    review=review_cfg, subagent=subagent_cfg,
                    local_debug=local_debug_cfg,
                    git=git_cfg, backup=backup_cfg, archive=archive_cfg,
                    approval_providers=approval_providers, approvers=approvers,
                    risk_approval=risk_approval_cfg,
                    task_approval=parse_task_approval_config(raw.get("task_approval")),
                    task_comments=parse_task_comments_config(raw.get("task_comments")),
                    storage_targets=storage_targets, agent_profiles=agent_profiles,
                    harnesses=harnesses,
                    projects=projects, source_path=path.resolve())
    # 厂商配额池是进程级单例：加载即生效（看板保存走 web.py 的同一入口）
    configure_limiter(cfg.subagent.max_parallel, cfg.subagent.adaptive)
    return cfg
