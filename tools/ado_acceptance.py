#!/usr/bin/env python3
"""Azure DevOps 任务源真实实例验收脚本（M4 DoD：真实实例端到端导入一次）。

用法（PowerShell）：
    $env:ADO_ORG_URL = "https://dev.azure.com/你的组织"
    $env:ADO_PAT = "PAT"
    uv run python tools/ado_acceptance.py

也可不设 ADO_PAT，脚本会交互式输入（不回显）。PAT 不写盘、不出现在输出里。
可选环境变量：ADO_PROJECT（指定项目名/ID，缺省取列出的第一个）、
ADO_STATUSES / ADO_TYPES（逗号分隔白名单，如 "Bug,Task"）。
退出码：0 通过；1 失败；2 项目里没有可拉取的工作项。
"""

from __future__ import annotations

import getpass
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import yaml

from orcsy.task_sources import (
    SourceError, list_scopes, normalize_task_source, sync_task_source, test_source)


def _split_env(name: str) -> list[str]:
    return [x.strip() for x in os.environ.get(name, "").split(",") if x.strip()]


def _fail(msg: str) -> int:
    print("FAIL: " + msg)
    return 1


def main() -> int:
    org = os.environ.get("ADO_ORG_URL", "").strip()
    if not org:
        return _fail("缺少环境变量 ADO_ORG_URL（如 https://dev.azure.com/你的组织）")
    pat = os.environ.get("ADO_PAT", "").strip()
    if not pat:
        pat = getpass.getpass("输入 Azure DevOps PAT（不回显）: ").strip()
    if not pat:
        return _fail("未提供 PAT")
    base = {"id": "ado-acceptance", "type": "azure_devops", "label": "ADO 验收",
            "base_url": org}

    print("[1/5] 测试连接 ...")
    try:
        info = test_source(base, pat)
    except SourceError as e:
        return _fail("测试连接失败：" + str(e))
    print("  OK:", info.get("message", ""))

    print("[2/5] 列出项目 ...")
    try:
        scopes = list_scopes(base, pat)
    except SourceError as e:
        return _fail("列项目失败：" + str(e))
    print("  可见项目数:", len(scopes))
    for s in scopes[:15]:
        print("   -", s["name"], "(" + s["id"] + ")")
    if not scopes:
        return _fail("没有可见项目（先在 Azure DevOps 建一个项目）")

    wanted = os.environ.get("ADO_PROJECT", "").strip()
    chosen = None
    if wanted:
        for s in scopes:
            if wanted.lower() in (s["name"].lower(), s["id"].lower()):
                chosen = s
                break
        if chosen is None:
            return _fail("ADO_PROJECT 未在项目列表里：" + wanted)
    else:
        chosen = scopes[0]
    print("  选择项目:", chosen["name"], "(" + chosen["id"] + ")")

    source_raw = {**base, "scope": {"project": chosen["id"]}}
    filters: dict = {}
    statuses = _split_env("ADO_STATUSES")
    types = _split_env("ADO_TYPES")
    if statuses:
        filters["statuses"] = statuses
    if types:
        filters["types"] = types
    if filters:
        source_raw["filters"] = filters
    try:
        source = normalize_task_source(source_raw, context="task_sources")
    except SourceError as e:
        return _fail("配置清洗失败：" + str(e))

    tmp = tempfile.mkdtemp(prefix="ado-acceptance-")
    tasks_dir = Path(tmp) / "tasks"
    try:
        print("[3/5] 预览拉取（不落盘）...")
        try:
            preview = sync_task_source("ado-acceptance", source, tasks_dir,
                                       credential=pat, preview=True)
        except SourceError as e:
            return _fail("拉取失败：" + str(e))
        print("  共", preview["total"], "条未完成工作项")
        for item in preview["items"][:5]:
            print("   -", item["external_id"], item["title"][:60], "| 状态:", item["status"])
        if preview["total"] == 0:
            print("项目里没有可拉取的工作项：请先在 Boards 建 1~2 条未关闭的 Bug/Task（填描述、验收标准更佳）")
            return 2

        print("[4/5] 同步导入到临时目录（不碰真实项目任务）...")
        try:
            r1 = sync_task_source("ado-acceptance", source, tasks_dir, credential=pat)
        except SourceError as e:
            return _fail("同步失败：" + str(e))
        print("  导入", r1["imported"], "跳过", r1["skipped"], "失败", r1["failed"])
        if r1["imported"] != r1["total"]:
            return _fail("导入条数与拉取条数不一致：" + str(r1))
        files = sorted(tasks_dir.glob("*.md"))
        print("  生成任务文件:", [f.name for f in files][:5])
        text = files[0].read_text(encoding="utf-8")
        meta = yaml.safe_load(text.split("---")[1])
        keys = ("title", "priority", "source", "external_status", "source_url")
        print("  首条任务 frontmatter:", {k: meta.get(k) for k in keys})
        if "## 验收标准" in text:
            print("  OK: 验收标准已映射为 Markdown 章节")

        print("[5/5] 再次同步验证去重 ...")
        r2 = sync_task_source("ado-acceptance", source, tasks_dir, credential=pat)
        print("  导入", r2["imported"], "跳过", r2["skipped"], "失败", r2["failed"])
        if r2["imported"] != 0 or r2["skipped"] != r2["total"]:
            return _fail("去重失败：" + str(r2))

        print()
        print("真实实例验收通过 ✅（测试连接 / 列项目 / 拉取预览 / 导入落盘 / 去重）")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
