"""配置 schema 世代迁移注册表与迁移函数。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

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


_CONFIG_MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {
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
