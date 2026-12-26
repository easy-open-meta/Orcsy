"""配置派生解析：模型/审查/工具/权限/命令/预设与项目小组的有效值计算。

由 `orcsy/config.py` 拆出（P1 巨石文件拆分）；纯函数，依赖 `config_schema`，
不读写磁盘。对外统一从 `orcsy.config` 导入。"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import asdict
from typing import Any

from orcsy.config.schema import (
    _LLM_FIELDS,
    _REVIEW_LLM_FIELDS,
    BUILT_IN_ROLES,
    VALID_AGENT_ROLES,
    VALID_TEAM_EXECUTION_MODES,
    AgentProfileConfig,
    CommandsConfig,
    LLMConfig,
    PermissionsConfig,
    ProjectConfig,
    ProjectTeamConfig,
    ReviewConfig,
    TeamMemberConfig,
    ToolsConfig,
)
from orcsy.integrations.harness import HarnessSpec
from orcsy.runtime.model_tiers import normalize_reasoning_effort
from orcsy.runtime.tool_specs import DEFAULT_ALLOWED_COMMANDS, validate_tools_map


def _coerce_llm(data: dict[str, Any], *, require_api_key: bool = False,
                context: str = "llm") -> LLMConfig:
    """把 YAML/JSON 字典映射为 LLMConfig：类型收窄、provider/base_url 值校验、未知键警告。

    全局 llm 与项目专属 llm 绑定共用此入口，保证两路行为一致。
    """
    unknown = sorted(k for k in data if k not in _LLM_FIELDS)
    if unknown:
        print(f"警告：{context} 中存在未知字段（已忽略）：{', '.join(unknown)}")
    provider = str(data.get("provider") or "openai")
    if provider not in ("openai", "anthropic"):
        raise ValueError(
            f"{context}.provider 只能是 openai 或 anthropic（当前：{provider}）。")
    base_url = str(data.get("base_url") or LLMConfig.base_url)
    if not base_url.startswith(("http://", "https://")):
        raise ValueError(
            f"{context}.base_url 必须以 http:// 或 https:// 开头（当前：{base_url}）。")
    reasoning_effort = normalize_reasoning_effort(
        data.get("reasoning_effort"), context=context)
    try:
        # 超时 ≤0（如 -1）归一为 -1 = 不超时（无限等待，靠看板强制停止兜底）；
        # 键缺失/空值回退默认 300
        raw_timeout = data.get("timeout_seconds")
        timeout = 300 if raw_timeout is None else int(raw_timeout)
        if timeout <= 0:
            timeout = -1
        raw_extra = data.get("extra_body") or {}
        if not isinstance(raw_extra, dict):
            raise ValueError(
                f"{context}.extra_body 必须是对象（键值对），当前：{type(raw_extra).__name__}。")
        protocol = str(data.get("tool_protocol") or LLMConfig.tool_protocol)
        if protocol not in ("native", "text"):
            raise ValueError(
                f"{context}.tool_protocol 只能是 native 或 text（当前：{protocol}）。")
        raw_retry = data.get("retry_count", LLMConfig.retry_count)
        if isinstance(raw_retry, bool):
            raise ValueError(f"{context}.retry_count 必须是整数")
        retry_count = int(raw_retry)
        if not 0 <= retry_count <= 19:
            raise ValueError(f"{context}.retry_count 应为 0~19（0 = 不重试）")
        raw_cooldown = data.get("retry_cooldown_seconds",
                                LLMConfig.retry_cooldown_seconds)
        if isinstance(raw_cooldown, bool):
            raise ValueError(f"{context}.retry_cooldown_seconds 必须是整数")
        retry_cooldown = int(raw_cooldown)
        if not 0 <= retry_cooldown <= 3600:
            raise ValueError(
                f"{context}.retry_cooldown_seconds 应为 0~3600 秒（0 = 内置退避）")
        cfg = LLMConfig(
            provider=provider,  # type: ignore[arg-type]
            api_key=str(data.get("api_key") or ""),
            api_key_ref=str(data.get("api_key_ref") or "").strip(),
            base_url=base_url,
            model=str(data.get("model") or LLMConfig.model),
            temperature=float(data.get("temperature", 0.2)),
            max_tokens=int(data.get("max_tokens", 8192)),
            max_context_tokens=int(data.get("max_context_tokens", 131072)),
            enable_thinking=bool(data.get("enable_thinking", False)),
            reasoning_effort=reasoning_effort,
            timeout_seconds=timeout,
            retry_count=retry_count,
            retry_cooldown_seconds=retry_cooldown,
            extra_body=dict(raw_extra),
            tool_protocol=protocol,  # type: ignore[arg-type]
        )
    except (TypeError, ValueError) as e:
        raise ValueError(f"{context} 配置项类型有误：{e}") from e
    if require_api_key and not cfg.api_key and not cfg.api_key_ref:
        raise ValueError(f"{context}.api_key 未配置。")
    return cfg


def resolve_llm(global_llm: LLMConfig, override: dict[str, Any] | None,
                context: str = "llm") -> LLMConfig:
    """解析项目专属模型：override 未写的字段继承全局（部分覆盖语义）。

    override 为 None / 空字典 / 全空值时原样返回全局对象，未绑定项目行为
    与旧版完全一致。字段级继承规则：字符串空或缺失=继承；数值与布尔
    写了即覆盖（数值无「空」概念）。
    """
    if not override:
        return global_llm
    merged: dict[str, Any] = asdict(global_llm)
    # 项目/预设只给 api_key_ref 时不得继承全局明文 key；只给 api_key 时
    # 也不得把全局 ref 带进结果（显式 key 优先）。
    if override.get("api_key_ref") and not override.get("api_key"):
        merged["api_key"] = ""
    if override.get("api_key") and not override.get("api_key_ref"):
        merged["api_key_ref"] = ""
    applied = False
    for key in _LLM_FIELDS:
        value = override.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        merged[key] = value
        applied = True
    if not applied:
        return global_llm  # 全空绑定等价于未绑定：保持对象同一性
    result = _coerce_llm(merged, require_api_key=False, context=context)
    from orcsy.security.secret_store import resolve_llm_secret
    return resolve_llm_secret(result)


def normalize_llm_override(data: dict[str, Any]) -> dict[str, Any]:
    """清洗项目 llm 绑定字典：仅保留已知字段、丢弃空值；返回空字典=无有效绑定。

    供 Web 保存路径使用——未知键直接丢弃（_coerce_llm 只在读取/解析时警告，
    存盘就不该再保留脏数据反复触发警告）。
    """
    return {
        k: data[k] for k in _LLM_FIELDS
        if k in data and data[k] is not None
        and not (isinstance(data[k], str) and not data[k].strip())
    }


def resolve_review_llm(global_review: ReviewConfig,
                       override: dict[str, Any] | None,
                       context: str = "review.llm") -> LLMConfig | None:
    """解析生效审查模型：override 未写的字段继承全局 review.llm（部分覆盖语义）。

    两级都未配置 → None（=审查未启用）；override 全空值也等价于未配置。
    override 含任何有效字段但全局未配置模型时，以 override 重建（api_key
    允许为空，校验交给 resolve 之后的互斥检查与实际调用）。
    """
    if not override:
        return global_review.llm
    merged: dict[str, Any] = asdict(global_review.llm) if global_review.llm \
        else asdict(LLMConfig())
    if override.get("api_key_ref") and not override.get("api_key"):
        merged["api_key"] = ""
    if override.get("api_key") and not override.get("api_key_ref"):
        merged["api_key_ref"] = ""
    applied = False
    for key in _REVIEW_LLM_FIELDS:
        value = override.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        merged[key] = value
        applied = True
    if not applied:
        return global_review.llm
    result = _coerce_llm(merged, require_api_key=False, context=context)
    from orcsy.security.secret_store import resolve_llm_secret
    return resolve_llm_secret(result)


def normalize_review_llm(data: dict[str, Any]) -> dict[str, Any]:
    """清洗项目 review_llm 绑定字典（同 normalize_llm_override 语义）。"""
    return normalize_llm_override(data)


def resolve_review_rounds(review_cfg: ReviewConfig, project: ProjectConfig) -> int:
    """生效返工上限：项目 review_max_rounds 覆盖优先，None = 跟随全局默认。

    两级值都在加载期校验过范围（1~10），此处不重复校验。
    """
    if project.review_max_rounds is not None:
        return project.review_max_rounds
    return review_cfg.max_review_rounds


def review_model_normalized(model: str) -> str:
    """模型名规范化（互斥判重用）：strip + casefold——同名模型经不同
    base_url 部署仍是同一模型，不得自审自批。"""
    return (model or "").strip().casefold()


def assert_review_model_distinct(task_llm: LLMConfig | None,
                                 review_llm: LLMConfig | None,
                                 context: str = "review") -> None:
    """校验生效审查模型与生效任务模型不是同一个（需求硬约束 R4）。

    任一未配置直接通过（未配置审查模型 = 审查未启用，无冲突可言）。
    """
    if task_llm is None or review_llm is None:
        return
    if review_model_normalized(task_llm.model) == review_model_normalized(review_llm.model):
        raise ValueError(
            f"{context}: 审查模型不能与任务模型相同（{review_llm.model}）。"
            f"请为审查 agent 配置一个不同的模型。")


def review_enabled_for(review_cfg: ReviewConfig, project: ProjectConfig) -> bool:
    """生效审查开关：项目 review_enabled 覆盖优先，None = 跟随全局。

    注意：开关开着但未配置审查模型时仍不审查（审查未启用态），
    调用方须同时检查 resolve_review_llm 的结果。
    """
    if project.review_enabled is not None:
        return project.review_enabled
    return review_cfg.enabled


def _expand_tools_map(m: dict[str, bool] | None) -> dict[str, bool]:
    """把可能含工具组名（如 browser、dev_server）的 map 展开为扁平的工具名映射。"""
    if not m:
        return {}
    from orcsy.tools import TOOL_GROUPS
    out: dict[str, bool] = {}
    # 先展开组名
    for k, v in m.items():
        if k in TOOL_GROUPS:
            for tool_name in TOOL_GROUPS[k]:
                out[tool_name] = bool(v)
    # 单工具名覆盖（优先级高于组名）
    for k, v in m.items():
        if k not in TOOL_GROUPS:
            out[k] = bool(v)
    return out


def resolve_tools(global_tools: ToolsConfig,
                  override: dict[str, bool] | None) -> dict[str, bool]:
    """解析项目生效的工具开关：项目覆盖逐项合并到全局之上（部分覆盖语义），支持工具组名展开。"""
    from orcsy.tools import TOOL_GROUPS
    has_groups = any(k in TOOL_GROUPS for k in global_tools.enabled)
    if not override and not has_groups:
        return global_tools.enabled
    g_expanded = _expand_tools_map(global_tools.enabled)
    if not override:
        return g_expanded
    p_expanded = _expand_tools_map(override)
    return {**g_expanded, **p_expanded}


def resolve_permission_mode(global_perms: PermissionsConfig,
                            project: ProjectConfig) -> str:
    """项目生效的访问权限模式：项目覆盖优先，None = 跟随全局。"""
    return project.permission_mode or global_perms.mode


def resolve_commands(global_cfg: CommandsConfig,
                     project: ProjectConfig) -> list[str]:
    """解析项目生效的命令白名单。

    项目 allowed_commands 显式列表 = 整表替换（历史语义不变）；None = 默认
    白名单剔除全局禁用项后的列表。
    """
    if project.allowed_commands is not None:
        return list(project.allowed_commands)
    disabled = {k for k, v in global_cfg.enabled.items() if not v}
    if not disabled:
        return list(DEFAULT_ALLOWED_COMMANDS)
    return [c for c in DEFAULT_ALLOWED_COMMANDS if c not in disabled]


def validate_web_security(host: str, auth_password: str,
                          context: str = "web",
                          api_keys: list[str] | None = None) -> None:
    """非回环绑定必须配置登录密码或 API Key（安全审计 2026-11-04 M1）。

    看板含全盘文件浏览、任务写档与 Agent 启停控制，把无鉴权的服务暴露到
    局域网等同把机器交给同网段任何人——host 非回环时拒绝（而非仅告警，
    托盘应用里告警几乎不会被看到）。三条配置入口（配置文件加载 / 看板保存 /
    CLI --host 覆盖）都须经过本守卫。
    """
    h = (host or "127.0.0.1").strip().lower()
    try:
        loopback = h == "localhost" or ipaddress.ip_address(h).is_loopback
    except ValueError:
        loopback = False  # 无法解析的主机名一律按非回环从严处理
    has_auth = bool((auth_password or "").strip()) or bool(api_keys and any(str(k).strip() for k in api_keys))
    if not loopback and not has_auth:
        raise ValueError(
            f"{context}: web.host 绑定到非回环地址（{host}）时必须设置 web.auth_password "
            f"登录密码或 web.api_keys 访问密钥。请设置凭据，或将 host 改回 127.0.0.1（仅本机访问）。")


_SAFE_ID_RE = re.compile(r"^[\w][\w\-]{0,40}$")


def validate_agent_profiles(
    data: object,
    global_llm: LLMConfig,
    context: str = "agent_profiles",
) -> dict[str, AgentProfileConfig]:
    """解析并校验全局 Agent 角色预设池。"""
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{context} 必须是「预设 ID: 配置字典」的映射")

    out: dict[str, AgentProfileConfig] = {}
    for raw_id, item in data.items():
        pid = str(raw_id).strip()
        if not _SAFE_ID_RE.fullmatch(pid):
            raise ValueError(f"{context} 含非法预设 ID：{pid!r}（仅允许字母/数字/下划线/连字符）")
        if not isinstance(item, dict):
            raise ValueError(f"{context}.{pid} 必须是字典")

        role = str(item.get("role") or (pid if pid in VALID_AGENT_ROLES else "custom")).strip().lower()
        if role not in VALID_AGENT_ROLES:
            raise ValueError(
                f"{context}.{pid}.role 只能是 {' / '.join(VALID_AGENT_ROLES)}（当前：{role}）"
            )
        name = str(item.get("name") or BUILT_IN_ROLES[role]["label"]).strip()
        description = str(item.get("description") or BUILT_IN_ROLES[role]["description"]).strip()

        llm_raw = item.get("llm")
        if llm_raw is not None and not isinstance(llm_raw, dict):
            raise ValueError(f"{context}.{pid}.llm 必须是字典或 null")
        p_llm = normalize_llm_override(llm_raw) or None if isinstance(llm_raw, dict) else None
        if p_llm:
            resolve_llm(global_llm, p_llm, context=f"{context}.{pid}.llm")

        tools_raw = item.get("tools")
        p_tools = validate_tools_map(tools_raw, context=f"{context}.{pid}.tools") or None \
            if tools_raw is not None else None

        turns_raw = item.get("max_turns")
        max_turns = None
        if turns_raw is not None and turns_raw != "":
            try:
                max_turns = int(turns_raw)
            except (TypeError, ValueError) as e:
                raise ValueError(f"{context}.{pid}.max_turns 必须是整数：{e}") from e
            if max_turns != -1 and not (5 <= max_turns <= 200):
                raise ValueError(f"{context}.{pid}.max_turns 应为 5~200 或 -1（当前：{max_turns}）")

        prod_raw = item.get("produces_code")
        if prod_raw is not None and not isinstance(prod_raw, bool):
            raise ValueError(f"{context}.{pid}.produces_code 必须是布尔值或 null")

        out[pid] = AgentProfileConfig(
            id=pid,
            name=name,
            role=role,
            description=description,
            llm=p_llm,
            tools=p_tools,
            max_turns=max_turns,
            produces_code=prod_raw,
            allow_test_scripts=bool(item.get("allow_test_scripts", False)),
            extra_prompt=str(item.get("extra_prompt") or "").strip(),
        )
    return out


def validate_project_team(
    data: object,
    profiles: dict[str, AgentProfileConfig],
    global_llm: LLMConfig,
    context: str = "team",
    harnesses: dict[str, HarnessSpec] | None = None,
) -> ProjectTeamConfig | None:
    """解析并校验项目级小组编排配置。"""
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ValueError(f"{context} 配置必须是字典")

    enabled = bool(data.get("enabled", False))
    exec_mode = str(data.get("execution_mode") or "parallel_worktree").strip().lower()
    if exec_mode not in VALID_TEAM_EXECUTION_MODES:
        raise ValueError(
            f"{context}.execution_mode 只能是 {' / '.join(VALID_TEAM_EXECUTION_MODES)}（当前：{exec_mode}）"
        )
    try:
        max_qa = int(data.get("max_qa_rounds", 3))
        max_split = int(data.get("max_split_depth", 1))
        max_chain = int(data.get("max_chain_steps_per_cycle", 10))
    except (TypeError, ValueError) as e:
        raise ValueError(f"{context} 数值字段有误：{e}") from e
    if max_qa != -1 and not (1 <= max_qa <= 100):
        raise ValueError(
            f"{context}.max_qa_rounds 应为 -1（不设上限）或 1~100（当前：{max_qa}）")
    if not (1 <= max_split <= 5):
        raise ValueError(f"{context}.max_split_depth 应为 1~5（当前：{max_split}）")
    if not (1 <= max_chain <= 50):
        raise ValueError(f"{context}.max_chain_steps_per_cycle 应为 1~50（当前：{max_chain}）")

    fallback_role = str(data.get("fallback_role") or "").strip()
    members_raw = data.get("members") or []
    if not isinstance(members_raw, list):
        raise ValueError(f"{context}.members 必须是列表")

    members: list[TeamMemberConfig] = []
    seen_ids: set[str] = set()
    for i, item in enumerate(members_raw):
        if not isinstance(item, dict):
            raise ValueError(f"{context}.members[{i}] 必须是字典")
        mid = str(item.get("id") or "").strip()
        if not _SAFE_ID_RE.fullmatch(mid):
            raise ValueError(f"{context}.members[{i}].id 不合法：{mid!r}")
        if mid in seen_ids:
            raise ValueError(f"{context}.members 存在重复成员 ID：{mid!r}")
        seen_ids.add(mid)

        prof_key = str(item.get("profile") or "").strip()
        if prof_key and prof_key not in profiles:
            raise ValueError(f"{context}.members.{mid} 引用了不存在的全局预设：{prof_key!r}")

        m_role = str(item.get("role") or "").strip().lower()
        if m_role and m_role not in VALID_AGENT_ROLES:
            raise ValueError(
                f"{context}.members.{mid}.role 只能是 {' / '.join(VALID_AGENT_ROLES)}（当前：{m_role}）"
            )

        llm_raw = item.get("llm")
        if llm_raw is not None and not isinstance(llm_raw, dict):
            raise ValueError(f"{context}.members.{mid}.llm 必须是字典或 null")
        m_llm = normalize_llm_override(llm_raw) or None if isinstance(llm_raw, dict) else None
        if m_llm:
            resolve_llm(global_llm, m_llm, context=f"{context}.members.{mid}.llm")

        tools_raw = item.get("tools")
        m_tools = validate_tools_map(tools_raw, context=f"{context}.members.{mid}.tools") or None \
            if tools_raw is not None else None

        turns_raw = item.get("max_turns")
        m_turns = None
        if turns_raw is not None and turns_raw != "":
            try:
                m_turns = int(turns_raw)
            except (TypeError, ValueError) as e:
                raise ValueError(f"{context}.members.{mid}.max_turns 必须是整数：{e}") from e
            if m_turns != -1 and not (5 <= m_turns <= 200):
                raise ValueError(f"{context}.members.{mid}.max_turns 应为 5~200 或 -1")

        prod_raw = item.get("produces_code")
        if prod_raw is not None and not isinstance(prod_raw, bool):
            raise ValueError(f"{context}.members.{mid}.produces_code 必须是布尔值或 null")

        allow_ts_raw = item.get("allow_test_scripts")
        if allow_ts_raw is not None and not isinstance(allow_ts_raw, bool):
            raise ValueError(f"{context}.members.{mid}.allow_test_scripts 必须是布尔值或 null")

        m_runner = str(item.get("runner") or "").strip().lower()
        if m_runner not in ("", "builtin", "external"):
            raise ValueError(
                f"{context}.members.{mid}.runner 只能是 builtin / external（当前：{m_runner}）")
        m_harness = str(item.get("harness") or "").strip()
        if m_runner == "external":
            if not m_harness:
                raise ValueError(f"{context}.members.{mid} 选择 external 时必须配置 harness")
            if m_harness not in (harnesses or {}):
                raise ValueError(
                    f"{context}.members.{mid}.harness 引用了不存在的注册项：{m_harness!r}")
        elif m_harness:
            raise ValueError(
                f"{context}.members.{mid}.harness 仅在 runner=external 时可用")

        members.append(TeamMemberConfig(
            id=mid,
            profile=prof_key,
            enabled=bool(item.get("enabled", True)),
            name=str(item.get("name") or "").strip(),
            role=m_role,
            description=str(item.get("description") or "").strip(),
            llm=m_llm,
            tools=m_tools,
            max_turns=m_turns,
            produces_code=prod_raw,
            allow_test_scripts=allow_ts_raw,
            extra_prompt=str(item.get("extra_prompt") or "").strip(),
            runner=m_runner,
            harness=m_harness,
        ))

    if enabled and not any(m.enabled for m in members):
        raise ValueError(f"{context} 已启用小组模式，但没有任何已启用的成员")

    return ProjectTeamConfig(
        enabled=enabled,
        execution_mode=exec_mode,
        max_qa_rounds=max_qa,
        max_split_depth=max_split,
        chain_within_cycle=bool(data.get("chain_within_cycle", True)),
        max_chain_steps_per_cycle=max_chain,
        fallback_role=fallback_role,
        members=members,
    )


def resolve_team_member(
    member: TeamMemberConfig,
    profiles: dict[str, AgentProfileConfig],
    global_llm: LLMConfig,
    global_tools: ToolsConfig,
    project: ProjectConfig,
) -> dict[str, Any]:
    """解析单个项目小组成员的生效配置（LLM / 工具集 / 角色类型 / 代码产出标识）。"""
    prof = profiles.get(member.profile) if member.profile else None
    eff_role = (
        member.role
        or (prof.role if prof else "")
        or (member.id if member.id in VALID_AGENT_ROLES else "custom")
    )
    if eff_role not in BUILT_IN_ROLES:
        eff_role = "custom"
    role_meta = BUILT_IN_ROLES[eff_role]

    name = member.name or (prof.name if prof else "") or role_meta["label"]
    description = member.description or (prof.description if prof else "") or role_meta["description"]

    # 模型继承链：全局 llm → 项目 llm → 预设 profile.llm → 成员 member.llm
    proj_llm = resolve_llm(global_llm, project.llm, context=f"项目 {project.name} 的 llm")
    prof_llm = resolve_llm(proj_llm, prof.llm, context=f"预设 {prof.id} 的 llm") if (prof and prof.llm) else proj_llm
    eff_llm = resolve_llm(prof_llm, member.llm, context=f"成员 {member.id} 的 llm") if member.llm else prof_llm

    allow_test_scripts = (
        member.allow_test_scripts
        if member.allow_test_scripts is not None
        else (prof.allow_test_scripts if prof else False)
    )

    if member.produces_code is not None:
        produces_code = bool(member.produces_code)
    elif prof and prof.produces_code is not None:
        produces_code = bool(prof.produces_code)
    elif eff_role == "qa":
        produces_code = bool(allow_test_scripts)
    else:
        produces_code = bool(role_meta["produces_code"])

    # 工具集叠加：项目基底工具 → 角色默认工具 → QA 脚本写开关 → 预设覆盖 → 成员覆盖
    eff_tools = dict(_expand_tools_map(resolve_tools(global_tools, project.tools)))
    eff_tools.update(_expand_tools_map(role_meta.get("default_tools")))
    if eff_role == "qa" and allow_test_scripts:
        for tname in ("write_file", "edit_file", "multi_edit", "delete_file", "move_file"):
            eff_tools[tname] = True
    if prof and prof.tools:
        eff_tools.update(_expand_tools_map(prof.tools))
    if member.tools:
        eff_tools.update(_expand_tools_map(member.tools))

    max_turns = (
        member.max_turns
        or (prof.max_turns if prof else None)
        or role_meta.get("default_max_turns")
        or project.max_agent_turns
    )
    extra_parts = [p for p in ((prof.extra_prompt if prof else ""), member.extra_prompt) if p]
    eff_runner = member.runner or project.runner
    eff_harness = member.harness or project.harness
    if eff_runner == "external" and not produces_code:
        # 只读/验证角色（PM、默认 QA 等）不走外部编码器，避免把规划/评审交给 CLI
        eff_runner, eff_harness = "builtin", ""
    return {
        "id": member.id,
        "role": eff_role,
        "name": name,
        "icon": role_meta.get("icon", "smart_toy"),
        "description": description,
        "enabled": member.enabled,
        "profile": member.profile,
        "llm": eff_llm,
        "tools": eff_tools,
        "max_turns": int(max_turns),
        "produces_code": produces_code,
        "allow_test_scripts": bool(allow_test_scripts),
        "extra_prompt": "\n".join(extra_parts),
        "runner": eff_runner,
        "harness": eff_harness,
    }


def resolve_project_team_members(
    project: ProjectConfig,
    profiles: dict[str, AgentProfileConfig],
    global_llm: LLMConfig,
    global_tools: ToolsConfig,
) -> dict[str, dict[str, Any]]:
    """返回项目已启用小组成员的 {member_id: resolved_dict}（未启用小组返回空）。"""
    if not project.team or not project.team.enabled:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for m in project.team.members:
        if not m.enabled:
            continue
        out[m.id] = resolve_team_member(m, profiles, global_llm, global_tools, project)
    return out


def iter_project_review_conflicts(
    global_llm: LLMConfig,
    review_cfg: ReviewConfig,
    profiles: dict[str, AgentProfileConfig],
    global_tools: ToolsConfig,
    project: ProjectConfig,
) -> list[str]:
    """项目内审查模型互斥冲突清单（空列表 = 无冲突）。

    与运行期守卫（agent.py 构造时逐成员比对）同源：除项目级生效任务模型外，
    小组每个启用成员的生效任务模型（全局 → 项目 → 预设 → 成员 继承链）也逐一
    比对——成员撞名会让该成员审查在运行期被跳过，保存/看板必须同源拦截。
    审查未配置模型或开关未生效时无冲突可言，返回空。
    """
    eff_review = resolve_review_llm(review_cfg, project.review_llm,
                                    context=f"项目 {project.name} 的 review_llm")
    if eff_review is None or not review_enabled_for(review_cfg, project):
        return []
    checks: list[tuple[str, LLMConfig | None]] = [
        (f"项目 {project.name} 的 review",
         resolve_llm(global_llm, project.llm,
                     context=f"项目 {project.name} 的 llm")),
    ]
    for mid, m in resolve_project_team_members(
            project, profiles, global_llm, global_tools).items():
        checks.append((f"项目 {project.name} 成员 {mid} 的 review", m["llm"]))
    conflicts: list[str] = []
    for ctx, task_llm in checks:
        try:
            assert_review_model_distinct(task_llm, eff_review, context=ctx)
        except ValueError as e:
            conflicts.append(str(e))
    return conflicts

__all__ = [
    "_SAFE_ID_RE",
    "_coerce_llm",
    "_expand_tools_map",
    "assert_review_model_distinct",
    "iter_project_review_conflicts",
    "normalize_llm_override",
    "normalize_review_llm",
    "resolve_commands",
    "resolve_llm",
    "resolve_permission_mode",
    "resolve_project_team_members",
    "resolve_review_llm",
    "resolve_review_rounds",
    "resolve_team_member",
    "resolve_tools",
    "review_enabled_for",
    "review_model_normalized",
    "validate_agent_profiles",
    "validate_project_team",
    "validate_web_security",
]
