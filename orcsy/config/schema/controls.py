"""安全与执行控制配置（脱敏/工具/命令/权限/沙箱/代码图/LSP/重规划）。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from orcsy.config.schema.projects import ProjectConfig
from orcsy.security.approvals import PERMISSION_MODES
from orcsy.tasks.transaction import VALID_ROLLBACK_ON


@dataclass
class MaskingConfig:
    """数据脱敏配置：密码、密钥等敏感信息发送模型厂商前在本地掩除（详见 docs/design-data-masking.md）。

    处理只在内存中进行：不写临时文件、不进日志；任务级映射随任务结束清除。
    高置信规则只匹配格式自证敏感的令牌（sk-/ghp_/JWT/PEM 私钥块等），默认开；
    键值对增强规则（api_key=xxx 等）误伤面大（文档示例/测试夹具），默认关。
    """

    enabled: bool = True           # 总开关（false = 完全透传，零开销路径）
    enhanced_rules: bool = False   # 键值对增强规则（key 保留 value 掩除）
    custom_patterns: list[str] = field(default_factory=list)  # 自定义正则（整段匹配替换）


MAX_MASKING_PATTERNS = 20       # 自定义正则条数上限（防配置膨胀）


MAX_MASKING_PATTERN_LEN = 500   # 单条正则长度上限（防灾难性回溯的大而全写法）


def validate_masking_patterns(data: object, context: str = "masking.custom_patterns") -> list[str]:
    """校验自定义脱敏正则列表：条数/长度受限，且必须可编译（加载期即暴露写错）。"""
    if data is None:
        return []
    if not isinstance(data, (list, tuple)):
        raise ValueError(f"{context} 必须是正则字符串列表。")
    out: list[str] = []
    for i, item in enumerate(data, 1):
        raw = str(item or "").strip()
        if not raw:
            continue
        if len(raw) > MAX_MASKING_PATTERN_LEN:
            raise ValueError(
                f"{context} 第 {i} 条正则超过 {MAX_MASKING_PATTERN_LEN} 字符（当前 {len(raw)}）")
        try:
            re.compile(raw)
        except re.error as e:
            raise ValueError(f"{context} 第 {i} 条正则无法编译：{e}") from None
        if raw not in out:
            out.append(raw)
    if len(out) > MAX_MASKING_PATTERNS:
        raise ValueError(f"{context} 最多 {MAX_MASKING_PATTERNS} 条（当前 {len(out)}）")
    return out


@dataclass
class ToolsConfig:
    """全局 Agent 工具开关：{工具名: bool}，未列出的工具默认启用。

    finish 是任务循环的协议工具，不在可配置范围内（validate_tools_map 拒绝）。
    项目级 ProjectConfig.tools 按工具名逐项覆盖这里的值。
    """

    enabled: dict[str, bool] = field(default_factory=dict)


@dataclass
class CommandsConfig:
    """全局命令白名单开关：{命令: bool}，未列出的默认启用。

    值域是 DEFAULT_ALLOWED_COMMANDS（默认白名单）的成员；置 false 的命令从
    默认白名单移除（run_command 直接拒绝）。项目级 allowed_commands 语义不变：
    显式列表整表替换、None 跟随全局（resolve_commands 解析）。
    """

    enabled: dict[str, bool] = field(default_factory=dict)


@dataclass
class EnvConfig:
    """注入 Agent 子进程（run_command）的自定义环境变量。

    典型用途：网络代理与国内镜像——HTTP_PROXY/HTTPS_PROXY、GOPROXY=
    https://goproxy.cn,direct（Go 模块）、npm config registry（Node）、
    PIP_INDEX_URL（Python）。键名校验为合法环境变量名；OS 常规安全变量
    （PATH/SYSTEMROOT 等由程序维护，不在此覆盖）。
    """

    vars: dict[str, str] = field(default_factory=dict)
    # 任务启动时把扫描到的缺失工具目录追加写入用户 PATH（HKCU，只增不删、
    # 写前备份）。默认关：这是系统级持久修改，由用户在看板显式开启
    path_autofix: bool = False


def validate_env_vars(data: object, context: str = "env") -> dict[str, str]:
    """校验 env.vars：键必须像环境变量名（大写字母/数字/下划线开头），值转字符串。"""
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{context} 必须是「变量名: 值」的键值对")
    out: dict[str, str] = {}
    for key, value in data.items():
        name = str(key).strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError(f"{context} 含非法变量名：{name}")
        if name.upper() in ("PATH", "SYSTEMROOT", "COMSPEC", "WINDIR"):
            raise ValueError(f"{context} 不允许覆盖 {name}（由程序维护）")
        out[name] = str(value)
    return out


@dataclass
class PermissionsConfig:
    """全局访问权限：Agent 敏感操作的人工审批策略。

    mode 三档（详见 orcsy/approvals.py）：ask_on_change 变更前询问 /
    autonomous 自主模式（仅高风险询问）/ full_access 完全访问（默认，不询问）。
    timeout_minutes：审批挂起超时，到期自动拒绝（防无人值守时任务永久挂起）。
    """

    mode: str = "full_access"
    timeout_minutes: int = 30


OPERATION_RISKS = ("read", "test", "local_write", "commit", "merge", "deploy")


OPERATION_DECISIONS = ("allow", "ask", "deny")


_OPERATION_DEFAULT_RULES = {
    "read": "allow", "test": "allow", "local_write": "allow",
    "commit": "ask", "merge": "ask", "deploy": "deny",
}


@dataclass
class OperationPolicyConfig:
    """操作级风险策略（SEC-02）：按风险档决定 allow / ask / deny。

    默认关闭；启用后 deny 规则优先于任何 allow，commit/merge 默认询问，
    deploy 默认拒绝。策略独立于 permissions.mode（full_access 也不绕过 deny）。
    """

    enabled: bool = False
    rules: dict[str, str] = field(default_factory=lambda: dict(_OPERATION_DEFAULT_RULES))
    deny_patterns: list[str] = field(default_factory=list)


@dataclass
class TransactionalSandboxConfig:
    """任务级事务沙盒（SEC-01 MVP）：worktree 文件回滚 + 临时服务记录。

    首版只支持 worktree 模式；rollback_on 取 cancelled / execution_error /
    security_violation。审查/CI/质量门失败默认不回滚，保留成果供返工。
    """

    enabled: bool = False
    mode: str = "worktree"
    rollback_on: list[str] = field(
        default_factory=lambda: ["cancelled", "execution_error"])


def validate_transactional_sandbox(raw: Any) -> TransactionalSandboxConfig:
    """校验 transactional_sandbox 配置；首版只允许 worktree 模式。"""
    if raw is None:
        return TransactionalSandboxConfig()
    if not isinstance(raw, dict):
        raise ValueError("transactional_sandbox 必须是字典")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("transactional_sandbox.enabled 必须是布尔值")
    mode = str(raw.get("mode") or "worktree").strip().lower()
    if mode != "worktree":
        raise ValueError("transactional_sandbox.mode 首版只支持 worktree")
    rollback_raw = raw.get("rollback_on", ["cancelled", "execution_error"])
    if not isinstance(rollback_raw, list):
        raise ValueError("transactional_sandbox.rollback_on 必须是字符串数组")
    rollback_on: list[str] = []
    for item in rollback_raw:
        value = str(item or "").strip()
        if value not in VALID_ROLLBACK_ON:
            raise ValueError(
                f"transactional_sandbox.rollback_on 只能是 "
                f"{' / '.join(VALID_ROLLBACK_ON)}（当前：{value!r}）")
        if value not in rollback_on:
            rollback_on.append(value)
    if len(rollback_on) > 10:
        raise ValueError("transactional_sandbox.rollback_on 最多 10 项")
    return TransactionalSandboxConfig(enabled=enabled, mode=mode,
                                      rollback_on=rollback_on)


@dataclass
class CodeGraphConfig:
    """代码图谱索引（CTX-01）：按任务惰性建立文件/符号/导入索引。

    默认关闭；开启后 Agent 可用 code_map 工具先锁定候选文件再读取。
    索引只读、可重建，超限截断并降级为路径索引。
    """

    enabled: bool = False
    max_files: int = 5000
    max_file_kb: int = 512


def validate_code_graph(raw: Any) -> CodeGraphConfig:
    """校验 code_graph 配置；文件数/大小上限越界加载期报错。"""
    if raw is None:
        return CodeGraphConfig()
    if not isinstance(raw, dict):
        raise ValueError("code_graph 必须是字典（enabled / max_files / max_file_kb）")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("code_graph.enabled 必须是布尔值")
    try:
        max_files = int(raw.get("max_files", 5000))
        max_kb = int(raw.get("max_file_kb", 512))
    except (TypeError, ValueError) as e:
        raise ValueError(f"code_graph 上限必须是整数：{e}") from e
    if not (100 <= max_files <= 20000):
        raise ValueError("code_graph.max_files 应为 100~20000")
    if not (16 <= max_kb <= 4096):
        raise ValueError("code_graph.max_file_kb 应为 16~4096")
    return CodeGraphConfig(enabled=enabled, max_files=max_files, max_file_kb=max_kb)


def validate_code_graph_override(raw: Any, *, context: str) -> dict[str, Any] | None:
    """校验项目级 code_graph 部分覆盖；空/None 返回 None。"""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"{context} 必须是字典（enabled / max_files / max_file_kb）")
    allowed = {k: raw[k] for k in ("enabled", "max_files", "max_file_kb") if k in raw}
    if not allowed:
        return None
    # 用全局默认补齐后校验；只返回用户显式给出的键，保存时保持最小配置
    merged = {"enabled": False, "max_files": 5000, "max_file_kb": 512, **allowed}
    checked = validate_code_graph(merged)
    out: dict[str, Any] = {}
    if "enabled" in allowed:
        out["enabled"] = checked.enabled
    if "max_files" in allowed:
        out["max_files"] = checked.max_files
    if "max_file_kb" in allowed:
        out["max_file_kb"] = checked.max_file_kb
    return out or None


def resolve_code_graph(global_cfg: CodeGraphConfig,
                       project: ProjectConfig) -> CodeGraphConfig:
    """全局 code_graph + 项目级部分覆盖 → 生效配置。"""
    over = getattr(project, "code_graph", None)
    if not over:
        return global_cfg
    merged = {"enabled": global_cfg.enabled,
              "max_files": global_cfg.max_files,
              "max_file_kb": global_cfg.max_file_kb}
    merged.update(over)
    return validate_code_graph(merged)


@dataclass
class LspConfig:
    """LSP semantic layer (optional): multilspy + per-language servers.

    Default off: language servers spawn processes and may execute project code;
    enable only for trusted projects. ``languages`` limits which servers may be
    started (empty = let multilspy decide by file suffix).
    """

    enabled: bool = False
    timeout_seconds: int = 20
    max_results: int = 100
    languages: list[str] = field(default_factory=lambda: ["python"])


LSP_LANGUAGES = ("python", "typescript", "javascript", "go", "rust", "java",
                 "csharp", "cpp", "php", "ruby", "kotlin", "dart", "elixir")


def validate_lsp(raw: Any) -> LspConfig:
    """Validate global lsp config; keep defaults for old configs."""
    if raw is None:
        return LspConfig()
    if not isinstance(raw, dict):
        raise ValueError("lsp 必须是字典（enabled / timeout_seconds / max_results / languages）")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("lsp.enabled 必须是布尔值")
    try:
        timeout = int(raw.get("timeout_seconds", 20))
        max_results = int(raw.get("max_results", 100))
    except (TypeError, ValueError) as e:
        raise ValueError(f"lsp 数值字段不合法：{e}") from e
    if not 5 <= timeout <= 300:
        raise ValueError("lsp.timeout_seconds 应为 5~300")
    if not 1 <= max_results <= 500:
        raise ValueError("lsp.max_results 应为 1~500")
    langs_raw = raw.get("languages", ["python"])
    if not isinstance(langs_raw, list):
        raise ValueError("lsp.languages 必须是语言名数组")
    languages: list[str] = []
    for item in langs_raw:
        lang = str(item or "").strip().lower()
        if lang not in LSP_LANGUAGES:
            raise ValueError(f"lsp.languages 包含不支持的语言：{lang!r}")
        if lang not in languages:
            languages.append(lang)
    return LspConfig(enabled=enabled, timeout_seconds=timeout,
                     max_results=max_results, languages=languages)


@dataclass
class ReplanConfig:
    """动态重规划（ORC-01）：计划快照 + 触发条件 + 次数上限。默认关闭。"""

    enabled: bool = False
    max_replans: int = 2
    time_multiplier: float = 2.0


def validate_replan(raw: Any) -> ReplanConfig:
    """校验 replan 配置；次数/倍数越界加载期报错。"""
    if raw is None:
        return ReplanConfig()
    if not isinstance(raw, dict):
        raise ValueError("replan 必须是字典（enabled / max_replans / time_multiplier）")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("replan.enabled 必须是布尔值")
    try:
        max_replans = int(raw.get("max_replans", 2))
        multiplier = float(raw.get("time_multiplier", 2.0))
    except (TypeError, ValueError) as e:
        raise ValueError(f"replan 数值字段不合法：{e}") from e
    if not 1 <= max_replans <= 10:
        raise ValueError("replan.max_replans 应为 1~10")
    if not 1.0 <= multiplier <= 10.0:
        raise ValueError("replan.time_multiplier 应为 1.0~10.0")
    return ReplanConfig(enabled=enabled, max_replans=max_replans,
                        time_multiplier=multiplier)


def validate_replan_override(raw: Any, *, context: str) -> dict[str, Any] | None:
    """校验项目级 replan 部分覆盖；空/None 返回 None。"""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"{context} 必须是字典（enabled / max_replans / time_multiplier）")
    allowed = {k: raw[k] for k in ("enabled", "max_replans", "time_multiplier")
               if k in raw}
    if not allowed:
        return None
    merged = {"enabled": False, "max_replans": 2, "time_multiplier": 2.0, **allowed}
    checked = validate_replan(merged)
    out: dict[str, Any] = {}
    if "enabled" in allowed:
        out["enabled"] = checked.enabled
    if "max_replans" in allowed:
        out["max_replans"] = checked.max_replans
    if "time_multiplier" in allowed:
        out["time_multiplier"] = checked.time_multiplier
    return out or None


def resolve_replan(global_cfg: ReplanConfig,
                   project: ProjectConfig) -> ReplanConfig:
    """全局 replan + 项目级部分覆盖 → 生效配置。"""
    over = getattr(project, "replan", None)
    if not over:
        return global_cfg
    merged = {"enabled": global_cfg.enabled,
              "max_replans": global_cfg.max_replans,
              "time_multiplier": global_cfg.time_multiplier}
    merged.update(over)
    return validate_replan(merged)


@dataclass
class WindowsSandboxConfig:
    """Windows 本地执行沙箱（SEC-06，默认关闭）。

    仅在 Windows 原生、未配置 Runner 时生效；Runner 优先。两种隔离身份：
    ``appcontainer``（默认）用 AppContainer SID 启动，无网络能力；
    ``localuser`` 用低权限本地用户（每 run 重置随机密码）启动。
    项目目录授予 Modify，工具链目录授予 Read+Execute。需要
    ``SeAssignPrimaryTokenPrivilege``（通常以管理员运行 Orcsy）；无法启用时
    fail closed，绝不回退为同用户直接执行。
    网络三档：off（默认无网络）/ full（完全放行）/ allowlist（按域名/端口
    经 WFP 过滤；域名在命令启动时由宿主解析一次）。
    """

    enabled: bool = False
    profile: str = "OrcsySandbox"
    grant_project_acl: bool = True
    grant_paths: list[str] = field(default_factory=list)
    job_memory_mb: int = 0          # 0 = 不限制单进程内存
    job_process_limit: int = 0      # 0 = 不限制活动进程数
    mode: str = "appcontainer"      # appcontainer | localuser
    localuser_name: str = "OrcsySandboxUser"
    network_mode: str = "off"       # off | full | allowlist
    network_allow: list[str] = field(default_factory=list)  # host[:port]，host 支持域名/IP/CIDR


WINDOWS_SANDBOX_MODES = ("appcontainer", "localuser")


WINDOWS_SANDBOX_NETWORK_MODES = ("off", "full", "allowlist")


def validate_windows_sandbox(raw: Any) -> WindowsSandboxConfig:
    if raw is None:
        return WindowsSandboxConfig()
    if not isinstance(raw, dict):
        raise ValueError("exec_sandbox.windows 必须是字典")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("exec_sandbox.windows.enabled 必须是布尔值")
    profile = str(raw.get("profile") or "OrcsySandbox").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", profile):
        raise ValueError(
            "exec_sandbox.windows.profile 只能包含字母/数字/._-，且不超过 64 字符")
    grant_acl = raw.get("grant_project_acl", True)
    if not isinstance(grant_acl, bool):
        raise ValueError("exec_sandbox.windows.grant_project_acl 必须是布尔值")
    paths_raw = raw.get("grant_paths", [])
    if not isinstance(paths_raw, list) or len(paths_raw) > 50:
        raise ValueError("exec_sandbox.windows.grant_paths 必须是不超过 50 条的字符串数组")
    paths: list[str] = []
    for idx, item in enumerate(paths_raw, 1):
        text = str(item or "").strip()
        if not text or "\x00" in text:
            raise ValueError(
                f"exec_sandbox.windows.grant_paths[{idx}] 必须是非空路径")
        paths.append(text)

    def _limit(name: str, default: int, maximum: int) -> int:
        value = raw.get(name, default)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"exec_sandbox.windows.{name} 必须是整数")
        if value < 0 or value > maximum:
            raise ValueError(
                f"exec_sandbox.windows.{name} 必须在 0~{maximum} 之间")
        return value
    mode = str(raw.get("mode") or "appcontainer").strip().lower()
    if mode not in WINDOWS_SANDBOX_MODES:
        raise ValueError(
            f"exec_sandbox.windows.mode 只能是 {' / '.join(WINDOWS_SANDBOX_MODES)}"
            f"（当前：{mode}）")
    localuser_name = str(raw.get("localuser_name") or "OrcsySandboxUser").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,19}", localuser_name):
        raise ValueError(
            "exec_sandbox.windows.localuser_name 只能包含字母/数字/._-，且不超过 20 字符")
    network_mode = str(raw.get("network_mode") or "off").strip().lower()
    if network_mode not in WINDOWS_SANDBOX_NETWORK_MODES:
        raise ValueError(
            f"exec_sandbox.windows.network_mode 只能是 "
            f"{' / '.join(WINDOWS_SANDBOX_NETWORK_MODES)}（当前：{network_mode}）")
    allow_raw = raw.get("network_allow", [])
    if not isinstance(allow_raw, list) or len(allow_raw) > 100:
        raise ValueError("exec_sandbox.windows.network_allow 必须是不超过 100 条的字符串数组")
    network_allow: list[str] = []
    # windows_network 依赖 ctypes.wintypes（仅 Windows 可导入）；非 Windows 上该节
    # 不生效，跳过条目深校验，避免 Linux 加载配置时 ImportError
    parse_entry = None
    try:
        from orcsy.security.windows_network import parse_allow_entry
        parse_entry = parse_allow_entry
    except (ImportError, ValueError):
        pass
    for idx, item in enumerate(allow_raw, 1):
        text = str(item or "").strip()
        if not text or "\x00" in text:
            raise ValueError(
                f"exec_sandbox.windows.network_allow[{idx}] 必须是非空 host[:port]")
        if parse_entry is not None:
            try:
                parse_entry(text)
            except ValueError as e:
                raise ValueError(
                    f"exec_sandbox.windows.network_allow[{idx}] 不合法：{e}") from e
        network_allow.append(text)
    return WindowsSandboxConfig(
        enabled=enabled, profile=profile, grant_project_acl=grant_acl,
        grant_paths=paths,
        job_memory_mb=_limit("job_memory_mb", 0, 262144),
        job_process_limit=_limit("job_process_limit", 0, 10000),
        mode=mode, localuser_name=localuser_name,
        network_mode=network_mode, network_allow=network_allow,
    )


@dataclass
class ExecSandboxConfig:
    """最小权限执行层（SEC-03）：Agent 命令的环境净化 + 可选外壳前缀。

    enabled：总开关（默认关闭）。scrub_env：移除敏感环境变量（KEY/TOKEN/
    SECRET/PASSWORD/CREDENTIAL/AUTH），保留系统必需变量与显式 env.vars。
    command_prefix：可选 argv 前缀（如 bwrap/firejail），用于真正的网络/文件
    隔离；Windows 无内置隔离，未配置前缀时仅做环境净化。
    windows：Windows AppContainer 本地沙箱（SEC-06）；Runner 优先，未配置
    Runner 时才使用，无法启用时 fail closed。
    """

    enabled: bool = False
    scrub_env: bool = True
    env_deny_patterns: list[str] = field(default_factory=lambda: [
        "*KEY*", "*TOKEN*", "*SECRET*", "*PASSWORD*", "*CREDENTIAL*", "*AUTH*",
    ])
    env_allow: list[str] = field(default_factory=list)
    command_prefix: list[str] = field(default_factory=list)
    windows: WindowsSandboxConfig = field(default_factory=WindowsSandboxConfig)


def validate_exec_sandbox(raw: Any) -> ExecSandboxConfig:
    """校验 exec_sandbox 配置；非法 glob/argv 加载期报错。"""
    if raw is None:
        return ExecSandboxConfig()
    if not isinstance(raw, dict):
        raise ValueError("exec_sandbox 必须是字典（enabled / scrub_env / ...）")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("exec_sandbox.enabled 必须是布尔值")
    scrub = raw.get("scrub_env", True)
    if not isinstance(scrub, bool):
        raise ValueError("exec_sandbox.scrub_env 必须是布尔值")
    patterns_raw = raw.get("env_deny_patterns")
    if patterns_raw is None:
        patterns = list(ExecSandboxConfig().env_deny_patterns)
    elif not isinstance(patterns_raw, list):
        raise ValueError("exec_sandbox.env_deny_patterns 必须是 glob 字符串数组")
    else:
        if len(patterns_raw) > 100:
            raise ValueError("exec_sandbox.env_deny_patterns 最多 100 条")
        patterns = []
        for idx, item in enumerate(patterns_raw, 1):
            pattern = str(item or "").strip()
            if not pattern or "\x00" in pattern:
                raise ValueError(
                    f"exec_sandbox.env_deny_patterns[{idx}] 必须是非空 glob 字符串")
            patterns.append(pattern)
    allow_raw = raw.get("env_allow", [])
    if not isinstance(allow_raw, list) or len(allow_raw) > 100:
        raise ValueError("exec_sandbox.env_allow 必须是不超过 100 条的字符串数组")
    allow = [str(item).strip() for item in allow_raw if str(item).strip()]
    prefix_raw = raw.get("command_prefix", [])
    if (not isinstance(prefix_raw, list)
            or any(not isinstance(arg, str) or not arg.strip() or "\x00" in arg
                   for arg in prefix_raw)):
        raise ValueError("exec_sandbox.command_prefix 必须是非空字符串 argv 数组")
    windows = validate_windows_sandbox(raw.get("windows"))
    return ExecSandboxConfig(enabled=enabled, scrub_env=scrub,
                             env_deny_patterns=patterns, env_allow=allow,
                             command_prefix=[str(a) for a in prefix_raw],
                             windows=windows)


def validate_operation_policy(raw: Any) -> OperationPolicyConfig:
    """校验 operation_policy 配置；未知风险档/决策/非法 glob 加载期报错。"""
    if raw is None:
        return OperationPolicyConfig()
    if not isinstance(raw, dict):
        raise ValueError("operation_policy 必须是字典（enabled / rules / deny_patterns）")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("operation_policy.enabled 必须是布尔值")
    rules = dict(_OPERATION_DEFAULT_RULES)
    rules_raw = raw.get("rules", {})
    if not isinstance(rules_raw, dict):
        raise ValueError("operation_policy.rules 必须是「风险档: allow|ask|deny」字典")
    for risk, decision in rules_raw.items():
        key = str(risk).strip().lower()
        if key not in OPERATION_RISKS:
            raise ValueError(f"operation_policy.rules 含未知风险档：{risk}")
        value = str(decision).strip().lower()
        if value not in OPERATION_DECISIONS:
            raise ValueError(f"operation_policy.rules.{key} 必须是 allow / ask / deny")
        rules[key] = value
    patterns_raw = raw.get("deny_patterns", [])
    if not isinstance(patterns_raw, list):
        raise ValueError("operation_policy.deny_patterns 必须是 glob 字符串数组")
    if len(patterns_raw) > 50:
        raise ValueError("operation_policy.deny_patterns 最多 50 条")
    patterns: list[str] = []
    for idx, item in enumerate(patterns_raw, 1):
        pattern = str(item or "").strip()
        if not pattern or "\x00" in pattern:
            raise ValueError(f"operation_policy.deny_patterns[{idx}] 必须是非空 glob 字符串")
        patterns.append(pattern)
    return OperationPolicyConfig(enabled=enabled, rules=rules, deny_patterns=patterns)


def validate_allowed_hosts(data: object, context: str = "allowed_hosts") -> list[str]:
    """校验主机白名单列表：拒绝通配符、CIDR、协议或端口，仅允许裸主机名或 IP。"""
    if data is None:
        return []
    if not isinstance(data, (list, tuple, set)):
        raise ValueError(f"{context} 必须是主机名或 IP 的列表")
    out: list[str] = []
    seen: set[str] = set()
    for i, item in enumerate(data, 1):
        raw = str(item or "").strip()
        if not raw:
            continue
        if "://" in raw:
            raise ValueError(f"{context} 第 {i} 项 '{raw}' 包含协议头，白名单只允许填写裸主机名或 IP")
        if "/" in raw or "\\" in raw:
            raise ValueError(f"{context} 第 {i} 项 '{raw}' 包含斜杠（不支持 CIDR 网段，只允许单个主机名或 IP）")
        if "*" in raw or "?" in raw:
            raise ValueError(f"{context} 第 {i} 项 '{raw}' 包含通配符（出于安全考虑不支持通配符）")
        # 允许 ::1 等 IPv6 字面量，但不允许带端口如 localhost:8080
        if ":" in raw and not (raw.startswith("[") or raw.count(":") >= 2):
            raise ValueError(f"{context} 第 {i} 项 '{raw}' 包含端口号，白名单只匹配主机名或 IP")
        host_clean = raw.strip("[]").lower()
        if host_clean not in seen:
            seen.add(host_clean)
            out.append(host_clean)
    return out


def validate_permission_mode(value: object, context: str = "permissions.mode") -> str:
    mode = str(value or "").strip()
    if mode not in PERMISSION_MODES:
        raise ValueError(f"{context} 只能是 {' / '.join(PERMISSION_MODES)}（当前：{mode or '空'}）")
    return mode
