"""配置场景预设（Profiles）：3 档只读模板，供 `orcsy init --profile` 与看板一键切换。

预设只是「配置生成 / 批量覆写模板」：
- 不新增配置字段或配置版本，落盘仍是标准 `config.yaml`；
- `apply_profile()` 返回深拷贝后的新 AppConfig，不改写入参；
- 用户已填写的 `llm` 凭据（api_key / api_key_ref 等）与 `projects` 列表原样保留；
  项目模板默认项（如 quality_gate）只对未显式配置（None）的项目生效。

档位：
- personal_fast：个人本机快速上手（运行台账/脱敏/熔断/代码图谱，关闭审批与告警）；
- intranet_trusted（推荐）：在 personal_fast 基础上开启预算硬闸、操作风险策略、
  执行沙箱、质量门（项目模板默认开启）与独立安全审查；
- strict_team：在 recommended 基础上开启任务审批、事务沙盒、动态重规划、
  风险审批与告警（占位开启，待填通道）。
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from orcsy.config.schema import AppConfig, ProjectQualityConfig

PROFILE_NAMES: tuple[str, ...] = ("personal_fast", "intranet_trusted", "strict_team")
RECOMMENDED_PROFILE = "intranet_trusted"

# budget 预设的「合理默认日/单任务上限」（tokens）：仅开启 budget 的档位写入
_BUDGET_DEFAULTS: Mapping[str, int] = MappingProxyType({
    "max_tokens_per_task": 1_000_000,
    "max_tokens_per_project_per_day": 10_000_000,
})

_FAST_TOGGLES: dict[str, bool] = {
    "runlog.enabled": True,
    "masking.enabled": True,
    "resilience.enabled": True,
    "code_graph.enabled": True,
    "budget.enabled": False,
    "operation_policy.enabled": False,
    "exec_sandbox.enabled": False,
    "review.security_enabled": False,
    "replan.enabled": False,
    "risk_approval.enabled": False,
    "task_approval.enabled": False,
    "transactional_sandbox.enabled": False,
    "alerts.enabled": False,
}

_INTRANET_TOGGLES: dict[str, bool] = {
    **_FAST_TOGGLES,
    "budget.enabled": True,
    "operation_policy.enabled": True,
    "exec_sandbox.enabled": True,
    "review.security_enabled": True,
}

_STRICT_TOGGLES: dict[str, bool] = {
    **_INTRANET_TOGGLES,
    "task_approval.enabled": True,
    "transactional_sandbox.enabled": True,
    "replan.enabled": True,
    "risk_approval.enabled": True,
    "alerts.enabled": True,
}


@dataclass(frozen=True)
class ProfileSpec:
    """不可变的预设定义：名称、展示文案与要覆写的开关矩阵。"""

    name: str
    title: str
    description: str
    toggles: Mapping[str, bool]
    budget: Mapping[str, int] | None = None
    project_quality_gate: bool = False
    recommended: bool = False


_PROFILES: Mapping[str, ProfileSpec] = MappingProxyType({
    "personal_fast": ProfileSpec(
        name="personal_fast",
        title="个人快速",
        description="个人本机快速上手：保留运行台账、数据脱敏、熔断与代码图谱，"
                    "关闭任务审批、事务沙盒与告警。",
        toggles=MappingProxyType(_FAST_TOGGLES),
    ),
    "intranet_trusted": ProfileSpec(
        name="intranet_trusted",
        title="内网可信（推荐）",
        description="在个人快速基础上启用预算硬闸、操作风险策略、执行沙箱、"
                    "项目模板默认质量门与独立安全审查。",
        toggles=MappingProxyType(_INTRANET_TOGGLES),
        budget=_BUDGET_DEFAULTS,
        project_quality_gate=True,
        recommended=True,
    ),
    "strict_team": ProfileSpec(
        name="strict_team",
        title="严格团队",
        description="在推荐档基础上启用任务审批、事务沙盒、动态重规划、"
                    "风险审批与告警（告警通道待填）。",
        toggles=MappingProxyType(_STRICT_TOGGLES),
        budget=_BUDGET_DEFAULTS,
        project_quality_gate=True,
    ),
})


def get_profile(profile_name: str) -> ProfileSpec:
    """按名称取预设定义；未知或空名称抛 ValueError。"""
    name = str(profile_name or "").strip().lower()
    spec = _PROFILES.get(name)
    if spec is None:
        raise ValueError(
            f"未知配置预设：{profile_name!r}（可选：{' / '.join(PROFILE_NAMES)}）")
    return spec


def describe_profile(profile_name: str) -> dict[str, Any]:
    """返回可 JSON 序列化的预设元信息与开关差异（副本，可安全修改）。"""
    spec = get_profile(profile_name)
    toggles = dict(spec.toggles)
    return {
        "name": spec.name,
        "title": spec.title,
        "description": spec.description,
        "recommended": spec.recommended,
        "toggles": toggles,
        "enabled": sorted(k for k, v in toggles.items() if v),
        "disabled": sorted(k for k, v in toggles.items() if not v),
        "budget_defaults": dict(spec.budget) if spec.budget else {},
        "project_defaults": (
            {"quality_gate": {"enabled": True}} if spec.project_quality_gate else {}),
    }


def profiles_payload() -> dict[str, Any]:
    """GET /api/settings/profiles 的响应主体。"""
    return {
        "recommended": RECOMMENDED_PROFILE,
        "profiles": [describe_profile(name) for name in PROFILE_NAMES],
    }


def apply_profile(cfg: AppConfig, profile_name: str) -> AppConfig:
    """展开预设：返回应用了开关矩阵的新配置，不修改入参与用户凭据/项目列表。

    - `llm`（含 api_key / api_key_ref）与 `projects` 内容原样深拷贝保留；
    - 开启了 budget 的档位写入默认单任务/每日 token 上限；
    - 开启了项目模板质量门的档位仅对 `quality_gate is None` 的项目开启，
      不覆盖用户已显式配置的项目级 quality_gate。
    """
    spec = get_profile(profile_name)
    out = copy.deepcopy(cfg)
    for key, enabled in spec.toggles.items():
        section_name, _, attr = key.partition(".")
        section = getattr(out, section_name)
        setattr(section, attr, bool(enabled))
    if spec.budget:
        for attr, value in spec.budget.items():
            setattr(out.budget, attr, int(value))
    if spec.project_quality_gate:
        for project in out.projects:
            if project.quality_gate is None:
                project.quality_gate = ProjectQualityConfig(enabled=True)
    return out


__all__ = [
    "PROFILE_NAMES",
    "RECOMMENDED_PROFILE",
    "ProfileSpec",
    "apply_profile",
    "describe_profile",
    "get_profile",
    "profiles_payload",
]
