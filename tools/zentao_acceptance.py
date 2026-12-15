#!/usr/bin/env python3
"""禅道任务源真实实例验收脚本（M3 DoD：真实实例端到端导入一次）。

用法（PowerShell）：
    $env:ZENTAO_URL = "https://zentao.example.com"        # 可带子路径，如 /zentao
    $env:ZENTAO_CREDENTIAL = "at_xxx"                     # API Token，或 "账号:密码"
    uv run python tools/zentao_acceptance.py

也可不设 ZENTAO_CREDENTIAL，脚本会交互式输入（不回显）。凭据不写盘、不出现在输出里。
可选环境变量：
  ZENTAO_OBJECT    task（默认）| story | bug
  ZENTAO_SCOPE     指定 execution_id（task）或 product_id（story/bug），缺省取列表第一个
  ZENTAO_STATUSES  逗号分隔状态白名单（如 wait,doing）
退出码：0 通过；1 失败；2 没选到面板/产品，或没有可拉取的工作项。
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
    url = os.environ.get("ZENTAO_URL", "").strip()
    if not url:
        return _fail("缺少环境变量 ZENTAO_URL（如 https://zentao.example.com）")
    credential = os.environ.get("ZENTAO_CREDENTIAL", "").strip()
    if not credential:
        credential = getpass.getpass("输入禅道 API Token 或 账号:密码（不回显）: ").strip()
    if not credential:
        return _fail("未提供凭据")
    obj = (os.environ.get("ZENTAO_OBJECT", "") or "task").strip().lower()
    if obj not in ("task", "story", "bug"):
        return _fail("ZENTAO_OBJECT 只能是 task / story / bug")

    base = {"id": "zt-acceptance", "type": "zentao", "label": "禅道验收",
            "base_url": url, "scope": {"object": obj}}

    print("[1/6] 测试连接 ...")
    try:
        info = test_source(base, credential)
    except SourceError as e:
        return _fail("测试连接失败：" + str(e))
    print("  OK:", info.get("message", ""))

    print(f"[2/6] 列出可选项（object={obj}）...")
    try:
        scopes = list_scopes(base, credential)
    except SourceError as e:
        return _fail("列面板/产品失败：" + str(e))
    print("  可见项数:", len(scopes))
    for s in scopes[:15]:
        parent = f"{s['parent']} / " if s.get("parent") else ""
        print("   -", parent + s["name"], "(" + s["id"] + ")")
    if not scopes:
        return _fail("没有可选项：task 需先在禅道建项目与执行；story/bug 需先建产品")

    wanted = os.environ.get("ZENTAO_SCOPE", "").strip()
    chosen = None
    if wanted:
        chosen = next((s for s in scopes if wanted == s["id"]), None)
        if chosen is None:
            return _fail("ZENTAO_SCOPE 未在列表里：" + wanted)
    else:
        chosen = scopes[0]
    parent = f"{chosen['parent']} / " if chosen.get("parent") else ""
    print("  选择:", parent + chosen["name"], "(" + chosen["id"] + ")")

    scope: dict = {"object": obj}
    if obj == "task":
        scope["execution_id"] = chosen["id"]
    else:
        scope["product_id"] = chosen["id"]
    source_raw = {**base, "scope": scope}
    statuses = _split_env("ZENTAO_STATUSES")
    if statuses:
        source_raw["filters"] = {"statuses": statuses}
    try:
        source = normalize_task_source(source_raw, context="task_sources")
    except SourceError as e:
        return _fail("配置清洗失败：" + str(e))

    tmp = tempfile.mkdtemp(prefix="zt-acceptance-")
    tasks_dir = Path(tmp) / "tasks"
    try:
        print("[3/6] 预览拉取（不落盘）...")
        try:
            preview = sync_task_source("zt-acceptance", source, tasks_dir,
                                       credential=credential, preview=True)
        except SourceError as e:
            return _fail("拉取失败：" + str(e))
        print("  共", preview["total"], "条")
        for item in preview["items"][:5]:
            print("   -", item["external_id"], item["title"][:60], "| 状态:", item["status"])
        if preview["total"] == 0:
            print("没有可拉取的工作项：请先在禅道里建 1~2 条未完成项（填描述/复现步骤更佳）")
            return 2

        print("[4/6] 同步导入到临时目录（不碰真实项目任务）...")
        try:
            r1 = sync_task_source("zt-acceptance", source, tasks_dir,
                                  credential=credential)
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
        if obj == "story" and "## 验收标准" in text:
            print("  OK: 需求 verify 已映射为「验收标准」章节")

        print("[5/6] 再次同步验证去重 ...")
        r2 = sync_task_source("zt-acceptance", source, tasks_dir, credential=credential)
        print("  导入", r2["imported"], "跳过", r2["skipped"], "失败", r2["failed"])
        if r2["imported"] != 0 or r2["skipped"] != r2["total"]:
            return _fail("去重失败：" + str(r2))

        print("[6/6] 汇总 ...")
        print("  来源文件数:", len(files), "| 对象:", obj, "| scope:", scope)
        print()
        print("真实实例验收通过 ✅（测试连接 / 列可选 / 拉取预览 / 导入落盘 / 去重）")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
