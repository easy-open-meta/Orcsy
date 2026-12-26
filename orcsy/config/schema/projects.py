"""项目级配置（ProjectConfig、CI/质量门/Harness）与校验。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from orcsy.config.schema.core import ProjectTeamConfig
from orcsy.integrations.harness import HarnessError, HarnessSpec, validate_harness_spec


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
            from orcsy.tools.cmd import check_command_allowed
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
