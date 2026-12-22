"""系统运行的全部配置：模型、调度、日志与各受管项目。"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import asdict, dataclass, field
from email.utils import parseaddr
from pathlib import Path
from typing import Any, Callable, Literal
from urllib.parse import urlparse

import yaml

from .approvals import PERMISSION_MODES
from .concurrency import configure_limiter
from .egress import MODES as EGRESS_MODES
from .egress import validate_extra_hosts
from .harness import HarnessError, HarnessSpec, validate_harness_spec
from .issues import IssueError, normalize_repo
from .knowledge import normalize_knowledge_refs
from .task_sources import SourceError, normalize_task_sources
from .mirrors import validate_mirrors
from .model_tiers import REASONING_EFFORT_VALUES
from .tool_specs import DEFAULT_ALLOWED_COMMANDS, validate_commands_map, validate_tools_map
from .transaction import VALID_ROLLBACK_ON

# 任务状态机：open → in_progress → done / blocked / cancelled
TaskStatus = Literal["open", "in_progress", "done", "blocked", "cancelled"]

# LLMConfig 的可覆盖字段（项目专属模型绑定按此白名单过滤）
_LLM_FIELDS = (
    "provider", "api_key", "api_key_ref", "base_url", "model", "temperature",
    "max_tokens", "max_context_tokens", "enable_thinking", "reasoning_effort",
    "timeout_seconds", "retry_count", "retry_cooldown_seconds", "extra_body",
    "tool_protocol",
)


# ---- 配置 schema 世代（1.0 稳定化 S1）----
# config_version 是 schema 世代号（非应用版本号）：load_config 按下方注册表把
# 旧世代配置逐步迁移到当前世代；save_config 恒写当前世代。迁移器只做无损变换
# （补默认/重命名/搬位/登记），任何破坏性 schema 变更必须在此注册新迁移
# （1→2、2→3 …）并附带旧样本回归用例，而不是悄悄改默认值。
CONFIG_VERSION = 3


def _migrate_v1_backup(raw: dict[str, Any]) -> dict[str, Any]:
    """1→2 迁移：扁平 backup → storage_targets 注册表 + backup.target（幂等）。

    旧形（0.28 及之前）：backup.{enabled,target_type,dir,url,username,password,keep_last}
    新形（0.29 起）：storage_targets.<name> + backup.{enabled,target,keep_last}。
    """
    old_bk = raw.get("backup")
    if not isinstance(old_bk, dict):
        return raw
    if "target_type" not in old_bk and "target" in old_bk:
        return raw  # 已是新 schema
    tt = str(old_bk.get("target_type") or "local").strip().lower()
    new_bk: dict[str, Any] = {
        "enabled": bool(old_bk.get("enabled", False)),
        "target": "local",
        "keep_last": old_bk.get("keep_last", 10),
    }
    synth: dict[str, dict[str, Any]] = {}
    if tt == "webdav" and str(old_bk.get("url") or "").strip():
        synth["webdav"] = {
            "type": "webdav",
            "url": str(old_bk["url"]).strip(),
            "username": str(old_bk.get("username") or ""),
            "password": str(old_bk.get("password") or ""),
        }
        new_bk["target"] = "webdav"
    elif tt == "local":
        d = str(old_bk.get("dir") or "").strip()
        if d and d != "backups":
            synth["local"] = {"type": "local", "dir": d}
        new_bk["target"] = "local"
    raw["backup"] = new_bk
    if synth:
        targets = raw.setdefault("storage_targets", {})
        if isinstance(targets, dict):
            for k, v in synth.items():
                targets.setdefault(k, v)
    return raw


def _migrate_v2_identity(raw: dict[str, Any]) -> dict[str, Any]:
    """2→3 迁移：登记风险审批 Phase 2 的新增分区（无字段改写）。

    v3 新增 approval_providers / approvers 与 risk_approval.quorum；旧配置
    缺这些键时由 load_config 的默认值补齐，因此本步只做世代登记。
    """
    return raw


_CONFIG_MIGRATIONS: dict[int, "Callable[[dict[str, Any]], dict[str, Any]]"] = {
    # 0 = 无版本号的 0.21~0.27 世代配置：schema 一直增量演进、无破坏性变更，
    # 0→1 仅登记版本号。1 = 扁平 backup 重塑为 storage_targets（见上）。
    # 2 = 风险审批 Phase 2（Provider/approvers/quorum）登记，无字段改写。
    0: lambda raw: raw,
    1: _migrate_v1_backup,
    2: _migrate_v2_identity,
}


def migrate_config_raw(raw: dict[str, Any], *, context: str = "config") -> dict[str, Any]:
    """把任意世代的无标签 raw 配置逐步迁移到当前世代（幂等）。

    世代超前（配置来自更新版本的应用）时直接报错——旧应用读新配置宁可
    拒绝启动也不要静默丢字段。
    """
    version = int(raw.get("config_version") or 0)
    if version > CONFIG_VERSION:
        raise ValueError(
            f"{context}.config_version={version} 高于当前应用支持的世代 {CONFIG_VERSION}："
            "请先升级应用再加载该配置。")
    while version < CONFIG_VERSION:
        step = _CONFIG_MIGRATIONS.get(version)
        if step is None:
            raise ValueError(f"{context}: config_version={version} 缺少迁移器")
        raw = step(raw)
        version += 1
    raw["config_version"] = CONFIG_VERSION
    return raw


@dataclass
class ProjectConfig:
    """一个受管项目：由一个专职 Agent 负责其功能开发与 bug 修复。"""

    name: str
    path: Path
    enabled: bool = True
    tasks_dir: str = "tasks"          # 项目内任务列表目录（相对项目根）
    guide_file: str = "AGENT.md"      # 项目内开发指引（相对项目根）
    max_tasks_per_cycle: int = 1      # 每轮调度最多完成的任务数
    allowed_branch: str | None = None # 仅在该分支上工作；None 表示当前分支
    max_agent_turns: int = 40         # 单个任务的工具循环轮数上限
    allowed_commands: list[str] | None = None  # Agent 可执行的命令白名单；None 用内置默认
    premerge_test_enabled: bool = False  # 合入前在最新主分支候选工作区重测（显式启用）
    premerge_test_command: list[str] | None = None  # argv，不经过 shell
    # 项目专属模型绑定：部分覆盖全局 llm 配置（只写需要换的字段，其余继承全局）。
    # 存原始字典而非 LLMConfig——全局配置改动后，未覆盖字段始终继承最新全局值。
    llm: dict[str, Any] | None = None
    # 远程仓库绑定（GitHub/Gitee/GitLab）：{url, token?, provider?, api_base?,
    # auto_pull_interval?}。绑定后可从仓库 Issues 导入任务队列（看板「拉取 Issues」）；
    # auto_pull_interval 为定时自动拉取间隔（秒），0/缺省=仅手动拉取。
    # token 可选（公开仓库免认证）。
    repo: dict[str, Any] | None = None
    # 第三方任务源（Azure DevOps / 禅道等）：[{id, type, label, enabled, base_url,
    # credential_ref?, scope, filters?, mapping?, pull}]。凭据只存 SecretStore 引用。
    # None = 配置未写该键（保存时不落盘）；[] = 显式空列表（往返原样保留）。
    task_sources: list[dict[str, Any]] | None = None
    # 项目级工具开关覆盖：{工具名: bool}。None = 跟随全局 tools 配置；
    # 字典 = 按工具名逐项覆盖全局（resolve_tools 合并，同 llm 绑定的部分覆盖语义）。
    # 存原始字典，全局开关改动后未覆盖的工具始终继承最新全局值。
    tools: dict[str, bool] | None = None
    # 项目级访问权限模式覆盖（ask_on_change / autonomous / full_access）；
    # None = 跟随全局 permissions.mode
    permission_mode: str | None = None
    # 项目级审查开关：None/缺省 = 跟随全局 review.enabled（任务归档前合并前审查，
    # 详见 ReviewConfig）
    review_enabled: bool | None = None
    # 项目级审查模型绑定：部分覆盖全局 review.llm（只写需要换的字段，其余继承；
    # 同任务模型 llm 绑定的部分覆盖语义）。存原始字典。
    review_llm: dict[str, Any] | None = None
    # 项目级返工次数覆盖：审查不通过的最大累计轮数；None = 跟随全局
    # review.max_review_rounds（两级均校验 1~10）
    review_max_rounds: int | None = None
    # 项目级提交身份覆盖：None/空 = 继承全局 git.author_*（三态语义同 commit_and_merge）
    git_author_name: str | None = None
    git_author_email: str | None = None
    # 项目级调试主机白名单追加：仅限裸主机名或 IP，合并到全局 local_debug.allowed_hosts 之上
    # （只增不减，None/空 = 仅用全局配置）
    debug_allowed_hosts: list[str] | None = None
    # 代码提交与合并开关：任务完成后是否自动提交代码并合并回主分支（默认 None = 跟随全局 git.commit_and_merge）
    commit_and_merge: bool | None = None
    # 项目小组编排配置：None 或 team.enabled=False 表示沿用传统单兵模式
    team: ProjectTeamConfig | None = None
    # 合入前 CI 门禁（阶段②）：None/关闭 = 不执行任何步骤。步骤为 argv 数组、
    # 不经 shell，与 premerge_test_command 同一约定。
    ci: ProjectCIConfig | None = None
    # 确定性质量门（VAL-01）：内建规则（幻觉依赖/未处理异步/退化产物）在 LLM
    # 审查前执行；None/关闭 = 不检查。
    quality_gate: ProjectQualityConfig | None = None
    # 项目级代码图谱覆盖（CTX-01）：只写需要覆盖的键，其余继承全局 code_graph。
    # 例：{enabled: true, max_files: 2000}
    code_graph: dict[str, Any] | None = None
    # 项目级动态重规划覆盖（ORC-01）：只写 enabled/max_replans/time_multiplier
    replan: dict[str, Any] | None = None
    # 外部知识引用（轻量引用注入）：[{id, title, description, kind, path|url, enabled}]。
    # None = 配置未写该键（保存时不落盘）；[] = 显式空列表（往返原样保留）。
    knowledge_refs: list[dict[str, Any]] | None = None
    # 编码执行器：builtin（默认，内部 LLM 工具循环）| external（本机可信 Harness）。
    # external 时必须引用顶层 harnesses 注册表中的条目。
    runner: str = "builtin"
    harness: str = ""


@dataclass
class CIStepConfig:
    """CI 门禁的单个步骤：一条 argv 命令 + 超时 + 是否阻断。"""

    name: str
    command: list[str]
    timeout_seconds: int = 300
    required: bool = True


@dataclass
class ProjectCIConfig:
    """项目级合入前 CI 门禁配置（lint / 类型 / 构建 / 测试）。"""

    enabled: bool = False
    steps: list[CIStepConfig] = field(default_factory=list)


@dataclass
class ProjectQualityConfig:
    """项目级确定性质量门配置（VAL-01）。

    fail_on: major（默认，blocker/major 阻断）| blocker（仅 blocker 阻断）。
    exclude: 相对项目根的 glob，命中文件跳过确定性检查。
    """

    enabled: bool = False
    fail_on: str = "major"
    exclude: list[str] = field(default_factory=list)
    # 依赖 CVE 审计（安全审查补强）：off 默认关闭；auto/online 调 OSV，
    # offline 只读 cve_snapshot；快照路径相对项目根，不能越界。
    cve_mode: str = "off"
    cve_snapshot: str = ""


def validate_project_ci(raw: Any, *, context: str,
                        allowed_commands: list[str] | None) -> ProjectCIConfig | None:
    """校验并归一化项目 `ci` 配置；非法值在加载/保存时立即报错。

    `allowed_commands` 为项目生效的命令白名单（None = 仅运行期校验）。
    返回 None 表示“未配置”（空配置且未启用），以便配置文件保持干净。
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"{context} 必须是字典（enabled / steps）")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError(f"{context}.enabled 必须是布尔值")
    steps_raw = raw.get("steps", [])
    if not isinstance(steps_raw, list):
        raise ValueError(f"{context}.steps 必须是步骤数组")
    if len(steps_raw) > 20:
        raise ValueError(f"{context}.steps 最多 20 个步骤")
    if enabled and not steps_raw:
        raise ValueError(f"{context} 启用时必须至少配置一个步骤")

    steps: list[CIStepConfig] = []
    seen: set[str] = set()
    for idx, item in enumerate(steps_raw, 1):
        if not isinstance(item, dict):
            raise ValueError(f"{context}.steps[{idx}] 必须是字典")
        name = str(item.get("name") or "").strip()
        if not name or len(name) > 40:
            raise ValueError(f"{context}.steps[{idx}].name 必须是 1~40 字符的字符串")
        if name in seen:
            raise ValueError(f"{context}.steps 步骤名重复：{name}")
        seen.add(name)
        command = item.get("command")
        if (not isinstance(command, list) or not command
                or any(not isinstance(arg, str) or not arg.strip() or "\x00" in arg
                       for arg in command)):
            raise ValueError(f"{context}.steps[{idx}].command 必须是非空字符串 argv 列表")
        timeout_raw = item.get("timeout_seconds", 300)
        if (isinstance(timeout_raw, bool) or not isinstance(timeout_raw, int)
                or not 1 <= timeout_raw <= 3600):
            raise ValueError(f"{context}.steps[{idx}].timeout_seconds 应为 1~3600 的整数")
        required = item.get("required", True)
        if not isinstance(required, bool):
            raise ValueError(f"{context}.steps[{idx}].required 必须是布尔值")
        if allowed_commands is not None:
            from .tools_cmd import check_command_allowed
            ok, reason = check_command_allowed(command, allowed_commands)
            if not ok:
                raise ValueError(f"{context}.steps[{idx}].command 不在命令白名单：{reason}")
        steps.append(CIStepConfig(name=name, command=list(command),
                                  timeout_seconds=timeout_raw, required=required))

    if not steps and not enabled:
        return None
    return ProjectCIConfig(enabled=enabled, steps=steps)


def ci_to_yaml(ci: ProjectCIConfig | None) -> dict[str, Any] | None:
    """CI 配置的序列化形态（保存配置时使用）。"""
    if ci is None:
        return None
    return {
        "enabled": ci.enabled,
        "steps": [
            {
                "name": s.name,
                "command": list(s.command),
                "timeout_seconds": s.timeout_seconds,
                "required": s.required,
            }
            for s in ci.steps
        ],
    }


def validate_project_quality(raw: Any, *, context: str) -> ProjectQualityConfig | None:
    """校验并归一化项目 `quality_gate` 配置；空配置且未启用时返回 None。"""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"{context} 必须是字典（enabled / fail_on / exclude）")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError(f"{context}.enabled 必须是布尔值")
    fail_on = str(raw.get("fail_on", "major")).strip().lower()
    if fail_on not in ("major", "blocker"):
        raise ValueError(f"{context}.fail_on 必须是 major 或 blocker")
    exclude_raw = raw.get("exclude", [])
    if not isinstance(exclude_raw, list):
        raise ValueError(f"{context}.exclude 必须是 glob 字符串数组")
    if len(exclude_raw) > 50:
        raise ValueError(f"{context}.exclude 最多 50 条")
    exclude: list[str] = []
    for idx, item in enumerate(exclude_raw, 1):
        pattern = str(item or "").strip()
        if not pattern or "\x00" in pattern:
            raise ValueError(f"{context}.exclude[{idx}] 必须是非空 glob 字符串")
        exclude.append(pattern)
    cve_mode = str(raw.get("cve_mode", "off")).strip().lower()
    if cve_mode not in ("off", "auto", "online", "offline"):
        raise ValueError(f"{context}.cve_mode 必须是 off / auto / online / offline")
    cve_snapshot = str(raw.get("cve_snapshot") or "").strip()
    if cve_snapshot and (cve_snapshot.startswith(("/", "\\")) or ".." in cve_snapshot.split("/")):
        raise ValueError(f"{context}.cve_snapshot 必须是项目内相对路径")
    if cve_mode == "offline" and not cve_snapshot:
        raise ValueError(f"{context}.cve_mode=offline 时必须配置 cve_snapshot")
    if not enabled and not exclude and cve_mode == "off" and not cve_snapshot:
        return None
    return ProjectQualityConfig(enabled=enabled, fail_on=fail_on, exclude=exclude,
                                cve_mode=cve_mode, cve_snapshot=cve_snapshot)


def quality_to_yaml(q: ProjectQualityConfig | None) -> dict[str, Any] | None:
    """质量门配置的序列化形态（保存配置时使用）。"""
    if q is None:
        return None
    out = {"enabled": q.enabled, "fail_on": q.fail_on, "exclude": list(q.exclude)}
    if q.cve_mode != "off":
        out["cve_mode"] = q.cve_mode
    if q.cve_snapshot:
        out["cve_snapshot"] = q.cve_snapshot
    return out


def validate_harnesses(raw: Any) -> dict[str, HarnessSpec]:
    """解析顶层 harnesses 注册表；非法条目在加载/保存时立即报错。"""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("harnesses 必须是「名称 → 启动契约」字典")
    out: dict[str, HarnessSpec] = {}
    for raw_name, item in raw.items():
        name = str(raw_name or "").strip()
        if not re.fullmatch(r"[\w][\w\-]{0,40}", name):
            raise ValueError(f"harnesses 名称不合法：{name!r}")
        try:
            out[name] = validate_harness_spec(item, context=f"harnesses.{name}")
        except HarnessError as e:
            raise ValueError(str(e)) from e
    return out


# ---- 多模型 Agent 项目小组（Project Team）角色体系 ----

VALID_AGENT_ROLES = ("pm", "architect", "backend", "frontend", "qa",
                     "devops", "ui_critic", "security", "custom")
VALID_TEAM_EXECUTION_MODES = ("parallel_worktree", "sequential")


def _get_role_templates() -> dict[str, str]:
    from .templates import load_role_template
    return {r: load_role_template(r) for r in VALID_AGENT_ROLES}


ROLE_PROMPT_TEMPLATES: dict[str, str] = _get_role_templates()

BUILT_IN_ROLES: dict[str, dict[str, Any]] = {
    "pm": {
        "role": "pm",
        "label": "项目经理 (PM)",
        "icon": "workspace_premium",
        "description": "负责对用户下发的需求进行深度分析、子任务拆分与前后端依赖编排",
        "produces_code": False,
        "default_max_turns": 40,
        "default_tools": {
            "write_file": False, "edit_file": False, "multi_edit": False,
            "delete_file": False, "move_file": False, "run_command": False,
            "create_tasks": True, "reassign_task": True,
            "report_bug": False, "browser": False, "dev_server": False, "http_request": False,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("pm", ""),
    },
    "architect": {
        "role": "architect",
        "label": "系统架构师",
        "icon": "architecture",
        "description": "负责从零项目的技术选型、系统架构设计与可运行示例骨架搭建，为后续开发建立统一规范",
        "produces_code": True,
        "default_max_turns": 40,
        "default_tools": {
            "create_tasks": False, "reassign_task": False, "report_bug": False,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("architect", ""),
    },
    "backend": {
        "role": "backend",
        "label": "后端开发工程师",
        "icon": "terminal",
        "description": "负责后端服务架构、接口路由、数据库与业务逻辑编码及单元测试",
        "produces_code": True,
        "default_max_turns": 40,
        "default_tools": {
            "create_tasks": False, "reassign_task": False, "report_bug": False,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("backend", ""),
    },
    "frontend": {
        "role": "frontend",
        "label": "前端开发工程师",
        "icon": "palette",
        "description": "负责前端页面组件、状态管理、接口联调与构建校验",
        "produces_code": True,
        "default_max_turns": 40,
        "default_tools": {
            "create_tasks": False, "reassign_task": False, "report_bug": False,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("frontend", ""),
    },
    "qa": {
        "role": "qa",
        "label": "测试工程师 (QA)",
        "icon": "science",
        "description": "负责项目前后端联调验证与 E2E 测试，拥有新建 Bug 任务至项目列表权限",
        "produces_code": False,
        "default_max_turns": 40,
        "default_tools": {
            "write_file": False, "edit_file": False, "multi_edit": False,
            "delete_file": False, "move_file": False,
            "create_tasks": False, "reassign_task": False,
            "report_bug": True,
            "dev_server": True, "http_request": True, "browser": True,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("qa", ""),
    },
    "custom": {
        "role": "custom",
        "label": "自定义专职角色",
        "icon": "extension",
        "description": "用户自定义扩展专职 Agent 角色（如数据库工程师、技术文档工程师等）",
        "produces_code": True,
        "default_max_turns": 40,
        "default_tools": {
            "reassign_task": False, "report_bug": False,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("custom", ""),
    },
    # Phase 2 扩展专业职能角色（roadmap §3.1）
    "devops": {
        "role": "devops",
        "label": "运维/DevOps 工程师",
        "icon": "dns",
        "description": "负责 Dockerfile、docker-compose、CI/CD 流水线脚本、K8s 声明与环境配置的编写维护",
        "produces_code": True,
        "default_max_turns": 40,
        "default_tools": {
            "create_tasks": False, "reassign_task": False, "report_bug": False,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("devops", ""),
    },
    "ui_critic": {
        "role": "ui_critic",
        "label": "UI 视觉审查专家",
        "icon": "visibility",
        "description": "利用本地浏览器截图工具对前端页面排版、间距与响应式做纯视觉审美与体验把关",
        "produces_code": False,
        "default_max_turns": 40,
        "default_tools": {
            "write_file": False, "edit_file": False, "multi_edit": False,
            "delete_file": False, "move_file": False, "run_command": False,
            "create_tasks": False, "reassign_task": False,
            "report_bug": True,
            "dev_server": True, "http_request": True, "browser": True,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("ui_critic", ""),
    },
    "security": {
        "role": "security",
        "label": "安全合规审计工程师",
        "icon": "gpp_maybe",
        "description": "合并前执行静态代码扫描与依赖 CVE 检索，识别 SQL 注入、越权与硬编码密钥风险",
        "produces_code": False,
        "default_max_turns": 40,
        "default_tools": {
            "write_file": False, "edit_file": False, "multi_edit": False,
            "delete_file": False, "move_file": False,
            "create_tasks": False, "reassign_task": False,
            "report_bug": True,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("security", ""),
    },
}


@dataclass
class AgentProfileConfig:
    """全局可复用的 Agent 角色预设模板（进驻任意项目小组引用）。"""

    id: str
    name: str
    role: str = "custom"
    description: str = ""
    llm: dict[str, Any] | None = None
    tools: dict[str, bool] | None = None
    max_turns: int | None = None
    produces_code: bool | None = None
    allow_test_scripts: bool = False
    extra_prompt: str = ""


@dataclass
class TeamMemberConfig:
    """项目小组内的一个角色成员配置（可引用全局预设并做项目级局部覆盖）。"""

    id: str                            # 路由标识 / 任务 assignee 值（如 pm / backend / frontend / qa）
    profile: str = ""                  # 绑定的全局 agent_profiles key
    enabled: bool = True
    name: str = ""
    role: str = ""                     # 为空时从 profile 继承，或 id 本身属内置角色则推断
    description: str = ""
    llm: dict[str, Any] | None = None
    tools: dict[str, bool] | None = None
    max_turns: int | None = None
    produces_code: bool | None = None
    allow_test_scripts: bool | None = None
    extra_prompt: str = ""
    # 成员级执行器覆盖：空 = 继承项目；external 时必须引用顶层 harnesses 条目
    runner: str = ""
    harness: str = ""


@dataclass
class ProjectTeamConfig:
    """项目的多模型 Agent 小组编排配置。"""

    enabled: bool = False
    execution_mode: str = "parallel_worktree"  # parallel_worktree | sequential
    max_qa_rounds: int = 3                     # QA 发现 Bug 后的最大回归轮次（-1 = 不设上限）
    max_split_depth: int = 1                   # PM 最大拆分深度
    chain_within_cycle: bool = True            # 同调度周期内依赖解锁后立即链式推进
    max_chain_steps_per_cycle: int = 10        # 单周期链式推进步数上限
    fallback_role: str = ""                    # 无 PM 时未指派任务的兜底认领角色
    members: list[TeamMemberConfig] = field(default_factory=list)


@dataclass
class LLMConfig:
    """大模型接入配置，OpenAI 兼容协议（provider=anthropic 时走 Anthropic 协议）。"""

    provider: Literal["openai", "anthropic"] = "openai"
    api_key: str = ""
    # OS SecretStore 引用；存在时 config.yaml 只写 ref，不写 api_key
    api_key_ref: str = ""
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    temperature: float = 0.2
    max_tokens: int = 8192
    # 模型上下文窗口（tokens）：看板选择模型时可自动填充；接近上限时
    # Agent 循环会裁剪早期工具结果，避免长任务撞 400
    max_context_tokens: int = 131072
    # 请求侧开启模型思考（Anthropic extended thinking / OpenAI 兼容服务的
    # enable_thinking 参数）；默认关闭——多数服务默认返回思考内容，无需开启
    enable_thinking: bool = False
    # 模型推理档位：留空 = 不传（厂商默认）；low/medium/high。openai 推理
    # 模型映射为 reasoning_effort；anthropic 映射为 thinking 预算比例（需开启思考）
    reasoning_effort: str = ""
    # 单次模型请求超时（秒）。-1（或任何 ≤0，解析时归一为 -1）= 不超时：
    # 无限等待响应，挂起时靠看板「强制停止」打断（HTTP 请求在子线程执行、
    # 主线程轮询停止信号，见 llm.py）。思考型模型/长任务建议 600~900 或 -1
    timeout_seconds: int = 300
    # 厂商故障（429/5xx/超时/网络）原地重试次数（不含首次尝试；0 = 不重试）。
    # 任务保持在执行中等待重试，不会因厂商瞬时故障被标 blocked 等人工重新入队。
    retry_count: int = 5
    # 每次重试前至少等待的冷却秒数（0 = 使用内置指数退避 2/4/8/15/30 秒）。
    # 厂商给了 Retry-After / 配额重置窗口时取两者较大值。
    retry_cooldown_seconds: int = 0
    # 扩展请求体（OpenAI 兼容协议）：逐键合并进 chat/completions 请求，
    # 同名键覆盖本模块生成的字段。用于中转/自建服务的兼容开关，例如
    # {"tool_choice": "required", "enable_thinking": false}——部分 vLLM 系
    # 中转在 auto 工具选择下不返回结构化 tool_calls，必须显式 required
    extra_body: dict[str, Any] = field(default_factory=dict)
    # 工具调用协议：native = 原生 function calling（默认）；text = 文本协议
    # 兜底——请求不带 tools，工具清单注入 system 指令，模型在正文输出
    # <<TOOL_CALLS>> 标记块由客户端解析。用于服务端工具解析器与推理输出
    # 互斥的中转（think 混入正文触发解析 400，任何参数组合都跑不完任务）
    tool_protocol: Literal["native", "text"] = "native"


@dataclass
class SchedulerConfig:
    interval_seconds: int = 300
    max_parallel_agents: int = 1
    run_once: bool = False
    # 与 config.yaml 中 projects 的顺序配合，保证扫描顺序稳定
    # （字段保留以便扩展，例如未来加入每项目独立间隔）


@dataclass
class LoggingConfig:
    level: str = "INFO"
    file: str = "logs/orcsy.log"
    # 日志归档与清理的保留天数：活动日志写满 N 天归档进 logs/archive/，
    # 归档及大小滚动的旧日志超过 N 天删除；0 表示关闭自动归档与清理
    retention_days: int = 7
    # 日志体系总占用上限（MB）：活动日志 + 滚动备份 + 归档合计超过即从最旧
    # 的备份/归档删起（活动日志不可删，另有 5MB 滚动兜底）；0 表示不限制。
    # 与 retention_days 相互独立，任一命中即清
    max_total_mb: int = 200


@dataclass
class RunLogConfig:
    """运行台账（V1-R1）：每轮任务的结构化留痕与回放。

    默认开启：留痕是「敢关页面睡觉」的前提，且写入失败全程旁路，不影响任务。
    """

    enabled: bool = True
    # 自定义目录；空 = 与 config.yaml / logs 同级（<配置目录>/runs）。
    # 默认不写受管仓库，避免污染用户生产仓库与 .gitignore
    dir: str = ""
    # 配置文件里是否显式出现过 dir 键（仅内存标记，不落盘）：
    # 用于区分「用户主动留空回默认」与「旧版本把整个 runlog 节写丢」
    dir_explicit: bool = False
    # 保留天数与总占用：任一命中即从最旧的 run 删起；0 表示不清理
    retention_days: int = 30
    max_total_mb: int = 500


@dataclass
class BudgetConfig:
    """预算硬闸：token 与成本上限；0/空 = 不限制。

    默认关闭，避免升级后突然拦任务。成本只在 prices 里配置了对应模型时计算。
    """

    enabled: bool = False
    # 单任务上限：prompt + completion 总 tokens
    max_tokens_per_task: int = 0
    # 单项目当日上限（本地日期自然日）
    max_tokens_per_project_per_day: int = 0
    # 单任务成本上限（人民币）；需在 prices 中配置该模型单价
    max_cost_per_task_cny: float = 0.0
    # 单价表：模型名 → 每百万 tokens 的单价 + 可选币种 currency（cny | usd，缺省 cny）
    #   {"deepseek-chat": {"prompt": 1.0, "completion": 2.0, "cache": 0.2}}
    #   {"gpt-5": {"prompt": 1.25, "completion": 10.0, "currency": "usd"}}
    # cache 缺省 = 按 prompt 单价计（旧配置兼容）；标 usd 的单价按 usd_to_cny
    # 折算成人民币后计入成本上限，同时另记原生美元小计（cost_usd）供对账
    prices: dict[str, dict[str, Any]] = field(default_factory=dict)
    # 美元 → 人民币汇率（usd 单价折算用）；成本上限与用量台账统一以人民币计
    usd_to_cny: float = 7.2
    # 汇率来源：auto（缺省，自动获取：中国货币网中间价，备用 jsDelivr）/ manual
    # （只用手动填的 usd_to_cny）。auto 获取失败时回退到手动值
    usd_to_cny_source: str = "auto"


@dataclass
class ResilienceConfig:
    """熔断停机（V1-R4）：连续失败/窗口失败率触发项目级暂停。

    auto_resume=false（默认）时必须人工在看板恢复，避免自动重启掩盖系统性故障。
    """

    enabled: bool = True
    max_consecutive_failures: int = 3   # 0 = 不按连续失败触发
    window_minutes: int = 120           # 失败率统计窗口
    max_failure_rate: float = 0.6       # 0 = 不按失败率触发
    min_samples: int = 5                # 窗口内最少样本数
    auto_resume: bool = False


@dataclass
class EgressConfig:
    """统一出口白名单（V1-R6）：应用自身 HTTP 只允许落到白名单主机。

    模型/Issue/镜像/更新源主机从各自配置自动推导，无需重复填写；
    extra_hosts 用于追加（网页抓取、企业内网代理等）。子进程出网不在本闸范围。
    """

    mode: str = "allowlist"             # allowlist | off（off 仅用于排障）
    extra_hosts: list[str] = field(default_factory=list)
    audit: bool = True                  # 拒绝时写 logs/audit.jsonl（egress.deny）


@dataclass
class WebConfig:
    """Web 可视化看板配置。"""

    host: str = "127.0.0.1"
    port: int = 5116
    open_browser: bool = True     # 启动时自动打开浏览器
    # 看板登录密码：非空时所有页面/API 需先登录（外网部署务必设置）；
    # 留空 = 关闭鉴权，本机使用零打扰
    auth_password: str = ""
    # 静态 API 密钥列表（供第三方系统、CI/CD 流水线与自动化脚本直接通过 HTTP 调用）
    api_keys: list[str] = field(default_factory=list)
    # 跨域资源共享允许来源（CORS Allowed Origins），默认放行所有来源 ["*"]
    cors_origins: list[str] = field(default_factory=lambda: ["*"])
    # 受信任的反向代理 IP 列表（单 IP 或 CIDR 网段，如 127.0.0.1 / 172.17.0.0/16）。
    # 仅当直连对端属于此名单时才采信 X-Forwarded-For / X-Real-IP 解析真实客户端
    # IP（登录限速按真实 IP 计数）。默认信任本机回环——Nginx/Caddy/FRP 同机反代
    # 是移动端远程访问的最常见部署；不信任任何代理时改回空列表即可。
    trusted_proxies: list[str] = field(default_factory=lambda: ["127.0.0.1", "::1"])
    # 可选：对外暴露的公网访问地址（如 https://orcsy.example.com），用于
    # 「手机连接」二维码与连接向导展示；留空 = 只展示局域网/本机地址
    public_url: str = ""


# 官方更新源：配置未写 update.repo 时作为默认值（零配置即可检查更新）
DEFAULT_UPDATE_REPO = "https://gitee.com/java-and-net/Orcsy"


@dataclass
class UpdateConfig:
    """程序自更新配置：从 Gitee / GitHub Release 检查并下载新版本安装包。"""

    # 默认官方 Gitee 源：装好即可用「检查更新」，免用户手动填写
    repo: str = DEFAULT_UPDATE_REPO
    token: str = ""               # 私有仓库的私人令牌；公开仓库可留空
    auto_check: bool = True       # 启动后自动检查一次更新
    # 更新通道（latest/stable）：latest 取版本号最高的 Release；stable 取说明中
    # 标注「发布通道：stable」的最新 Release。默认 latest，兼容旧配置。
    channel: str = "latest"


@dataclass
class NotifyConfig:
    """任务结束提醒配置：完成/受阻时提示音 + 系统通知（cancelled 不提醒）。"""

    sound: bool = True            # 提示音（程序内置：完成「叮咚」/ 受阻警示音；音频缺失回退系统音）
    system: bool = True           # 系统通知（托盘气泡；--no-tray 启动时无渠道自动跳过）


# ---- 外部告警（邮件 / Webhook）：把需要人工关注的事件推给指定通道 ----

ALERT_CHANNELS = ("email", "webhook")
ALERT_SMTP_SECURITY = ("ssl", "starttls", "none")

# 规则默认值：配置缺省即按此生效；同名键覆盖。任务完成/受阻/审查/待审批
# 默认开；可自动恢复的（补审异常、预算软停）默认关，避免刷屏。
ALERT_RULE_DEFAULTS: dict[str, dict[str, object]] = {
    "task_done": {
        "enabled": True, "channels": ["email", "webhook"], "cooldown_seconds": 0,
    },
    "task_blocked": {
        "enabled": True, "channels": ["email", "webhook"], "cooldown_seconds": 300,
    },
    "review_rejected": {
        "enabled": True, "channels": ["email", "webhook"], "cooldown_seconds": 600,
    },
    "review_pending": {
        "enabled": False, "channels": ["email"], "cooldown_seconds": 3600,
    },
    "approval_pending": {
        "enabled": True, "channels": ["email", "webhook"], "cooldown_seconds": 0,
        "repeat_interval_seconds": 1800, "max_repeats": 6,
    },
    "project_paused": {
        "enabled": True, "channels": ["email", "webhook"], "cooldown_seconds": 0,
        "repeat_interval_seconds": 3600, "max_repeats": 6,
    },
    "budget_paused": {
        "enabled": False, "channels": ["email"], "cooldown_seconds": 0,
    },
}
ALERT_RULE_KINDS = tuple(ALERT_RULE_DEFAULTS)


def _default_alert_rules() -> dict[str, "AlertRuleConfig"]:
    out: dict[str, AlertRuleConfig] = {}
    for kind, spec in ALERT_RULE_DEFAULTS.items():
        item = dict(spec)
        if "channels" in item:
            item["channels"] = list(item["channels"])  # 防默认列表被多实例共享修改
        out[kind] = AlertRuleConfig(**item)
    return out


@dataclass
class AlertEmailConfig:
    """SMTP 邮件通道（stdlib smtplib；密码优先走 SecretStore ref）。"""

    enabled: bool = False
    smtp_host: str = ""
    smtp_port: int = 465
    security: str = "ssl"          # ssl | starttls | none
    username: str = ""
    password: str = ""             # 明文回退（无 SecretStore 时）
    password_ref: str = ""         # secret://orcsy/alerts/smtp
    from_addr: str = ""
    to: list[str] = field(default_factory=list)
    subject_prefix: str = "[Orcsy]"
    verify_tls: bool = True
    timeout_seconds: int = 15


@dataclass
class AlertWebhookConfig:
    """HTTP Webhook 通道（POST JSON，可选 HMAC 签名）。"""

    enabled: bool = False
    url: str = ""
    secret: str = ""               # 明文回退（无 SecretStore 时）
    secret_ref: str = ""           # secret://orcsy/alerts/webhook
    verify_tls: bool = True
    timeout_seconds: int = 10
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class AlertRuleConfig:
    """单个告警事件的规则：开关/通道/冷却/重复提醒/过滤。"""

    enabled: bool = True
    channels: list[str] = field(default_factory=lambda: list(ALERT_CHANNELS))
    cooldown_seconds: int = 300
    repeat_interval_seconds: int = 0   # >0 = 未处理的状态事件按此间隔重发
    max_repeats: int = 0               # 重复次数上限（不含首次；0 = 不重复）
    projects: list[str] = field(default_factory=list)     # 空 = 全部项目
    priorities: list[str] = field(default_factory=list)   # 空 = 全部优先级


@dataclass
class AlertConfig:
    """外部告警总配置：默认关闭，配置并启用后才出网。"""

    enabled: bool = False
    scan_seconds: int = 30
    max_per_minute: int = 30
    language: str = "zh"           # v1 固定简中；预留 en
    email: AlertEmailConfig = field(default_factory=AlertEmailConfig)
    webhook: AlertWebhookConfig = field(default_factory=AlertWebhookConfig)
    rules: dict[str, AlertRuleConfig] = field(default_factory=_default_alert_rules)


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
        from .windows_network import parse_allow_entry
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


@dataclass
class MirrorsConfig:
    """镜像源管理：用户在内置源之外追加的自定义源 + 禁用源清单。

    custom：{类别: [URL]}，类别见 orcsy/mirrors.py 的 CATEGORY_KEYS（go_dist /
    goproxy / npm / pip / node_dist / jdk / python_dist）；disabled：被关掉的源
    URL（内置或自定义皆可）。测速结果不落这里——存边车 mirror_speeds.json
    （高频变动、看板与 Agent 共享，不污染用户手编的 config.yaml）。
    """

    custom: dict[str, list[str]] = field(default_factory=dict)
    disabled: list[str] = field(default_factory=list)


# ReviewConfig.llm 与项目 review_llm 的可覆盖字段（同任务模型 _LLM_FIELDS 白名单）
_REVIEW_LLM_FIELDS = _LLM_FIELDS


@dataclass
class ReviewConfig:
    """任务审查（Review Agent）全局配置：合并前审查门，详见 docs/design-review-agent.md。

    llm 默认 None = 未配置审查模型 = 审查未启用（默认态）：所有项目照常执行与
    归档，与旧版行为一致。用户显式配置审查模型后，审查门即对全部项目默认生效
    （项目级 review_enabled 可关）；审查模型必须与各项目的生效任务模型不同
    （同名模型即冲突，加载期报错 + 运行时守卫双重拦截，不让模型自审自批）。
    """

    enabled: bool = True           # 全局总开关（false = 全局暂停，保留模型配置）
    llm: LLMConfig | None = None   # 审查模型；None = 审查未启用（默认态）
    max_turns: int = 10            # 审查工具循环轮数上限（含跑测试的轮次）
    # 返工次数全局默认：累计审查不通过达到上限即转 blocked 等人工
    # （项目级 review_max_rounds 可覆盖，resolve_review_rounds 解析）
    max_review_rounds: int = 2
    # 审查 agent 可用 run_command 跑测试/构建验证（受项目命令白名单与访问
    # 权限审批门约束）；false = 纯只读审查
    allow_test_commands: bool = True
    # 返工任务（review_round>0）通过审查后 merge --squash 收敛 WIP 提交为
    # 单提交；false = 一律 --no-ff
    squash_merge: bool = True
    # 独立安全审查轮（确定性）：AI 审查前先跑密钥扫描 + 可选依赖 CVE。
    # 默认开启；不额外调用模型，不通过时阻断并保留成果供返工。
    security_enabled: bool = True
    # 安全审查阻断阈值：major（默认）= 密钥泄露 + 依赖 CVE 都阻断；
    # blocker = 仅高置信密钥泄露阻断，CVE 只记证据不阻断（项目级 quality_gate
    # 的 fail_on 不再影响安全门，避免关质量门时静默放宽安全策略）。
    security_fail_on: str = "major"
    # 任务正文/返工输入保留的结构化问题条数上限（按严重度优先：blocker →
    # major → minor，同级保持原顺序）；完整清单仍在运行台账工件中，避免多轮
    # 返工把任务正文和上下文撑爆。
    max_issues: int = 100
    # 审查证据契约：blocker/major 必须附验收标准与证据（或复现命令），缺失
    # 自动降级为提示，防止无依据的“挑刺”阻断合入。
    require_evidence: bool = True
    # 返工轮完成前必须运行相关测试/构建并留下成功证据；review_no_tests 可豁免。
    require_rework_verification: bool = True
    # 审查问题提供 repro_command 时，由系统复跑核验“测试确实失败”；退出码 0
    # 视为未复现并降级。只允许白名单内 test/build/lint/typecheck 类命令。
    verify_repro: bool = True


LOCAL_DEBUG_BROWSERS = ("auto", "chrome", "edge")


@dataclass
class LocalDebugConfig:
    """本地调试工具配置（驱动 Chrome/Edge 与开发服务）。"""

    browser: str = "auto"                   # auto | chrome | edge
    browser_executable: str = ""           # 手动指定可执行文件绝对路径
    headless: bool = True                  # 是否以无头模式运行
    allowed_hosts: list[str] = field(default_factory=lambda: ["localhost", "127.0.0.1", "::1"])
    navigation_timeout_seconds: int = 30   # 页面导航及等待超时（秒，5~300）
    service_ready_timeout_seconds: int = 60  # 开发服务就绪探针超时（秒，5~600）
    max_services: int = 3                  # 单任务最大后台服务数（1~10）
    artifacts_retention_days: int = 7      # 截图工件保留天数（0=不清理）


@dataclass
class GitConfig:
    """Git 自动化工作流配置：任务完成后的提交与合并策略。"""

    # 任务完成后是否自动提交代码并合并回主分支（默认 False 关闭：改动直接保留在工作区供人工检查）
    commit_and_merge: bool = False
    # Agent 自动提交的作者身份（空 = 跟随环境/仓库现有 git config）；
    # 企业审计场景用它区分「Agent 提交」与「人工提交」
    author_name: str = ""
    author_email: str = ""


@dataclass
class StorageTargetConfig:
    """一个存储目标（备份/归档共用）：local / webdav / s3 三选一，按 type 取用字段。"""

    type: str = "local"            # local | webdav | s3
    dir: str = ""                  # local：备份目录（相对配置目录或绝对路径；空 = backups）
    url: str = ""                  # webdav：目录 URL
    username: str = ""             # webdav：Basic Auth 用户名
    password: str = ""      # webdav：Basic Auth 密码
    endpoint: str = ""             # s3：endpoint（MinIO 等 path-style；空 = AWS）
    bucket: str = ""               # s3：桶名
    region: str = ""               # s3：region（空默认 us-east-1）
    access_key: str = ""           # s3：Access Key
    secret_key: str = ""           # s3：Secret Key
    session_token: str = ""        # s3：可选会话令牌


@dataclass
class BackupConfig:
    """配置自动备份（1.0 稳定化 S2）：升级前自动备份 + 推送到指定存储目标。"""

    enabled: bool = False
    target: str = "local"          # storage_targets 中的目标名；local 为内置默认
    keep_last: int = 10
    # 定时自动备份
    schedule_enabled: bool = False
    schedule_interval: int = 1     # 间隔数值
    schedule_unit: str = "days"    # hours | days | weeks | months


@dataclass
class ArchiveConfig:
    """项目任务归档（评估⑤）：点时间快照推送到指定存储目标。"""

    enabled: bool = False
    target: str = "local"
    include_runs: bool = False     # 是否附带 runs/<项目> 运行台账（审计留痕）
    keep_last: int = 10


APPROVAL_PROVIDER_TYPES = ("gitlab", "github", "feishu", "dingtalk", "fake")
_PROVIDER_SECRET_FIELDS = ("token", "callback_secret", "app_secret")


@dataclass
class ApprovalProviderConfig:
    """外部审批 Provider 的配置（一个具名实例对应一个审批系统）。"""

    type: str = "gitlab"
    base_url: str = ""
    project_id: str = ""          # GitLab
    repo: str = ""                # GitHub: owner/name
    token: str = ""               # GitLab/GitHub 访问令牌
    callback_secret: str = ""     # 回调 HMAC 共享密钥
    app_id: str = ""              # 飞书
    app_secret: str = ""          # 飞书 / 钉钉应用密钥
    approval_code: str = ""       # 飞书审批定义码
    app_key: str = ""             # 钉钉应用 key
    process_code: str = ""        # 钉钉审批模板码
    originator_user_id: str = ""  # 飞书 user_id / 钉钉发起人 userid
    dept_id: int = -1             # 钉钉发起部门（-1 = 根部门）
    form_widget_id: str = ""      # 飞书审批表单文本控件 ID（可选）
    # 钉钉审批表单值：[{"name": "单行输入框", "value": "..."}]
    # 真实模板通常至少有一个控件，表单为空会被钉钉以 820001 拒绝
    form_component_values: list[dict[str, str]] = field(default_factory=list)
    verify_tls: bool = True
    timeout_seconds: int = 10


def _provider_text(raw: dict, key: str, limit: int = 500) -> str:
    value = raw.get(key, "")
    if value is None:
        return ""
    text = str(value).strip()
    if len(text) > limit or "\x00" in text:
        raise ValueError(f"approval_providers.{key} 必须是 {limit} 字符以内的字符串")
    return text


def parse_approval_providers(raw: Any) -> dict[str, ApprovalProviderConfig]:
    """解析 approval_providers 注册表；敏感值只做类型/长度校验。"""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("approval_providers 配置必须是字典（名称: 配置）。")
    if len(raw) > 20:
        raise ValueError("approval_providers 最多 20 个 Provider")
    out: dict[str, ApprovalProviderConfig] = {}
    for name, item in raw.items():
        key = str(name or "").strip()
        if not key or len(key) > 64:
            raise ValueError("approval_providers 的 Provider 名称必须是 1~64 字符")
        if not isinstance(item, dict):
            raise ValueError(f"approval_providers.{key} 必须是字典（键值对）。")
        ptype = str(item.get("type") or "").strip().lower()
        if ptype not in APPROVAL_PROVIDER_TYPES:
            raise ValueError(
                f"approval_providers.{key}.type 只能是 "
                + " / ".join(APPROVAL_PROVIDER_TYPES))
        timeout_raw = item.get("timeout_seconds", 10)
        if isinstance(timeout_raw, bool) or not isinstance(timeout_raw, int):
            raise ValueError(f"approval_providers.{key}.timeout_seconds 必须是整数")
        if not 1 <= timeout_raw <= 60:
            raise ValueError(
                f"approval_providers.{key}.timeout_seconds 必须在 1~60 秒之间")
        verify_tls = item.get("verify_tls", True)
        if not isinstance(verify_tls, bool):
            raise ValueError(f"approval_providers.{key}.verify_tls 必须是布尔值")
        dept_raw = item.get("dept_id", -1)
        if isinstance(dept_raw, bool) or not isinstance(dept_raw, int):
            raise ValueError(f"approval_providers.{key}.dept_id 必须是整数")
        form_values_raw = item.get("form_component_values") or []
        if not isinstance(form_values_raw, list):
            raise ValueError(
                f"approval_providers.{key}.form_component_values 必须是数组")
        if len(form_values_raw) > 50:
            raise ValueError(
                f"approval_providers.{key}.form_component_values 最多 50 项")
        form_values: list[dict[str, str]] = []
        for idx, entry in enumerate(form_values_raw):
            if not isinstance(entry, dict):
                raise ValueError(
                    f"approval_providers.{key}.form_component_values "
                    f"第 {idx + 1} 项必须是对象")
            cname = str(entry.get("name") or "").strip()
            cvalue = str(entry.get("value") or "")
            if not cname or len(cname) > 200 or "\x00" in cname:
                raise ValueError(
                    f"approval_providers.{key}.form_component_values "
                    f"第 {idx + 1} 项 name 必须是 1~200 字符")
            if len(cvalue) > 2000 or "\x00" in cvalue:
                raise ValueError(
                    f"approval_providers.{key}.form_component_values "
                    f"第 {idx + 1} 项 value 最多 2000 字符")
            form_values.append({"name": cname, "value": cvalue})
        cfg = ApprovalProviderConfig(
            type=ptype,
            base_url=_provider_text(item, "base_url"),
            project_id=_provider_text(item, "project_id"),
            repo=_provider_text(item, "repo"),
            token=_provider_text(item, "token"),
            callback_secret=_provider_text(item, "callback_secret"),
            app_id=_provider_text(item, "app_id"),
            app_secret=_provider_text(item, "app_secret"),
            approval_code=_provider_text(item, "approval_code"),
            app_key=_provider_text(item, "app_key"),
            process_code=_provider_text(item, "process_code"),
            originator_user_id=_provider_text(item, "originator_user_id"),
            dept_id=int(dept_raw),
            form_widget_id=_provider_text(item, "form_widget_id"),
            form_component_values=form_values,
            verify_tls=verify_tls,
            timeout_seconds=int(timeout_raw),
        )
        missing: list[str] = []
        if ptype == "gitlab":
            missing = [f for f in ("project_id", "token") if not getattr(cfg, f)]
        elif ptype == "github":
            missing = [f for f in ("repo", "token") if not getattr(cfg, f)]
            if cfg.repo and "/" not in cfg.repo:
                raise ValueError(
                    f"approval_providers.{key}.repo 必须是 owner/name 形式")
        elif ptype == "feishu":
            missing = [f for f in ("app_id", "app_secret", "approval_code",
                                   "originator_user_id")
                       if not getattr(cfg, f)]
        elif ptype == "dingtalk":
            missing = [f for f in ("app_key", "app_secret", "process_code",
                                   "originator_user_id")
                       if not getattr(cfg, f)]
        if missing:
            raise ValueError(
                f"approval_providers.{key}（{ptype}）缺少字段："
                + ", ".join(missing))
        out[key] = cfg
    return out


def provider_to_yaml(provider: ApprovalProviderConfig) -> dict:
    return {
        "type": provider.type,
        "base_url": provider.base_url,
        "project_id": provider.project_id,
        "repo": provider.repo,
        "token": provider.token,
        "callback_secret": provider.callback_secret,
        "app_id": provider.app_id,
        "app_secret": provider.app_secret,
        "approval_code": provider.approval_code,
        "app_key": provider.app_key,
        "process_code": provider.process_code,
        "originator_user_id": provider.originator_user_id,
        "dept_id": provider.dept_id,
        "form_widget_id": provider.form_widget_id,
        "form_component_values": [dict(v) for v in provider.form_component_values],
        "verify_tls": provider.verify_tls,
        "timeout_seconds": provider.timeout_seconds,
    }


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def parse_approvers(raw: Any) -> dict[str, dict[str, str]]:
    """解析 approvers 注册表：email → {provider: 身份}。

    email 是 quorum 的唯一计数口径；同一 Provider 身份不得映射多个 email。
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("approvers 配置必须是字典（email: Provider 身份）。")
    if len(raw) > 200:
        raise ValueError("approvers 最多 200 个 email")
    out: dict[str, dict[str, str]] = {}
    seen_identity: dict[str, str] = {}
    for raw_email, identities in raw.items():
        email = str(raw_email or "").strip().lower()
        if not _EMAIL_RE.match(email) or len(email) > 254:
            raise ValueError(f"approvers 的 email 不合法：{raw_email!r}")
        if email in out:
            raise ValueError(f"approvers 存在重复 email：{email}")
        if not isinstance(identities, dict):
            raise ValueError(f"approvers.{email} 必须是 Provider 身份字典")
        ids: dict[str, str] = {}
        for provider, identity in identities.items():
            pname = str(provider or "").strip().lower()
            if pname not in APPROVAL_PROVIDER_TYPES:
                raise ValueError(
                    f"approvers.{email} 存在未知 Provider：{provider}")
            value = str(identity or "").strip()
            if not value or len(value) > 200 or "\x00" in value:
                raise ValueError(
                    f"approvers.{email}.{pname} 必须是 1~200 字符的非空身份")
            map_key = f"{pname}:{value.casefold()}"
            if map_key in seen_identity and seen_identity[map_key] != email:
                raise ValueError(
                    f"Provider 身份 {pname}:{value} 同时映射到 "
                    f"{seen_identity[map_key]} 与 {email}")
            seen_identity[map_key] = email
            ids[pname] = value
        if not ids:
            raise ValueError(f"approvers.{email} 至少配置一个 Provider 身份")
        out[email] = ids
    return out


@dataclass
class RiskApprovalConfig:
    """合入前风险审批：Phase 1 单人 + Phase 2 外部 Provider 会签。"""

    enabled: bool = False
    # low / medium / high → off | single | quorum
    policy: dict[str, str] = field(default_factory=lambda: {
        "low": "off", "medium": "off", "high": "single"})
    timeout_minutes: int = 60
    extra_high_risk_paths: list[str] = field(default_factory=list)
    # Phase 2：quorum 使用的外部 Provider 与审批人白名单
    provider: str = ""
    quorum: dict[str, int] = field(default_factory=dict)
    allowed_approvers: dict[str, list[str]] = field(default_factory=dict)
    callback_url: str = ""
    poll_interval_seconds: int = 20


_RISK_LEVELS = ("low", "medium", "high")
_RISK_POLICIES = ("off", "single", "quorum")


def parse_risk_approval_config(
        raw: Any, *,
        providers: dict[str, ApprovalProviderConfig] | None = None,
        approvers: dict[str, dict[str, str]] | None = None) -> RiskApprovalConfig:
    """解析/校验全局 risk_approval 配置（load_config 与看板保存共用）。"""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("risk_approval 配置必须是字典（键值对）。")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("risk_approval.enabled 必须是布尔值")
    policy_raw = raw.get("policy") or {}
    if not isinstance(policy_raw, dict):
        raise ValueError("risk_approval.policy 必须是字典（low/medium/high）。")
    unknown = sorted(set(policy_raw) - set(_RISK_LEVELS))
    if unknown:
        raise ValueError(
            f"risk_approval.policy 存在未知等级：{', '.join(unknown)}")
    policy = {"low": "off", "medium": "off", "high": "single"}
    for level in _RISK_LEVELS:
        raw_value = policy_raw.get(level, policy[level])
        # YAML 1.1 会把未加引号的 off/on 解析为 bool；兼容为 off/single
        if isinstance(raw_value, bool):
            value = "single" if raw_value else "off"
        else:
            value = str(raw_value or "").strip().lower()
        if value in _RISK_POLICIES:
            policy[level] = value
        elif value in ("two", "2"):
            # 兼容旧文档的写法：2 人 → quorum（具体人数仍由 quorum 配置决定）
            policy[level] = "quorum"
        else:
            raise ValueError(
                f"risk_approval.policy.{level} 只能是 off / single / quorum")
    timeout_raw = raw.get("timeout_minutes", 60)
    if isinstance(timeout_raw, bool) or not isinstance(timeout_raw, int):
        raise ValueError("risk_approval.timeout_minutes 必须是整数")
    if not 1 <= timeout_raw <= 1440:
        raise ValueError("risk_approval.timeout_minutes 必须在 1~1440 分钟之间")
    extra_raw = raw.get("extra_high_risk_paths") or []
    if not isinstance(extra_raw, list):
        raise ValueError("risk_approval.extra_high_risk_paths 必须是字符串列表")
    if len(extra_raw) > 50:
        raise ValueError("risk_approval.extra_high_risk_paths 最多 50 条")
    extra: list[str] = []
    for idx, item in enumerate(extra_raw):
        pattern = str(item or "").strip()
        if not pattern or len(pattern) > 200 or "\x00" in pattern:
            raise ValueError(
                f"risk_approval.extra_high_risk_paths 第 {idx + 1} 条必须是 "
                "1~200 字符的非空路径 glob")
        if pattern not in extra:
            extra.append(pattern)

    provider_name = str(raw.get("provider") or "").strip()
    if provider_name and providers is not None and provider_name not in providers:
        raise ValueError(f"risk_approval.provider 不存在：{provider_name}")
    if provider_name and providers is None:
        raise ValueError("risk_approval.provider 需要同时配置 approval_providers")

    quorum_raw = raw.get("quorum") or {}
    if not isinstance(quorum_raw, dict):
        raise ValueError("risk_approval.quorum 必须是字典（等级: 人数）。")
    unknown = sorted(set(quorum_raw) - set(_RISK_LEVELS))
    if unknown:
        raise ValueError(
            f"risk_approval.quorum 存在未知等级：{', '.join(unknown)}")
    quorum: dict[str, int] = {}
    for level, value in quorum_raw.items():
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"risk_approval.quorum.{level} 必须是整数")
        if not 2 <= value <= 20:
            raise ValueError(f"risk_approval.quorum.{level} 必须在 2~20 之间")
        quorum[level] = value

    allow_raw = raw.get("allowed_approvers") or {}
    if not isinstance(allow_raw, dict):
        raise ValueError(
            "risk_approval.allowed_approvers 必须是字典（等级: email 列表）。")
    unknown = sorted(set(allow_raw) - set(_RISK_LEVELS))
    if unknown:
        raise ValueError(
            "risk_approval.allowed_approvers 存在未知等级："
            + ", ".join(unknown))
    allowed: dict[str, list[str]] = {}
    for level, values in allow_raw.items():
        if not isinstance(values, list):
            raise ValueError(
                f"risk_approval.allowed_approvers.{level} 必须是 email 列表")
        if len(values) > 100:
            raise ValueError(
                f"risk_approval.allowed_approvers.{level} 最多 100 个 email")
        emails: list[str] = []
        for item in values:
            email = str(item or "").strip().lower()
            if not _EMAIL_RE.match(email) or len(email) > 254:
                raise ValueError(
                    f"risk_approval.allowed_approvers.{level} 存在非法 email："
                    f"{item!r}")
            if email not in emails:
                emails.append(email)
        allowed[level] = emails

    callback_url = str(raw.get("callback_url") or "").strip()
    if len(callback_url) > 500:
        raise ValueError("risk_approval.callback_url 最多 500 字符")
    if callback_url:
        if "{provider}" not in callback_url:
            raise ValueError(
                "risk_approval.callback_url 必须包含 {provider} 占位符")
        lower = callback_url.lower()
        if not (lower.startswith("https://")
                or lower.startswith("http://127.0.0.1")
                or lower.startswith("http://localhost")):
            raise ValueError(
                "risk_approval.callback_url 必须是 https；"
                "仅本地开发允许 http://127.0.0.1 或 http://localhost")

    poll_raw = raw.get("poll_interval_seconds", 20)
    if isinstance(poll_raw, bool) or not isinstance(poll_raw, int):
        raise ValueError("risk_approval.poll_interval_seconds 必须是整数")
    if not 5 <= poll_raw <= 300:
        raise ValueError(
            "risk_approval.poll_interval_seconds 必须在 5~300 秒之间")

    selected = providers.get(provider_name) if providers else None
    for level in _RISK_LEVELS:
        if policy[level] != "quorum":
            continue
        if not provider_name:
            raise ValueError(
                f"risk_approval.policy.{level}=quorum 时必须配置 provider")
        if providers is not None and provider_name not in providers:
            raise ValueError(
                f"risk_approval.provider 不存在：{provider_name}")
        need = quorum.get(level)
        if not need:
            raise ValueError(
                f"risk_approval.policy.{level}=quorum 时必须配置 "
                f"quorum.{level}（>=2）")
        emails = allowed.get(level) or []
        if len(emails) < need:
            raise ValueError(
                f"risk_approval.allowed_approvers.{level} 至少需要 "
                f"{need} 个不同 email")
        if approvers is not None:
            missing = [e for e in emails if e not in approvers]
            if missing:
                raise ValueError(
                    f"risk_approval.allowed_approvers.{level} 中的 email "
                    f"未在 approvers 注册：{', '.join(missing)}")
            if selected is not None:
                missing_ids = [
                    e for e in emails
                    if selected.type not in approvers.get(e, {})
                ]
                if missing_ids:
                    raise ValueError(
                        f"approvers 缺少 {selected.type} 身份："
                        + ", ".join(missing_ids))
        if callback_url and selected is not None and not selected.callback_secret:
            raise ValueError(
                f"配置了 callback_url 时 Provider {provider_name} 必须设置 "
                "callback_secret")

    return RiskApprovalConfig(
        enabled=enabled, policy=policy,
        timeout_minutes=int(timeout_raw), extra_high_risk_paths=extra,
        provider=provider_name, quorum=quorum, allowed_approvers=allowed,
        callback_url=callback_url,
        poll_interval_seconds=int(poll_raw))


def _parse_storage_target(name: str, raw: object) -> StorageTargetConfig:
    """解析 storage_targets 单个条目并做基本字段校验。"""
    if not isinstance(raw, dict):
        raise ValueError(f"storage_targets.{name} 必须是字典（键值对）。")
    t = str(raw.get("type") or "local").strip().lower()
    if t not in ("local", "webdav", "s3"):
        raise ValueError(f"storage_targets.{name}.type 只能是 local / webdav / s3（当前：{t or '空'}）")
    cfg = StorageTargetConfig(
        type=t,
        dir=str(raw.get("dir") or "").strip(),
        url=str(raw.get("url") or "").strip(),
        username=str(raw.get("username") or ""),
        password=str(raw.get("password") or ""),
        endpoint=str(raw.get("endpoint") or "").strip(),
        bucket=str(raw.get("bucket") or "").strip(),
        region=str(raw.get("region") or "").strip(),
        access_key=str(raw.get("access_key") or ""),
        secret_key=str(raw.get("secret_key") or ""),
        session_token=str(raw.get("session_token") or ""),
    )
    if t == "webdav" and not cfg.url.startswith(("http://", "https://")):
        raise ValueError(f"storage_targets.{name}.url 必须以 http(s):// 开头")
    if t == "s3" and not cfg.bucket:
        raise ValueError(f"storage_targets.{name}.bucket 不能为空（s3 目标）")
    return cfg


def resolve_storage_target(targets: dict[str, StorageTargetConfig], name: str) -> StorageTargetConfig:
    """按名取存储目标；local 为内置隐含目标（未配置也可用）。"""
    name = (name or "").strip()
    if name in targets:
        return targets[name]
    if name in ("", "local"):
        return StorageTargetConfig(type="local")
    raise ValueError(f"存储目标 {name!r} 不在 storage_targets 中")


def storage_target_to_yaml(t: StorageTargetConfig) -> dict:
    """存储目标 → YAML 字典（写盘用，按 type 只落该类型相关字段）。"""
    d: dict = {"type": t.type}
    if t.type == "local":
        if t.dir:
            d["dir"] = t.dir
    elif t.type == "webdav":
        d["url"] = t.url
        if t.username:
            d["username"] = t.username
        if t.password:
            d["password"] = t.password
    elif t.type == "s3":
        d["endpoint"] = t.endpoint
        d["bucket"] = t.bucket
        if t.region:
            d["region"] = t.region
        d["access_key"] = t.access_key
        d["secret_key"] = t.secret_key
        if t.session_token:
            d["session_token"] = t.session_token
    return d


def resolve_git_author(global_git: GitConfig, project: ProjectConfig) -> tuple[str, str] | None:
    """生效提交身份：项目覆盖（非空）优先，其次全局；两者皆空返回 None（跟随环境）。"""
    name = (project.git_author_name if project.git_author_name is not None
            else global_git.author_name) or ""
    email = (project.git_author_email if project.git_author_email is not None
             else global_git.author_email) or ""
    if name.strip() and email.strip():
        return (name.strip(), email.strip())
    return None


def resolve_commit_and_merge(global_git: GitConfig, project: ProjectConfig) -> bool:
    """项目生效的代码提交与合并开关：项目覆盖优先，None = 跟随全局（全局默认 False 关闭）。"""
    if project.commit_and_merge is not None:
        return bool(project.commit_and_merge)
    return bool(global_git.commit_and_merge)


def resolve_worktree_isolation(global_git: GitConfig, project: ProjectConfig) -> bool:
    """项目生效的 Worktree 沙盒隔离开关：项目小组模式下强制开启（不影响人工把关最终提交）。"""
    if project.team is not None and project.team.enabled:
        return True
    return resolve_commit_and_merge(global_git, project)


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


def resolve_debug_hosts(global_cfg: LocalDebugConfig, project_hosts: list[str] | None) -> list[str]:
    """解析项目生效的主机白名单（全局 ∪ 项目追加，只增不减）。"""
    base = list(global_cfg.allowed_hosts or ["localhost", "127.0.0.1", "::1"])
    if not project_hosts:
        return base
    combined = list(base)
    seen = {h.lower() for h in base}
    for h in project_hosts:
        clean = h.strip("[]").lower()
        if clean and clean not in seen:
            seen.add(clean)
            combined.append(clean)
    return combined


def validate_permission_mode(value: object, context: str = "permissions.mode") -> str:
    mode = str(value or "").strip()
    if mode not in PERMISSION_MODES:
        raise ValueError(f"{context} 只能是 {' / '.join(PERMISSION_MODES)}（当前：{mode or '空'}）")
    return mode


@dataclass
class SubagentConfig:
    """子代理并发预算：按厂商配额自适应地限制「在途大模型请求数」。

    与 delegate_explore 的单次 4 个熔断值是两回事——那个管「一次能派几个」，
    这个管「真正打给厂商的并发请求有几个」。厂商从不公开自己的并发上限，
    所以 adaptive 打开时用 AIMD 逼近：撞 429 就对半砍，成功了慢慢爬回来。
    """

    max_parallel: int = 4   # 同一配额池（base_url+api_key+model）的在途请求上限
    adaptive: bool = True   # 按 429 / Retry-After 自动降并发，成功后逐步爬回


# 任务审批到期动作（docs/design-task-comments-approval.md §2）
TASK_APPROVAL_TIMEOUT_ACTIONS = ("block", "reject", "remind")


@dataclass
class TaskApprovalConfig:
    """任务级人类审批门（roadmap #12）：任务在执行前挂起等人同意。

    enabled 是「未标注任务」的全局默认——任务 frontmatter 的
    requires_human_approval 显式 true/false 始终优先（任务标注 > 全局开关）。
    timeout_minutes=0 表示不超时，一直等到人工处理。
    """

    enabled: bool = False
    timeout_minutes: int = 0        # 0 = 不超时；1~10080
    timeout_action: str = "block"   # block / reject / remind


@dataclass
class TaskCommentsConfig:
    """任务评论区 @Agent 只读意见（roadmap #11）的并发与预算上限。"""

    enabled: bool = True
    max_concurrent: int = 2         # 全局在途 @Agent 运行数
    max_per_task: int = 1           # 单任务并发
    max_per_task_daily: int = 20    # 单任务每日 @Agent 运行上限
    max_turns: int = 8              # 单次只读探索轮数上限


def _cfg_int(raw: dict, key: str, default: int, lo: int, hi: int,
             context: str) -> int:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise ValueError(f"{context}.{key} 必须是 {lo}~{hi} 之间的整数")
    return value


def _cfg_bool(raw: dict, key: str, default: bool, context: str) -> bool:
    value = raw.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"{context}.{key} 必须是布尔值")
    return value


def parse_task_approval_config(raw: Any) -> TaskApprovalConfig:
    """解析/校验 task_approval 配置（load_config 与看板保存共用）。"""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("task_approval 配置必须是字典（键值对）。")
    action = str(raw.get("timeout_action") or "block").strip().lower()
    if action not in TASK_APPROVAL_TIMEOUT_ACTIONS:
        raise ValueError(
            "task_approval.timeout_action 只能是 "
            + " / ".join(TASK_APPROVAL_TIMEOUT_ACTIONS))
    return TaskApprovalConfig(
        enabled=_cfg_bool(raw, "enabled", False, "task_approval"),
        timeout_minutes=_cfg_int(raw, "timeout_minutes", 0, 0, 10080,
                                 "task_approval"),
        timeout_action=action,
    )


def parse_task_comments_config(raw: Any) -> TaskCommentsConfig:
    """解析/校验 task_comments 配置（load_config 与看板保存共用）。"""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("task_comments 配置必须是字典（键值对）。")
    return TaskCommentsConfig(
        enabled=_cfg_bool(raw, "enabled", True, "task_comments"),
        max_concurrent=_cfg_int(raw, "max_concurrent", 2, 1, 8, "task_comments"),
        max_per_task=_cfg_int(raw, "max_per_task", 1, 1, 4, "task_comments"),
        max_per_task_daily=_cfg_int(raw, "max_per_task_daily", 20, 1, 500,
                                    "task_comments"),
        max_turns=_cfg_int(raw, "max_turns", 8, 1, 20, "task_comments"),
    )


# ---- 外部告警配置解析（load_config 与看板保存共用） ----

def _alert_text(value: Any, context: str, *, limit: int = 500,
                allow_newlines: bool = False) -> str:
    text = str(value or "").strip()
    if not allow_newlines and any(ch in text for ch in "\r\n"):
        raise ValueError(f"{context} 不能包含换行")
    if len(text) > limit:
        raise ValueError(f"{context} 超过 {limit} 字符")
    return text


def _alert_list(value: Any, context: str, *, limit: int = 50,
                item_limit: int = 200) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        items = [x.strip() for x in value.split(",")]
    elif isinstance(value, (list, tuple)):
        items = [str(x).strip() for x in value]
    else:
        raise ValueError(f"{context} 必须是列表或逗号分隔字符串")
    out: list[str] = []
    for item in items:
        if not item:
            continue
        if len(item) > item_limit:
            raise ValueError(f"{context} 单项超过 {item_limit} 字符")
        if item not in out:
            out.append(item)
    if len(out) > limit:
        raise ValueError(f"{context} 最多 {limit} 项")
    return out


def _parse_alert_rule(kind: str, raw: Any, base: AlertRuleConfig) -> AlertRuleConfig:
    ctx = f"alerts.rules.{kind}"
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"{ctx} 必须是字典（键值对）。")
    channels_raw = raw.get("channels", base.channels)
    if isinstance(channels_raw, str):
        channels_raw = [x.strip() for x in channels_raw.split(",") if x.strip()]
    if not isinstance(channels_raw, (list, tuple)):
        raise ValueError(f"{ctx}.channels 必须是列表")
    channels: list[str] = []
    for item in channels_raw:
        name = str(item or "").strip().lower()
        if name not in ALERT_CHANNELS:
            raise ValueError(f"{ctx}.channels 只支持 {' / '.join(ALERT_CHANNELS)}")
        if name not in channels:
            channels.append(name)
    return AlertRuleConfig(
        enabled=_cfg_bool(raw, "enabled", base.enabled, ctx),
        channels=channels,
        cooldown_seconds=_cfg_int(
            raw, "cooldown_seconds", base.cooldown_seconds, 0, 86400, ctx),
        repeat_interval_seconds=_cfg_int(
            raw, "repeat_interval_seconds", base.repeat_interval_seconds, 0, 86400, ctx),
        max_repeats=_cfg_int(raw, "max_repeats", base.max_repeats, 0, 100, ctx),
        projects=_alert_list(raw.get("projects", base.projects), f"{ctx}.projects"),
        priorities=_alert_list(raw.get("priorities", base.priorities), f"{ctx}.priorities"),
    )


def _parse_alert_email(raw: Any, base: AlertEmailConfig) -> AlertEmailConfig:
    ctx = "alerts.email"
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"{ctx} 必须是字典（键值对）。")
    enabled = _cfg_bool(raw, "enabled", base.enabled, ctx)
    host = _alert_text(raw.get("smtp_host", base.smtp_host), f"{ctx}.smtp_host", limit=255)
    security = str(raw.get("security", base.security) or "ssl").strip().lower()
    if security not in ALERT_SMTP_SECURITY:
        raise ValueError(f"{ctx}.security 只支持 {' / '.join(ALERT_SMTP_SECURITY)}")
    username = _alert_text(raw.get("username", base.username), f"{ctx}.username", limit=320)
    password = str(raw.get("password", base.password) or "")
    password_ref = str(raw.get("password_ref", base.password_ref) or "").strip()
    from_addr = _alert_text(
        raw.get("from", raw.get("from_addr", base.from_addr)),
        f"{ctx}.from", limit=320)
    to = _alert_list(raw.get("to", base.to), f"{ctx}.to", limit=20, item_limit=320)
    for addr in to:
        parsed = parseaddr(addr)[1]
        if not parsed or "@" not in parsed or any(ch.isspace() for ch in parsed):
            raise ValueError(f"{ctx}.to 含非法邮箱地址：{addr}")
    subject_prefix = _alert_text(
        raw.get("subject_prefix", base.subject_prefix), f"{ctx}.subject_prefix",
        limit=40) or "[Orcsy]"
    if enabled:
        if not host:
            raise ValueError(f"{ctx}.smtp_host 不能为空（启用邮件告警时必填）")
        if not to:
            raise ValueError(f"{ctx}.to 至少配置一个收件人（启用邮件告警时必填）")
        if not (from_addr or username):
            raise ValueError(f"{ctx}.from 不能为空（启用邮件告警时必填）")
    return AlertEmailConfig(
        enabled=enabled,
        smtp_host=host,
        smtp_port=_cfg_int(raw, "smtp_port", base.smtp_port, 1, 65535, ctx),
        security=security,
        username=username,
        password=password,
        password_ref=password_ref,
        from_addr=from_addr,
        to=to,
        subject_prefix=subject_prefix,
        verify_tls=_cfg_bool(raw, "verify_tls", base.verify_tls, ctx),
        timeout_seconds=_cfg_int(
            raw, "timeout_seconds", base.timeout_seconds, 1, 120, ctx),
    )


def _parse_alert_webhook(raw: Any, base: AlertWebhookConfig) -> AlertWebhookConfig:
    ctx = "alerts.webhook"
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"{ctx} 必须是字典（键值对）。")
    enabled = _cfg_bool(raw, "enabled", base.enabled, ctx)
    url = _alert_text(raw.get("url", base.url), f"{ctx}.url", limit=2000)
    if url:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError(f"{ctx}.url 必须以 http(s):// 开头且包含主机名")
        if any(ch.isspace() for ch in url):
            raise ValueError(f"{ctx}.url 不能包含空白字符")
    if enabled and not url:
        raise ValueError(f"{ctx}.url 不能为空（启用 Webhook 告警时必填）")
    headers_raw = raw.get("headers", base.headers)
    if headers_raw is None:
        headers_raw = {}
    if not isinstance(headers_raw, dict):
        raise ValueError(f"{ctx}.headers 必须是字典（键值对）。")
    if len(headers_raw) > 30:
        raise ValueError(f"{ctx}.headers 最多 30 项")
    headers: dict[str, str] = {}
    for key, value in headers_raw.items():
        name = _alert_text(key, f"{ctx}.headers 的键", limit=100)
        if not name:
            raise ValueError(f"{ctx}.headers 的键不能为空")
        headers[name] = _alert_text(value, f"{ctx}.headers.{name}", limit=1000)
    return AlertWebhookConfig(
        enabled=enabled,
        url=url,
        secret=str(raw.get("secret", base.secret) or ""),
        secret_ref=str(raw.get("secret_ref", base.secret_ref) or "").strip(),
        verify_tls=_cfg_bool(raw, "verify_tls", base.verify_tls, ctx),
        timeout_seconds=_cfg_int(
            raw, "timeout_seconds", base.timeout_seconds, 1, 120, ctx),
        headers=headers,
    )


def parse_alerts_config(raw: Any, *, current: AlertConfig | None = None) -> AlertConfig:
    """解析/校验 alerts 配置（load_config 与看板保存共用；缺键沿用当前值）。"""
    base = current or AlertConfig()
    if raw is None:
        return base
    if not isinstance(raw, dict):
        raise ValueError("alerts 配置必须是字典（键值对）。")
    language = str(raw.get("language", base.language) or "zh").strip().lower()
    if language not in ("zh", "en"):
        raise ValueError("alerts.language 只支持 zh / en")
    raw_rules = raw.get("rules")
    if raw_rules is None:
        rules = dict(base.rules)
    elif not isinstance(raw_rules, dict):
        raise ValueError("alerts.rules 必须是字典（键值对）。")
    else:
        rules = dict(base.rules)
        defaults = _default_alert_rules()
        for kind in ALERT_RULE_KINDS:
            default_rule = rules.get(kind) or defaults[kind]
            rules[kind] = _parse_alert_rule(
                kind, raw_rules.get(kind), default_rule)
        # 预留/未来事件：保留配置原样，避免保存时被静默丢弃（当前无发送源）
        for kind, rule_raw in raw_rules.items():
            if kind in ALERT_RULE_KINDS:
                continue
            rules[str(kind)] = _parse_alert_rule(
                str(kind), rule_raw, AlertRuleConfig())
    return AlertConfig(
        enabled=_cfg_bool(raw, "enabled", base.enabled, "alerts"),
        scan_seconds=_cfg_int(raw, "scan_seconds", base.scan_seconds, 10, 300, "alerts"),
        max_per_minute=_cfg_int(
            raw, "max_per_minute", base.max_per_minute, 1, 600, "alerts"),
        language=language,
        email=_parse_alert_email(raw.get("email"), base.email),
        webhook=_parse_alert_webhook(raw.get("webhook"), base.webhook),
        rules=rules,
    )


@dataclass
class AppConfig:
    llm: LLMConfig = field(default_factory=LLMConfig)
    scheduler: SchedulerConfig = field(default_factory=SchedulerConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    runlog: RunLogConfig = field(default_factory=RunLogConfig)
    budget: BudgetConfig = field(default_factory=BudgetConfig)
    resilience: ResilienceConfig = field(default_factory=ResilienceConfig)
    egress: EgressConfig = field(default_factory=EgressConfig)
    web: WebConfig = field(default_factory=WebConfig)
    update: UpdateConfig = field(default_factory=UpdateConfig)
    tools: ToolsConfig = field(default_factory=ToolsConfig)
    commands: CommandsConfig = field(default_factory=CommandsConfig)
    env: EnvConfig = field(default_factory=EnvConfig)
    permissions: PermissionsConfig = field(default_factory=PermissionsConfig)
    operation_policy: OperationPolicyConfig = field(default_factory=OperationPolicyConfig)
    exec_sandbox: ExecSandboxConfig = field(default_factory=ExecSandboxConfig)
    transactional_sandbox: TransactionalSandboxConfig = field(
        default_factory=TransactionalSandboxConfig)
    code_graph: CodeGraphConfig = field(default_factory=CodeGraphConfig)
    lsp: LspConfig = field(default_factory=LspConfig)
    replan: ReplanConfig = field(default_factory=ReplanConfig)
    notify: NotifyConfig = field(default_factory=NotifyConfig)
    alerts: AlertConfig = field(default_factory=AlertConfig)
    masking: MaskingConfig = field(default_factory=MaskingConfig)
    mirrors: MirrorsConfig = field(default_factory=MirrorsConfig)
    review: ReviewConfig = field(default_factory=ReviewConfig)
    subagent: SubagentConfig = field(default_factory=SubagentConfig)
    local_debug: LocalDebugConfig = field(default_factory=LocalDebugConfig)
    git: GitConfig = field(default_factory=GitConfig)
    backup: BackupConfig = field(default_factory=BackupConfig)
    archive: ArchiveConfig = field(default_factory=ArchiveConfig)
    approval_providers: dict[str, ApprovalProviderConfig] = field(default_factory=dict)
    approvers: dict[str, dict[str, str]] = field(default_factory=dict)
    risk_approval: RiskApprovalConfig = field(default_factory=RiskApprovalConfig)
    task_approval: TaskApprovalConfig = field(default_factory=TaskApprovalConfig)
    task_comments: TaskCommentsConfig = field(default_factory=TaskCommentsConfig)
    storage_targets: dict[str, StorageTargetConfig] = field(default_factory=dict)
    agent_profiles: dict[str, AgentProfileConfig] = field(default_factory=dict)
    # 通用 Harness 注册表（M1）：名字 → 启动契约；默认空 = 全部 builtin
    harnesses: dict[str, HarnessSpec] = field(default_factory=dict)
    projects: list[ProjectConfig] = field(default_factory=list)
    source_path: Path | None = None   # 配置文件来源（web 界面提示用户编辑位置）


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
    reasoning_effort = str(data.get("reasoning_effort") or "").strip().lower()
    if reasoning_effort and reasoning_effort not in REASONING_EFFORT_VALUES:
        raise ValueError(
            f"{context}.reasoning_effort 只能是 low / medium / high 或留空"
            f"（当前：{data.get('reasoning_effort')}）。")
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
    from .secret_store import resolve_llm_secret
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
    from .secret_store import resolve_llm_secret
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
    from .tools import TOOL_GROUPS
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
    from .tools import TOOL_GROUPS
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


def _load_log():
    """加载期日志器（惰性导入：config 处于依赖底层，避免模块级循环导入）。"""
    from .logging_setup import get_logger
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

    from .secret_store import configure_secret_store, resolve_llm_secret
    configure_secret_store(path.parent)
    llm = resolve_llm_secret(_coerce_llm(
        raw.get("llm") or {}, require_api_key=require_api_key))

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
            from .tools_cmd import check_command_allowed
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


# ---- 配置保存（从 orcsy/web.AppState._save_config 逐字拆分，Stage 3 绞杀者重构）----
# 输出与拆分前 byte-identical：字段顺序固定、注释头一致，roundtrip 测试依赖此约定

def profile_to_yaml(prof: AgentProfileConfig) -> dict:
    d: dict = {"name": prof.name, "role": prof.role}
    if prof.description:
        d["description"] = prof.description
    if prof.llm:
        d["llm"] = dict(prof.llm)
    if prof.tools:
        d["tools"] = dict(prof.tools)
    if prof.max_turns is not None:
        d["max_turns"] = prof.max_turns
    if prof.produces_code is not None:
        d["produces_code"] = prof.produces_code
    if prof.allow_test_scripts:
        d["allow_test_scripts"] = True
    if prof.extra_prompt:
        d["extra_prompt"] = prof.extra_prompt
    return d


def team_to_yaml(team: ProjectTeamConfig) -> dict:
    members = []
    for m in team.members:
        md: dict = {"id": m.id, "enabled": m.enabled}
        if m.profile:
            md["profile"] = m.profile
        if m.name:
            md["name"] = m.name
        if m.role:
            md["role"] = m.role
        if m.description:
            md["description"] = m.description
        if m.llm:
            md["llm"] = dict(m.llm)
        if m.tools:
            md["tools"] = dict(m.tools)
        if m.max_turns is not None:
            md["max_turns"] = m.max_turns
        if m.produces_code is not None:
            md["produces_code"] = m.produces_code
        if m.allow_test_scripts is not None:
            md["allow_test_scripts"] = m.allow_test_scripts
        if m.extra_prompt:
            md["extra_prompt"] = m.extra_prompt
        if m.runner:
            md["runner"] = m.runner
        if m.harness:
            md["harness"] = m.harness
        members.append(md)
    out: dict = {
        "enabled": team.enabled,
        "execution_mode": team.execution_mode,
        "max_qa_rounds": team.max_qa_rounds,
        "max_split_depth": team.max_split_depth,
        "chain_within_cycle": team.chain_within_cycle,
        "max_chain_steps_per_cycle": team.max_chain_steps_per_cycle,
    }
    if team.fallback_role:
        out["fallback_role"] = team.fallback_role
    out["members"] = members
    return out


def _llm_to_yaml(llm: LLMConfig | None) -> dict[str, Any] | None:
    """Serialize LLM config; never write api_key when an OS secret ref exists."""
    if llm is None:
        return None
    out = {
        "provider": llm.provider,
        "base_url": llm.base_url, "model": llm.model,
        "temperature": llm.temperature, "max_tokens": llm.max_tokens,
        "max_context_tokens": llm.max_context_tokens,
        "enable_thinking": llm.enable_thinking,
        "timeout_seconds": llm.timeout_seconds,
        "retry_count": llm.retry_count,
        "retry_cooldown_seconds": llm.retry_cooldown_seconds,
        "extra_body": dict(llm.extra_body),
        "tool_protocol": llm.tool_protocol,
    }
    if llm.reasoning_effort:
        out["reasoning_effort"] = llm.reasoning_effort
    if llm.api_key_ref:
        out["api_key_ref"] = llm.api_key_ref
    else:
        out["api_key"] = llm.api_key
    return out


def alert_to_yaml(a: AlertConfig) -> dict[str, Any]:
    """外部告警 → YAML 字典（写盘用；有 secret ref 时不写明文密码）。"""
    email: dict[str, Any] = {
        "enabled": a.email.enabled,
        "smtp_host": a.email.smtp_host,
        "smtp_port": a.email.smtp_port,
        "security": a.email.security,
        "username": a.email.username,
        "from": a.email.from_addr,
        "to": list(a.email.to),
        "subject_prefix": a.email.subject_prefix,
        "verify_tls": a.email.verify_tls,
        "timeout_seconds": a.email.timeout_seconds,
    }
    if a.email.password_ref:
        email["password_ref"] = a.email.password_ref
    elif a.email.password:
        email["password"] = a.email.password
    webhook: dict[str, Any] = {
        "enabled": a.webhook.enabled,
        "url": a.webhook.url,
        "verify_tls": a.webhook.verify_tls,
        "timeout_seconds": a.webhook.timeout_seconds,
        "headers": dict(a.webhook.headers),
    }
    if a.webhook.secret_ref:
        webhook["secret_ref"] = a.webhook.secret_ref
    elif a.webhook.secret:
        webhook["secret"] = a.webhook.secret
    rules = {
        kind: {
            "enabled": r.enabled,
            "channels": list(r.channels),
            "cooldown_seconds": r.cooldown_seconds,
            "repeat_interval_seconds": r.repeat_interval_seconds,
            "max_repeats": r.max_repeats,
            "projects": list(r.projects),
            "priorities": list(r.priorities),
        }
        for kind, r in a.rules.items()
    }
    return {
        "enabled": a.enabled,
        "scan_seconds": a.scan_seconds,
        "max_per_minute": a.max_per_minute,
        "language": a.language,
        "email": email,
        "webhook": webhook,
        "rules": rules,
    }


def save_config(cfg: AppConfig) -> None:
    """把配置对象写回 config.yaml（保留注释做不到，字段顺序固定）。"""
    src = cfg.source_path
    if src is None:
        raise ValueError("配置文件来源未知，无法保存")
    doc = {
        "config_version": CONFIG_VERSION,
        # LLM 配置；存在 api_key_ref 时不写明文 api_key
        "llm": _llm_to_yaml(cfg.llm),
        "scheduler": {
            "interval_seconds": cfg.scheduler.interval_seconds,
            "max_parallel_agents": cfg.scheduler.max_parallel_agents,
            "run_once": cfg.scheduler.run_once,
        },
        "logging": {"level": cfg.logging.level, "file": cfg.logging.file,
                    "retention_days": cfg.logging.retention_days,
                    "max_total_mb": cfg.logging.max_total_mb},
        # 运行台账（V1-R1）：整体写回，漏写会在看板任意保存时静默重置回默认
        "runlog": {"enabled": cfg.runlog.enabled,
                   **({"dir": cfg.runlog.dir} if cfg.runlog.dir else {}),
                   "retention_days": cfg.runlog.retention_days,
                   "max_total_mb": cfg.runlog.max_total_mb},
        # 预算硬闸：整体写回，漏写会在看板任意保存时静默重置
        "budget": {
            "enabled": cfg.budget.enabled,
            "max_tokens_per_task": cfg.budget.max_tokens_per_task,
            "max_tokens_per_project_per_day": cfg.budget.max_tokens_per_project_per_day,
            "max_cost_per_task_cny": cfg.budget.max_cost_per_task_cny,
            "usd_to_cny": cfg.budget.usd_to_cny,
            "usd_to_cny_source": cfg.budget.usd_to_cny_source,
            "prices": {k: dict(v) for k, v in cfg.budget.prices.items()},
        },
        # 熔断停机（V1-R4）：整体写回
        "resilience": {
            "enabled": cfg.resilience.enabled,
            "max_consecutive_failures": cfg.resilience.max_consecutive_failures,
            "window_minutes": cfg.resilience.window_minutes,
            "max_failure_rate": cfg.resilience.max_failure_rate,
            "min_samples": cfg.resilience.min_samples,
            "auto_resume": cfg.resilience.auto_resume,
        },
        # 统一出口白名单：整体写回，漏写会被看板任意保存静默重置
        "egress": {
            "mode": cfg.egress.mode,
            "extra_hosts": list(cfg.egress.extra_hosts),
            "audit": cfg.egress.audit,
        },
        "web": {
            "host": cfg.web.host, "port": cfg.web.port,
            "open_browser": cfg.web.open_browser,
            "auth_password": cfg.web.auth_password,
            **({"api_keys": list(cfg.web.api_keys)} if cfg.web.api_keys else {}),
            **({"cors_origins": list(cfg.web.cors_origins)} if cfg.web.cors_origins != ["*"] else {}),
            # 移动端远程访问：受信任代理与公网地址必须一起写回，否则看板
            # 任意保存会把用户配置静默重置回默认（同 update/notify 教训）
            **({"trusted_proxies": list(cfg.web.trusted_proxies)}
               if cfg.web.trusted_proxies != ["127.0.0.1", "::1"] else {}),
            **({"public_url": cfg.web.public_url} if cfg.web.public_url else {}),
        },
        # 全局工具开关：只落盘显式关闭/开启的项（空 dict = 全默认启用）
        "tools": dict(cfg.tools.enabled),
        # 命令白名单开关：只落盘显式禁用/启用的项（空 dict = 默认全放行）
        "commands": dict(cfg.commands.enabled),
        # Agent 子进程环境变量（代理/镜像）：整体落盘（空 dict = 不注入）；
        # path_autofix 必须一起写回——漏写会在看板任意保存时静默重置为关
        #（同 update 节漏写的教训）
        "env": {"vars": dict(cfg.env.vars),
                "path_autofix": cfg.env.path_autofix},
        # 镜像源管理：用户添加源 + 禁用清单（测速结果在边车 JSON，不落这里）
        "mirrors": {"custom": {k: list(v) for k, v in cfg.mirrors.custom.items()},
                    "disabled": list(cfg.mirrors.disabled)},
        "permissions": {"mode": cfg.permissions.mode,
                        "timeout_minutes": cfg.permissions.timeout_minutes},
        # 操作级风险策略（SEC-02）：整体写回，漏写会在看板保存时重置为默认
        "operation_policy": {
            "enabled": cfg.operation_policy.enabled,
            "rules": dict(cfg.operation_policy.rules),
            "deny_patterns": list(cfg.operation_policy.deny_patterns),
        },
        # 最小权限执行层（SEC-03）：环境净化 + 可选沙箱前缀
        "exec_sandbox": {
            "enabled": cfg.exec_sandbox.enabled,
            "scrub_env": cfg.exec_sandbox.scrub_env,
            "env_deny_patterns": list(cfg.exec_sandbox.env_deny_patterns),
            "env_allow": list(cfg.exec_sandbox.env_allow),
            "command_prefix": list(cfg.exec_sandbox.command_prefix),
            "windows": {
                "enabled": cfg.exec_sandbox.windows.enabled,
                "profile": cfg.exec_sandbox.windows.profile,
                "grant_project_acl": cfg.exec_sandbox.windows.grant_project_acl,
                "grant_paths": list(cfg.exec_sandbox.windows.grant_paths),
                "job_memory_mb": cfg.exec_sandbox.windows.job_memory_mb,
                "job_process_limit": cfg.exec_sandbox.windows.job_process_limit,
                "mode": cfg.exec_sandbox.windows.mode,
                "localuser_name": cfg.exec_sandbox.windows.localuser_name,
                "network_mode": cfg.exec_sandbox.windows.network_mode,
                "network_allow": list(cfg.exec_sandbox.windows.network_allow),
            },
        },
        "transactional_sandbox": {
            "enabled": cfg.transactional_sandbox.enabled,
            "mode": cfg.transactional_sandbox.mode,
            "rollback_on": list(cfg.transactional_sandbox.rollback_on),
        },
        "code_graph": {
            "enabled": cfg.code_graph.enabled,
            "max_files": cfg.code_graph.max_files,
            "max_file_kb": cfg.code_graph.max_file_kb,
        },
        "lsp": {
            "enabled": cfg.lsp.enabled,
            "timeout_seconds": cfg.lsp.timeout_seconds,
            "max_results": cfg.lsp.max_results,
            "languages": list(cfg.lsp.languages),
        },
        "replan": {
            "enabled": cfg.replan.enabled,
            "max_replans": cfg.replan.max_replans,
            "time_multiplier": cfg.replan.time_multiplier,
        },
        # 自更新源必须一起写回：此前漏写，看板任意一次保存都会把
        # 用户填的 update.repo/token 从 config.yaml 里静默抹掉
        "update": {"repo": cfg.update.repo, "token": cfg.update.token,
                   "auto_check": cfg.update.auto_check,
                   "channel": cfg.update.channel},
        # 任务结束提醒开关必须一起写回：漏写会在看板任意保存时静默
        # 重置为默认全开（同 update 节漏写的教训）
        "notify": {"sound": cfg.notify.sound, "system": cfg.notify.system},
        # 外部告警（邮件 / Webhook）整体写回：漏写会在看板任意保存时静默
        # 重置为默认关闭（同 update/notify 教训）
        "alerts": alert_to_yaml(cfg.alerts),
        # 数据脱敏配置整体写回（同 update/notify 教训：漏写会被看板任意
        # 保存静默重置回默认）
        "masking": {
            "enabled": cfg.masking.enabled,
            "enhanced_rules": cfg.masking.enhanced_rules,
            "custom_patterns": list(cfg.masking.custom_patterns),
        },
        # 任务审查（Review Agent）配置整体写回：漏写会在看板任意保存时
        # 静默重置（llm=None = 审查未启用默认态；同 update/notify 教训）
        "review": {
            "enabled": cfg.review.enabled,
            "llm": _llm_to_yaml(cfg.review.llm),
            "max_turns": cfg.review.max_turns,
            "max_review_rounds": cfg.review.max_review_rounds,
            "allow_test_commands": cfg.review.allow_test_commands,
            "squash_merge": cfg.review.squash_merge,
            "security_enabled": cfg.review.security_enabled,
            "security_fail_on": cfg.review.security_fail_on,
            "max_issues": cfg.review.max_issues,
            "require_evidence": cfg.review.require_evidence,
            "require_rework_verification": cfg.review.require_rework_verification,
            "verify_repro": cfg.review.verify_repro,
        },
        # 子代理并发预算（漏写会被看板任意保存静默重置回默认 4/自适应开）
        "subagent": {
            "max_parallel": cfg.subagent.max_parallel,
            "adaptive": cfg.subagent.adaptive,
        },
        # 本地调试配置整体写回
        "local_debug": {
            "browser": cfg.local_debug.browser,
            "browser_executable": cfg.local_debug.browser_executable,
            "headless": cfg.local_debug.headless,
            "allowed_hosts": list(cfg.local_debug.allowed_hosts),
            "navigation_timeout_seconds": cfg.local_debug.navigation_timeout_seconds,
            "service_ready_timeout_seconds": cfg.local_debug.service_ready_timeout_seconds,
            "max_services": cfg.local_debug.max_services,
            "artifacts_retention_days": cfg.local_debug.artifacts_retention_days,
        },
        # Git 自动化工作流配置
        "git": {
            "commit_and_merge": cfg.git.commit_and_merge,
            "author_name": cfg.git.author_name,
            "author_email": cfg.git.author_email,
        },
        # 存储目标注册表 + 配置备份 + 项目归档：整体写回（漏写会被看板任意
        # 保存静默重置，同 update/notify 教训）
        "storage_targets": {
            name: storage_target_to_yaml(t)
            for name, t in cfg.storage_targets.items()
        },
        "backup": {
            "enabled": cfg.backup.enabled,
            "target": cfg.backup.target,
            "keep_last": cfg.backup.keep_last,
            "schedule_enabled": cfg.backup.schedule_enabled,
            "schedule_interval": cfg.backup.schedule_interval,
            "schedule_unit": cfg.backup.schedule_unit,
        },
        "archive": {
            "enabled": cfg.archive.enabled,
            "target": cfg.archive.target,
            "include_runs": cfg.archive.include_runs,
            "keep_last": cfg.archive.keep_last,
        },
        # 外部审批 Provider 与 email↔Provider 身份映射（Phase 2）
        "approval_providers": {
            name: provider_to_yaml(p) for name, p in cfg.approval_providers.items()
        },
        "approvers": {
            email: dict(ids) for email, ids in cfg.approvers.items()
        },
        # 风险审批：整体写回（漏写会在看板任意保存时静默重置为默认关闭）
        "risk_approval": {
            "enabled": cfg.risk_approval.enabled,
            "policy": dict(cfg.risk_approval.policy),
            "timeout_minutes": cfg.risk_approval.timeout_minutes,
            "extra_high_risk_paths": list(cfg.risk_approval.extra_high_risk_paths),
            "provider": cfg.risk_approval.provider,
            "quorum": dict(cfg.risk_approval.quorum),
            "allowed_approvers": {
                level: list(emails)
                for level, emails in cfg.risk_approval.allowed_approvers.items()
            },
            "callback_url": cfg.risk_approval.callback_url,
            "poll_interval_seconds": cfg.risk_approval.poll_interval_seconds,
        },
        # 任务审批门 / 评论区 @Agent：整体写回（漏写会在看板任意保存时静默重置）
        "task_approval": {
            "enabled": cfg.task_approval.enabled,
            "timeout_minutes": cfg.task_approval.timeout_minutes,
            "timeout_action": cfg.task_approval.timeout_action,
        },
        "task_comments": {
            "enabled": cfg.task_comments.enabled,
            "max_concurrent": cfg.task_comments.max_concurrent,
            "max_per_task": cfg.task_comments.max_per_task,
            "max_per_task_daily": cfg.task_comments.max_per_task_daily,
            "max_turns": cfg.task_comments.max_turns,
        },
        "agent_profiles": {
            pid: profile_to_yaml(prof) for pid, prof in cfg.agent_profiles.items()
        },
        # 通用 Harness 注册表：整体写回（漏写会在看板保存时静默清空）
        "harnesses": {
            name: spec.to_dict() for name, spec in cfg.harnesses.items()
        },
        "projects": [
            {
                "name": p.name, "path": str(p.path), "enabled": p.enabled,
                "tasks_dir": p.tasks_dir, "guide_file": p.guide_file,
                "max_tasks_per_cycle": p.max_tasks_per_cycle,
                "max_agent_turns": p.max_agent_turns,
                **({"allowed_branch": p.allowed_branch} if p.allowed_branch else {}),
                **({"allowed_commands": p.allowed_commands} if p.allowed_commands else {}),
                **({"premerge_test_enabled": True} if p.premerge_test_enabled else {}),
                **({"premerge_test_command": p.premerge_test_command}
                   if p.premerge_test_command else {}),
                **({"ci": ci_to_yaml(p.ci)} if p.ci and (p.ci.enabled or p.ci.steps) else {}),
                **({"quality_gate": quality_to_yaml(p.quality_gate)}
                   if p.quality_gate and (p.quality_gate.enabled or p.quality_gate.exclude) else {}),
                **({"code_graph": p.code_graph} if p.code_graph else {}),
                **({"replan": p.replan} if p.replan else {}),
                **({"knowledge_refs": p.knowledge_refs}
                   if p.knowledge_refs is not None else {}),
                **({"llm": p.llm} if p.llm else {}),
                **({"review_enabled": p.review_enabled}
                   if p.review_enabled is not None else {}),
                **({"review_llm": p.review_llm} if p.review_llm else {}),
                **({"review_max_rounds": p.review_max_rounds}
                   if p.review_max_rounds is not None else {}),
                **({"debug_allowed_hosts": p.debug_allowed_hosts}
                   if p.debug_allowed_hosts is not None else {}),
                **({"commit_and_merge": p.commit_and_merge}
                   if p.commit_and_merge is not None else {}),
                **({"git_author_name": p.git_author_name}
                   if p.git_author_name is not None else {}),
                **({"git_author_email": p.git_author_email}
                   if p.git_author_email is not None else {}),
                **({"repo": p.repo} if p.repo else {}),
                **({"task_sources": p.task_sources} if p.task_sources is not None else {}),
                **({"tools": p.tools} if p.tools else {}),
                **({"permission_mode": p.permission_mode} if p.permission_mode else {}),
                **({"runner": p.runner} if p.runner != "builtin" else {}),
                **({"harness": p.harness} if p.harness else {}),
                **({"team": team_to_yaml(p.team)} if p.team else {}),
            }
            for p in cfg.projects
        ],
    }
    src.write_text(
        "# orcsy 配置（由看板自动保存）\n"
        + yaml.safe_dump(doc, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


__all__ = [
    "TaskStatus",
    "ProjectConfig",
    "LspConfig",
    "LLMConfig",
    "SchedulerConfig",
    "LoggingConfig",
    "WebConfig",
    "UpdateConfig",
    "ToolsConfig",
    "CommandsConfig",
    "EnvConfig",
    "PermissionsConfig",
    "NotifyConfig",
    "MaskingConfig",
    "MirrorsConfig",
    "ReviewConfig",
    "SubagentConfig",
    "LocalDebugConfig",
    "GitConfig",
    "BackupConfig",
    "ArchiveConfig",
    "ApprovalProviderConfig",
    "RiskApprovalConfig",
    "StorageTargetConfig",
    "AgentProfileConfig",
    "ProjectTeamConfig",
    "TeamMemberConfig",
    "AppConfig",
    "load_config",
    "save_config",
    "resolve_llm",
    "resolve_commands",
    "resolve_code_graph",
    "resolve_replan",
    "validate_lsp",
    "validate_code_graph",
    "validate_code_graph_override",
    "validate_replan",
    "validate_replan_override",
    "resolve_permission_mode",
    "resolve_storage_target",
]

