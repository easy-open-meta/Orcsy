"""任务源 M1：批量添加与 Markdown 文档导入。

解析与去重规则见 `docs/design-task-sources.md` §6：
- 空行忽略；Markdown 列表符（`- [ ]` / `*` / `1.`）自动去掉；
- 行首 `[P1]` / `P1:` / `P1 ` 覆盖该行优先级（行首 > defaults > P2）；
- 单行 ≤200 字、一次 ≤200 行；超长逐行报错，不静默截断；
- 标题归一化（大小写/连续空白）后与现有任务及批内重复比较；
- `dry_run` 只预览不落盘；部分失败不回滚已创建任务；
- `.md` / `.markdown` 文档导入：frontmatter `title` 或首个一级标题作任务标题，
  其余内容作正文；没有标题时回退文件名。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from orcsy.tasks.model import _parse_frontmatter, parse_task_file, priority_rank
from orcsy.tasks.service import create_or_update_task

MAX_BATCH_LINES = 200
MAX_TITLE_CHARS = 200
MAX_DEFAULT_LABELS = 10
MAX_IMPORT_FILES = 50
MAX_IMPORT_FILE_BYTES = 200_000
MAX_IMPORT_TOTAL_BYTES = 400_000
MAX_IMPORT_BODY_CHARS = 200_000

_CHECKBOX_RE = re.compile(r"^(?:[-*+]\s+)?\[[ xX]\]\s*")
_BULLET_RE = re.compile(r"^(?:[-*+]\s+|\d+[.)]\s+)")
_PRIORITY_RE = re.compile(
    r"^(?:\[(P[0-4])\]|(P[0-4])\s*[:：]|(P[0-4])\s+)(.*)$", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_ATX_H1_RE = re.compile(r"^ {0,3}#\s+(.+?)\s*#*\s*$")
_SETEXT_H1_RE = re.compile(r"^ {0,3}=+\s*$")
_LIST_OR_QUOTE_RE = re.compile(r"^\s{0,3}(?:[-*+]\s|>|\d+[.)]\s)")
_RESERVED_MARKER_RE = re.compile(r"<!--\s*orcsy:[^>]*-->", re.IGNORECASE)
_VALID_PRIORITIES = ("P0", "P1", "P2", "P3", "P4")
_MARKDOWN_SUFFIXES = (".md", ".markdown")


def _normalize_title(title: str) -> str:
    return _WS_RE.sub(" ", str(title or "")).strip().casefold()


def _clean_line(raw: str) -> str:
    line = str(raw or "").strip()
    line = _CHECKBOX_RE.sub("", line, count=1)
    line = _BULLET_RE.sub("", line, count=1)
    return line.strip()


def _clean_body(text: str) -> str:
    """规范化正文并移除保留的系统节标记，避免导入内容伪造审查/进度节。"""
    body = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    body = body.replace("\x00", "").lstrip("\ufeff")
    body = _RESERVED_MARKER_RE.sub("", body)
    return body.strip()


def _clean_title(text: str) -> str:
    return _WS_RE.sub(" ", str(text or "")).strip()


def _is_markdown_name(name: str) -> bool:
    return Path(name).suffix.lower() in _MARKDOWN_SUFFIXES


def _filename_title(name: str) -> str:
    stem = Path(name).stem.strip()
    return stem or "未命名文档"


def _find_first_h1(lines: list[str]) -> tuple[str, int, int] | None:
    """返回首个一级标题（ATX 或 Setext）及其起止行号；跳过代码围栏内容。"""
    in_fence = False
    fence_char = ""
    for idx, line in enumerate(lines):
        match = _FENCE_RE.match(line)
        if match:
            char = match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = char
            elif char == fence_char:
                in_fence = False
            continue
        if in_fence:
            continue
        match = _ATX_H1_RE.match(line)
        if match:
            return match.group(1).strip(), idx, idx
        if (line.strip() and idx + 1 < len(lines)
                and _SETEXT_H1_RE.match(lines[idx + 1])
                and not _LIST_OR_QUOTE_RE.match(line)):
            return line.strip(), idx, idx + 1
    return None


def _priority_or_default(raw: object, default_priority: str) -> str:
    """frontmatter/行内优先级只在合法 P0~P4 时生效，其余回落默认值。"""
    text = str(raw or "").strip().upper()
    return text if text in _VALID_PRIORITIES else default_priority


@dataclass
class BatchItem:
    line: int
    raw: str = ""
    title: str = ""
    priority: str = ""
    description: str = ""
    source: str = ""
    status: str = "new"          # new / duplicate / created / error
    reason: str = ""
    existing_id: str = ""
    duplicate_of_line: int | None = None
    task_id: str = ""
    error: str = ""

    def to_dict(self, *, include_body: bool = False) -> dict:
        out = {"line": self.line, "title": self.title,
               "priority": self.priority, "status": self.status}
        if self.description or include_body:
            out["body_chars"] = len(self.description)
        if include_body:
            out["description"] = self.description
        if self.source:
            out["source"] = self.source
        if self.reason:
            out["reason"] = self.reason
        if self.existing_id:
            out["existing_id"] = self.existing_id
        if self.duplicate_of_line is not None:
            out["duplicate_of_line"] = self.duplicate_of_line
        if self.task_id:
            out["id"] = self.task_id
        if self.error:
            out["error"] = self.error
        return out


def _existing_titles(tasks_dir: Path, include_archived: bool) -> dict[str, str]:
    """归一化标题 → 现有任务 ID；解析失败的任务不参与去重。"""
    out: dict[str, str] = {}
    paths = list(tasks_dir.glob("*.md"))
    done = tasks_dir / "done"
    if include_archived and done.is_dir():
        paths += list(done.glob("*.md"))
    for path in paths:
        task = parse_task_file(path)
        if task.error or not task.title:
            continue
        out.setdefault(_normalize_title(task.title), task.id)
    return out


def _defaults(data: dict) -> tuple[str, str, list[str]]:
    raw = data.get("defaults") or {}
    if not isinstance(raw, dict):
        raise ValueError("defaults 必须是对象（priority / assignee / labels）")
    priority = str(raw.get("priority") or "P2").strip().upper()
    if priority_rank(priority) > 4:
        raise ValueError(f"默认优先级不合法：{priority}")
    assignee = str(raw.get("assignee") or "").strip()
    labels_raw = raw.get("labels") or []
    if isinstance(labels_raw, str):
        labels_raw = re.split(r"[,，\s]+", labels_raw)
    if not isinstance(labels_raw, list):
        raise ValueError("defaults.labels 必须是字符串数组")
    labels: list[str] = []
    for label in labels_raw:
        text = str(label).strip()
        if text and text not in labels:
            labels.append(text)
        if len(labels) >= MAX_DEFAULT_LABELS:
            break
    return priority, assignee, labels


def parse_batch_text(text: str, *, default_priority: str = "P2",
                     existing_titles: dict[str, str] | None = None,
                     skip_duplicates: bool = True) -> list[BatchItem]:
    """把多行文本解析为 BatchItem 列表（不写盘）。"""
    raw_lines = str(text or "").splitlines()
    non_empty = [ln for ln in raw_lines if ln.strip()]
    if len(non_empty) > MAX_BATCH_LINES:
        raise ValueError(
            f"一次最多 {MAX_BATCH_LINES} 行（当前 {len(non_empty)} 行），请分批提交")
    existing = existing_titles or {}
    seen: dict[str, int] = {}
    items: list[BatchItem] = []
    for no, raw in enumerate(raw_lines, start=1):
        if not raw.strip():
            continue
        item = BatchItem(line=no, raw=raw)
        line = _clean_line(raw)
        if not line:
            item.status = "error"
            item.error = "标题为空（只有列表符）"
            items.append(item)
            continue
        priority = default_priority
        match = _PRIORITY_RE.match(line)
        if match:
            priority = next(g for g in match.groups()[:3] if g).upper()
            line = (match.group(4) or "").strip()
            if not line:
                item.status = "error"
                item.error = "标题为空（只有优先级标记）"
                items.append(item)
                continue
        item.title = line
        item.priority = priority
        _apply_item_checks(item, existing, seen, skip_duplicates)
        items.append(item)
    return items


def parse_batch_items(items: list, *, default_priority: str = "P2",
                      existing_titles: dict[str, str] | None = None,
                      skip_duplicates: bool = True) -> list[BatchItem]:
    """结构化行数组 → BatchItem 列表（看板逐行输入用，空行忽略）。"""
    if not isinstance(items, list):
        raise ValueError("items 必须是数组")
    if len(items) > MAX_BATCH_LINES:
        raise ValueError(
            f"一次最多 {MAX_BATCH_LINES} 行（当前 {len(items)} 行），请分批提交")
    existing = existing_titles or {}
    seen: dict[str, int] = {}
    out: list[BatchItem] = []
    for idx, raw in enumerate(items, start=1):
        if not isinstance(raw, dict):
            item = BatchItem(line=idx)
            item.status = "error"
            item.error = "行必须是 {title, priority} 对象"
            out.append(item)
            continue
        title = str(raw.get("title") or "").strip()
        if not title:
            continue  # 看板空行：忽略，不报错
        priority = str(raw.get("priority") or default_priority).strip().upper()
        source = str(raw.get("source") or "").strip()[:200]
        description = _clean_body(str(raw.get("description") or ""))
        item = BatchItem(line=idx, title=title, priority=priority,
                         description=description, source=source)
        if len(description) > MAX_IMPORT_BODY_CHARS:
            item.description = ""
            item.status = "error"
            item.error = (f"正文超过 {MAX_IMPORT_BODY_CHARS} 字"
                          f"（当前 {len(description)} 字）")
            out.append(item)
            continue
        if priority_rank(priority) > 4:
            item.status = "error"
            item.error = f"优先级不合法：{priority}"
            out.append(item)
            continue
        _apply_item_checks(item, existing, seen, skip_duplicates)
        out.append(item)
    return out


def parse_markdown_files(files: list, *, default_priority: str = "P2",
                         existing_titles: dict[str, str] | None = None,
                         skip_duplicates: bool = True) -> list[BatchItem]:
    """把一批 Markdown 文档解析为任务行（不写盘）。

    - 标题：frontmatter `title` > 首个 H1 > 文件名（去扩展名）；
    - 正文：去掉 frontmatter 与选作标题的 H1，其余内容原样保留；
    - 优先级：frontmatter `priority`（仅合法 P0~P4）> default_priority；
    - 单个文档失败只影响该行，不阻断整批。
    """
    if not isinstance(files, list):
        raise ValueError("files 必须是数组")
    if len(files) > MAX_IMPORT_FILES:
        raise ValueError(f"一次最多导入 {MAX_IMPORT_FILES} 个文档（当前 {len(files)} 个），请分批提交")
    existing = existing_titles or {}
    seen: dict[str, int] = {}
    out: list[BatchItem] = []
    total_bytes = 0
    for idx, raw in enumerate(files, start=1):
        if not isinstance(raw, dict):
            item = BatchItem(line=idx)
            item.status = "error"
            item.error = "文档必须是 {name, content} 对象"
            out.append(item)
            continue
        name = str(raw.get("name") or "").strip()[:200]
        content = raw.get("content")
        item = BatchItem(line=idx, source=name)
        if not isinstance(content, str):
            item.status = "error"
            item.error = "文档内容必须是字符串"
            out.append(item)
            continue
        data = content.encode("utf-8")
        if len(data) > MAX_IMPORT_FILE_BYTES:
            item.status = "error"
            item.error = (f"文档超过 {MAX_IMPORT_FILE_BYTES // 1000} KB"
                          f"（当前 {len(data) // 1000} KB）")
            out.append(item)
            continue
        total_bytes += len(data)
        if total_bytes > MAX_IMPORT_TOTAL_BYTES:
            raise ValueError(
                f"文档总大小超过 {MAX_IMPORT_TOTAL_BYTES // 1000} KB，请分批导入")
        if not name or not _is_markdown_name(name):
            item.status = "error"
            item.error = "仅支持 .md / .markdown 文档"
            out.append(item)
            continue
        text = content.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
        if not text.strip():
            item.status = "error"
            item.error = "文档为空"
            out.append(item)
            continue
        try:
            meta, body = _parse_frontmatter(text)
        except Exception as e:  # noqa: BLE001 — 单文档解析失败不阻断整批
            item.status = "error"
            item.error = f"无法解析文档：{e}"
            out.append(item)
            continue
        if not isinstance(meta, dict):
            meta = {}
        priority = _priority_or_default(meta.get("priority"), default_priority)
        lines = body.split("\n")
        heading = _find_first_h1(lines)
        raw_title = meta.get("title")
        meta_title = _clean_title(raw_title) if isinstance(raw_title, str) else ""
        remove_line: tuple[int, int] | None = None
        if meta_title:
            title = meta_title
            if heading and _normalize_title(heading[0]) == _normalize_title(meta_title):
                remove_line = (heading[1], heading[2])
        elif heading:
            title = _clean_title(heading[0])
            remove_line = (heading[1], heading[2])
        else:
            title = _clean_title(_filename_title(name))
        if remove_line is not None:
            start, end = remove_line
            lines = lines[:start] + lines[end + 1:]
        description = _clean_body("\n".join(lines))
        if len(description) > MAX_IMPORT_BODY_CHARS:
            item.status = "error"
            item.error = (f"正文超过 {MAX_IMPORT_BODY_CHARS} 字"
                          f"（当前 {len(description)} 字）")
            out.append(item)
            continue
        item.title = _clean_title(title)
        item.priority = priority
        item.description = description
        if not item.title:
            item.status = "error"
            item.error = "未识别到任务标题"
            out.append(item)
            continue
        _apply_item_checks(item, existing, seen, skip_duplicates)
        out.append(item)
    return out


def _apply_item_checks(item: BatchItem, existing: dict[str, str],
                       seen: dict[str, int], skip_duplicates: bool) -> None:
    """标题长度与去重检查（文本/结构化两种入口共用）。"""
    if len(item.title) > MAX_TITLE_CHARS:
        item.status = "error"
        item.error = f"标题超过 {MAX_TITLE_CHARS} 字（当前 {len(item.title)} 字）"
        return
    if not skip_duplicates:
        return
    norm = _normalize_title(item.title)
    if norm in seen:
        item.status = "duplicate"
        item.reason = "duplicate_in_batch"
        item.duplicate_of_line = seen[norm]
        return
    if norm in existing:
        item.status = "duplicate"
        item.reason = "duplicate"
        item.existing_id = existing[norm]
        return
    seen[norm] = item.line


def _create_items(agents: dict, project: str, items: list[BatchItem],
                  assignee: str, labels: list[str]) -> None:
    """按行创建任务；单行失败只标记该行，不回滚已创建任务。"""
    for item in items:
        if item.status != "new":
            continue
        try:
            result = create_or_update_task(agents, {
                "project": project,
                "title": item.title,
                "priority": item.priority,
                "status": "open",
                "description": item.description,
                "assignee": assignee,
                "labels": labels,
            })
            item.status = "created"
            item.task_id = str(result.get("id") or "")
        except Exception as e:  # noqa: BLE001 — 单行失败不阻断整批
            item.status = "error"
            item.error = str(e) or "创建失败"


def _batch_result(items: list[BatchItem], *, dry_run: bool,
                  include_body: bool = False) -> dict:
    created = [i.to_dict() for i in items if i.status == "created"]
    skipped = [i.to_dict() for i in items if i.status == "duplicate"]
    errors = [i.to_dict() for i in items if i.status == "error"]
    return {
        "ok": True,
        "dry_run": dry_run,
        "total": len(items),
        "created": created,
        "skipped": skipped,
        "errors": errors,
        "items": [i.to_dict(include_body=include_body) for i in items],
        "created_count": len(created),
        "skipped_count": len(skipped),
        "error_count": len(errors),
    }


def batch_create(agents: dict, data: dict) -> dict:
    """批量创建任务；返回逐行结果与汇总计数。"""
    project = str(data.get("project") or "").strip()
    if not project:
        raise ValueError("project 不能为空")
    agent = agents.get(project)
    if agent is None:
        raise ValueError(f"未知项目：{project}")
    text = str(data.get("text") or "")
    raw_items = data.get("items")
    dry_run = bool(data.get("dry_run"))
    if raw_items is None and not text.strip():
        return _batch_result([], dry_run=dry_run)
    default_priority, assignee, labels = _defaults(data)
    skip_duplicates = bool(data.get("skip_duplicates", True))
    include_archived = bool(data.get("include_archived", False))
    existing = _existing_titles(agent.tasks_dir, include_archived)
    if raw_items is not None:
        items = parse_batch_items(
            raw_items, default_priority=default_priority,
            existing_titles=existing, skip_duplicates=skip_duplicates)
    else:
        items = parse_batch_text(
            text, default_priority=default_priority,
            existing_titles=existing, skip_duplicates=skip_duplicates)
    if not dry_run:
        _create_items(agents, project, items, assignee, labels)
    return _batch_result(items, dry_run=dry_run)


def import_markdown(agents: dict, data: dict) -> dict:
    """导入一个或多个 Markdown 文档为任务（支持 dry_run 预览）。"""
    project = str(data.get("project") or "").strip()
    if not project:
        raise ValueError("project 不能为空")
    agent = agents.get(project)
    if agent is None:
        raise ValueError(f"未知项目：{project}")
    files = data.get("files")
    if not isinstance(files, list):
        raise ValueError("files 必须是数组")
    default_priority, assignee, labels = _defaults(data)
    skip_duplicates = bool(data.get("skip_duplicates", True))
    include_archived = bool(data.get("include_archived", False))
    existing = _existing_titles(agent.tasks_dir, include_archived)
    items = parse_markdown_files(
        files, default_priority=default_priority,
        existing_titles=existing, skip_duplicates=skip_duplicates)
    dry_run = bool(data.get("dry_run"))
    if not dry_run:
        _create_items(agents, project, items, assignee, labels)
    return _batch_result(items, dry_run=dry_run, include_body=True)


__all__ = ["BatchItem", "batch_create", "import_markdown",
           "parse_batch_items", "parse_batch_text", "parse_markdown_files",
           "MAX_BATCH_LINES", "MAX_TITLE_CHARS",
           "MAX_IMPORT_FILES", "MAX_IMPORT_FILE_BYTES", "MAX_IMPORT_TOTAL_BYTES"]
