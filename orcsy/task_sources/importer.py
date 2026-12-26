"""外部任务 → tasks/*.md 导入内核（沿用 Issues 导入的规则）。

- 文件名 stem：``{provider}-{source_slug}-{external_id}``，合规字符、防超长，
  与现有 ``issue-*`` 不冲突；``source_slug`` 取来源创建时生成的不可变 id；
- frontmatter 走 ``yaml.safe_dump``（转义安全）；来源信息进 ``source`` /
  ``source_key`` / ``source_url`` / ``external_status``；
- 正文为「来源横幅 + 截断正文」；外部内容视为不可信输入，可选按来源写入
  ``requires_human_approval: true``；
- stem 去重复用 Issues 的 ``existing_task_stems``（含 ``done/`` 归档）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from orcsy.integrations.issues import existing_task_stems

from .base import MAX_BODY_CHARS, MAX_LABELS, MAX_TITLE_CHARS, ExternalTask

_PRIORITY_RE = re.compile(r"^P[0-4]$")
# 保留的系统节标记（与 M1 Markdown 导入同款）：外部内容不得伪造审查/进度等系统节
_RESERVED_MARKER_RE = re.compile(r"<!--\s*orcsy:[^>]*-->", re.IGNORECASE)


def _slug(value: str, limit: int) -> str:
    """只保留文件名安全字符；清洗后为空则回落 all。"""
    out = re.sub(r"[^\w-]+", "-", str(value or ""))[:limit].strip("-")
    return out or "all"


def task_stem(task: ExternalTask) -> str:
    """外部任务 → 任务文件名（去重主键）。"""
    prov = _slug(task.provider, 12)
    source = _slug(task.source_id, 24)
    external = _slug(task.external_id, 40)
    return f"{prov}-{source}-{external}"


def normalize_priority(value: str) -> str:
    value = str(value or "").strip().upper()
    return value if _PRIORITY_RE.match(value) else "P2"


def build_task_file(task: ExternalTask, source: dict[str, Any]) -> tuple[str, str]:
    """ExternalTask → (文件名, 任务文件内容)。"""
    stem = task_stem(task)
    label = str(source.get("label") or source.get("id") or task.provider)
    title = re.sub(r"[\r\n]+", " ", _RESERVED_MARKER_RE.sub(" ", task.title)).strip()[:MAX_TITLE_CHARS] \
        or f"{label} #{task.external_id}"
    body = (task.body or "").strip()[:MAX_BODY_CHARS] or title
    # 外部正文里若夹带保留系统节标记（HTML 注释或转义文本），一律剥掉
    body = _RESERVED_MARKER_RE.sub("", body).strip() or title
    labels = list(dict.fromkeys(x.strip() for x in task.labels if x and x.strip()))[:MAX_LABELS]
    meta: dict[str, Any] = {
        "title": title,
        "priority": normalize_priority(task.priority),
        "status": "open",
        "source": f"{label} · #{task.external_id}",
        "source_key": stem,
    }
    if labels:
        meta["labels"] = labels
    if task.url:
        meta["source_url"] = task.url
    if task.status:
        meta["external_status"] = task.status
    mapping = source.get("mapping") or {}
    if mapping.get("require_human_approval"):
        meta["requires_human_approval"] = True
    head = "---\n" + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False) + "---\n"
    parts = [f"> 来自 {label} · #{task.external_id}"]
    if task.assigned_to:
        parts.append(f"负责人 {task.assigned_to}")
    if task.updated_at:
        parts.append(f"更新于 {task.updated_at}")
    intro = " · ".join(parts) + (f"\n> {task.url}" if task.url else "") + "\n\n"
    return stem + ".md", head + "\n" + intro + body + "\n"


def filter_items(tasks: list[ExternalTask], item_ids: list[str] | None) -> list[ExternalTask]:
    """勾选导入：只保留指定的外部 ID；未给 item_ids 则全部。"""
    if not item_ids:
        return tasks
    wanted = {str(x).strip() for x in item_ids if str(x).strip()}
    return [t for t in tasks if str(t.external_id) in wanted]


def preview_items(tasks: list[ExternalTask], tasks_dir: Path) -> list[dict[str, Any]]:
    """同步预览列表：标题 / 外部状态 / 负责人 / 更新时间 / 是否已导入。"""
    known = existing_task_stems(tasks_dir)
    return [{
        "external_id": t.external_id,
        "title": re.sub(r"[\r\n]+", " ", t.title).strip()[:MAX_TITLE_CHARS] or f"#{t.external_id}",
        "status": t.status,
        "assigned_to": t.assigned_to,
        "updated_at": t.updated_at,
        "exists": task_stem(t) in known,
    } for t in tasks]


def import_external_tasks(project_name: str, source: dict[str, Any],
                           tasks: list[ExternalTask], tasks_dir: Path,
                           *, item_ids: list[str] | None = None) -> dict[str, Any]:
    """写任务文件：已存在（含 done/）跳过，单条写入失败只记该条不中断整批。"""
    selected = filter_items(tasks, item_ids)
    known = existing_task_stems(tasks_dir)
    imported = skipped = 0
    errors: list[dict[str, str]] = []
    tasks_dir.mkdir(parents=True, exist_ok=True)
    for task in selected:
        filename, content = build_task_file(task, source)
        stem = Path(filename).stem
        if stem in known:
            skipped += 1
            continue
        target = tasks_dir / filename
        try:
            target.write_text(content, encoding="utf-8")
        except OSError as e:
            errors.append({"external_id": task.external_id,
                           "reason": f"写入失败：{type(e).__name__}"})
            continue
        known.add(stem)
        imported += 1
    return {"project": project_name, "source_id": str(source.get("id") or ""),
            "total": len(selected), "imported": imported, "skipped": skipped,
            "failed": len(errors), "errors": errors}
