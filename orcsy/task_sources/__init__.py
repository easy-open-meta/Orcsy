"""任务源（Task Source）内核入口：适配器注册表、配置清洗、凭据解析与统一同步入口。

- 适配器只负责「拉」（Provider 协议见 base.py），去重/落盘/横幅统一在 importer.py；
- 凭据只存 SecretStore 引用（``credential_ref``），运行时解析，config 不落明文；
- 配置清洗 ``normalize_task_sources`` 供 load_config 与 Web 保存路径共用，
  与 ``normalize_repo`` 同思路：加载即归一化，存取一致。
- M2 内核与内置适配器（Azure DevOps、禅道）解耦：配置里的 type 在清洗时只做格式
  校验，真正使用时才查注册表；内置适配器模块导入时自行注册。

设计：docs/design-task-sources.md。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from .base import (
    MAX_TASKS_PER_SYNC,
    MIN_PULL_INTERVAL,
    PROVIDER_TYPE_RE,
    SOURCE_ID_RE,
    ExternalTask,
    Provider,
    Scope,
    SourceError,
    validate_base_url,
)
from .importer import import_external_tasks, preview_items

_REGISTRY: dict[str, Provider] = {}

# 单个来源配置允许的顶层键（清洗后丢弃未知键，保证往返字节稳定）
_KNOWN_KEYS = {"id", "type", "label", "enabled", "base_url", "credential_ref",
               "scope", "filters", "mapping", "pull"}
_SCALAR = (str, int, float, bool, type(None))


def register_provider(provider: Provider) -> None:
    """注册适配器（内置适配器在各自模块导入时调用；测试可注入假实现）。"""
    key = str(getattr(provider, "type", "") or "")
    if not PROVIDER_TYPE_RE.match(key):
        raise SourceError(f"任务源适配器的 type 不合法：{key!r}")
    if key in _REGISTRY and _REGISTRY[key] is not provider:
        raise SourceError(f"任务源适配器重复注册：{key}")
    _REGISTRY[key] = provider


def get_provider(source_type: str) -> Provider:
    provider = _REGISTRY.get(str(source_type or ""))
    if provider is None:
        raise SourceError(f"未注册的任务源类型：{source_type}")
    return provider


def provider_types() -> list[dict[str, str]]:
    """已注册适配器清单（看板绑定来源时渲染类型下拉）。"""
    return [{"type": p.type, "key": p.key, "label": p.label}
            for p in _REGISTRY.values()]


def _scalar_dict(value: Any, context: str, *, allow_list: bool = False) -> dict[str, Any]:
    """只接受「字符串键 + 标量值（可选标量列表）」的字典，拒绝嵌套对象。"""
    if not isinstance(value, dict):
        raise SourceError(f"{context} 必须是键值对字典")
    out: dict[str, Any] = {}
    for k, v in value.items():
        key = str(k).strip()
        if not key:
            raise SourceError(f"{context} 含空键")
        if isinstance(v, list) and allow_list:
            if any(not isinstance(x, _SCALAR) for x in v):
                raise SourceError(f"{context}.{key} 的列表项必须是标量")
            out[key] = list(v)
        elif isinstance(v, _SCALAR):
            out[key] = v
        else:
            raise SourceError(f"{context}.{key} 必须是标量"
                              + ("或标量列表" if allow_list else ""))
    return out


def _mapping(raw: dict[str, Any], context: str) -> dict[str, Any]:
    """mapping 节：require_human_approval(bool) + priority(平台值 → P0~P4)。

    其它键一律拒绝——写错键名会被立刻发现，而不是静默不生效。
    """
    out: dict[str, Any] = {}
    for k, v in raw.items():
        key = str(k).strip()
        if key == "require_human_approval":
            if not isinstance(v, bool):
                raise SourceError(f"{context}.require_human_approval 必须是布尔值")
            out[key] = v
        elif key == "priority":
            if not isinstance(v, dict) or not v:
                raise SourceError(f"{context}.priority 必须是「平台优先级 → P0~P4」字典")
            pm: dict[str, str] = {}
            for pk, pv in v.items():
                pv_s = str(pv or "").strip().upper()
                if pv_s not in ("P0", "P1", "P2", "P3", "P4"):
                    raise SourceError(f"{context}.priority.{pk} 必须是 P0~P4")
                pm[str(pk).strip()] = pv_s
            out[key] = pm
        else:
            raise SourceError(f"{context} 含未知键：{key}（可用：priority / require_human_approval）")
    return out


def _pull(raw: Any, context: str) -> dict[str, int]:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise SourceError(f"{context} 必须是键值对字典")
    try:
        interval = int(raw.get("interval_seconds") or 0)
    except (TypeError, ValueError):
        interval = 0
    # 0/缺省=仅手动；>0 钳制最小间隔，避免误填过小值打爆外部 API
    interval = max(MIN_PULL_INTERVAL, interval) if interval > 0 else 0
    try:
        limit = int(raw.get("limit") or 100)
    except (TypeError, ValueError):
        limit = 100
    return {"interval_seconds": interval, "limit": max(1, min(MAX_TASKS_PER_SYNC, limit))}


def normalize_task_source(data: Any, context: str = "task_sources", *,
                          require_scope: bool = True) -> dict[str, Any]:
    """清洗/校验单个任务源配置；返回键序稳定的字典（供往返与运行时共用）。

    require_scope=False 用于「测试连接 / 选面板」阶段——用户尚未选定面板，
    此时允许 scope 缺省或为空。
    """
    if not isinstance(data, dict):
        raise SourceError(f"{context} 的每一项必须是键值对字典")
    sid = str(data.get("id") or "").strip()
    if not SOURCE_ID_RE.match(sid):
        raise SourceError(f"{context}.id 必须是字母数字开头的字母数字/_/-，长度 1~48")
    context = f"{context}[{sid}]"
    stype = str(data.get("type") or "").strip()
    if not PROVIDER_TYPE_RE.match(stype):
        raise SourceError(f"{context}.type 必须是小写字母开头的字母/数字/下划线")
    label = str(data.get("label") or "").strip()[:60] or sid
    enabled = data.get("enabled", True)
    if not isinstance(enabled, bool):
        raise SourceError(f"{context}.enabled 必须是布尔值")
    base_url = validate_base_url(str(data.get("base_url") or ""), f"{context}.base_url")
    out: dict[str, Any] = {"id": sid, "type": stype, "label": label,
                           "enabled": enabled, "base_url": base_url}
    cred_ref = str(data.get("credential_ref") or "").strip()
    if cred_ref:
        if not cred_ref.startswith("secret://"):
            raise SourceError(f"{context}.credential_ref 必须是 secret:// 引用")
        out["credential_ref"] = cred_ref
    scope_raw = data.get("scope")
    if not require_scope and not scope_raw:
        pass  # 选面板阶段：scope 允许缺省或为空字典
    elif not isinstance(scope_raw, dict) or not scope_raw:
        raise SourceError(f"{context}.scope 不能为空（选择要拉取的面板/列表）")
    else:
        out["scope"] = _scalar_dict(scope_raw, f"{context}.scope")
    if data.get("filters"):
        out["filters"] = _scalar_dict(data["filters"], f"{context}.filters", allow_list=True)
    mapping_raw = data.get("mapping")
    if isinstance(mapping_raw, dict) and mapping_raw:
        mapping = _mapping(mapping_raw, f"{context}.mapping")
        out["mapping"] = mapping
    if data.get("options"):
        out["options"] = _scalar_dict(data["options"], f"{context}.options")
    if data.get("pull"):
        out["pull"] = _pull(data["pull"], f"{context}.pull")
    else:
        out["pull"] = {"interval_seconds": 0, "limit": 100}
    return out


def normalize_task_sources(raw: Any, context: str = "task_sources") -> list[dict[str, Any]]:
    """项目 task_sources 列表清洗：None/缺失=[]；逐项清洗、id 唯一。"""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise SourceError(f"{context} 必须是列表")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw, 1):
        src = normalize_task_source(item, f"{context}[{idx}]")
        if src["id"] in seen:
            raise SourceError(f"{context} 含重复的来源 id：{src['id']}")
        seen.add(src["id"])
        out.append(src)
    return out


def resolve_credential(source: dict[str, Any], store: Any = None) -> str:
    """把 credential_ref 解析为明文凭据（仅内存使用，不得回写或进日志）。"""
    ref = str(source.get("credential_ref") or "").strip()
    if not ref:
        return ""
    from orcsy.security.secret_store import get_secret_store, missing_ref_message

    if store is None:
        store = get_secret_store()
    if store is None:
        raise SourceError(f"凭据引用 {ref} 无法解析：SecretStore 未初始化")
    value = store.get(ref)
    if not value:
        raise SourceError(missing_ref_message(ref, store))
    return value


def test_source(source: dict[str, Any], credential: str = "") -> dict[str, Any]:
    """用（草稿）配置测试连通性与版本；不保存、不写任务。"""
    cfg = normalize_task_source(source, require_scope=False)
    return get_provider(cfg["type"]).test(cfg, credential)


def list_scopes(source: dict[str, Any], credential: str = "") -> list[dict[str, str]]:
    cfg = normalize_task_source(source, require_scope=False)
    return [s.to_dict() for s in get_provider(cfg["type"]).list_scopes(cfg, credential)]


def sync_task_source(project_name: str, source: dict[str, Any], tasks_dir: Path, *,
                     credential: str = "", preview: bool = False,
                     item_ids: list[str] | None = None) -> dict[str, Any]:
    """统一同步入口：拉取 → （预览 | 去重落盘）。返回可外发的汇总字典。

    单来源失败抛 SourceError，由调用方（调度循环 / Web）转状态，不拖垮其他来源。
    """
    provider = get_provider(source["type"])
    tasks = provider.fetch(source, credential, dict(source.get("scope") or {}))
    tasks = tasks[:MAX_TASKS_PER_SYNC]
    base = {"project": project_name, "source_id": str(source.get("id") or ""),
            "total": len(tasks)}
    if preview:
        return {**base, "preview": True, "items": preview_items(tasks, tasks_dir)}
    result = import_external_tasks(project_name, source, tasks, tasks_dir, item_ids=item_ids)
    result["last_run_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    return result


__all__ = [
    "ExternalTask", "Provider", "Scope", "SourceError",
    "get_provider", "list_scopes", "normalize_task_source", "normalize_task_sources",
    "provider_types", "register_provider", "resolve_credential", "sync_task_source",
    "test_source",
]

# 内置适配器：导入本包即注册（Azure DevOps、禅道）
from . import azure_devops as _azure_devops  # noqa: E402
from . import zentao as _zentao  # noqa: E402

register_provider(_azure_devops.PROVIDER)
register_provider(_zentao.PROVIDER)
