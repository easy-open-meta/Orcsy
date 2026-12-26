"""任务文件写入操作：进度/需求节、frontmatter 字段与归档。"""

from __future__ import annotations

import datetime as _dt
import json
import re
from pathlib import Path

# 优先级 P0 最高，数字越大越低；无法解析时视为 P9
from orcsy.tasks.model.core import (
    _FRONTMATTER_SPLIT_RE,
    ADOPT_HEADING,
    PROGRESS_HEADING,
    _parse_frontmatter,
    parse_task_file,
)


def _progress_now() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d %H:%M")


def _section_marker(heading: str, *, end: bool = False) -> str:
    return f"<!-- orcsy:section:{'end' if end else 'start'}:{heading} -->"


def upsert_task_section(path: Path, heading: str, content: str) -> bool:
    """在任务正文插入/替换一个 Markdown 节（标题 + 正文）。

    节插在 frontmatter 之后、其他正文之前；同名节先删除再插入，避免多轮
    返工累积。用 HTML 注释标记起止，删除时不会吃掉后面的用户正文。
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    remove_task_section(path, heading)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    m = _FRONTMATTER_SPLIT_RE.match(text)
    head, body = (m.group(0), text[m.end():]) if m else ("", text)
    block = (f"{_section_marker(heading)}\n{heading}\n\n{content.strip()}\n"
             f"{_section_marker(heading, end=True)}\n\n")
    try:
        path.write_text(head + block + body.lstrip("\n"), encoding="utf-8")
        return True
    except OSError:
        return False


def remove_task_section(path: Path, heading: str) -> bool:
    """删除任务正文中的指定系统节；不存在时也返回 True。"""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    marked = re.compile(
        re.escape(_section_marker(heading))
        + r".*?"
        + re.escape(_section_marker(heading, end=True))
        + r"\n?",
        re.DOTALL)
    if _section_marker(heading) in text:
        updated = marked.sub("", text, count=1)
    else:
        # 兼容无标记旧节：只删标题行，绝不按「到下一个 ##」删除，避免吃掉正文
        updated = re.sub(rf"^{re.escape(heading)}\s*\n", "", text,
                         count=1, flags=re.MULTILINE)
    if updated == text:
        return True
    try:
        path.write_text(updated, encoding="utf-8")
        return True
    except OSError:
        return False


def append_progress(path: Path, entry: str, keep_last: int = 40) -> None:
    """向任务文件正文追加一行执行进度（时间戳自动加在行首）。

    进度写在正文末尾的「## 执行进度」节，每轮工具调用都落盘一次——
    进程被强杀时最多丢失正在进行的这一轮，之前的进度都在文件里。
    只保留最近 keep_last 条，避免反复中断重跑把文件撑爆。
    任何 I/O 问题静默忽略：进度记录失败不能影响任务执行本身。
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    m = _FRONTMATTER_SPLIT_RE.match(text)
    head, body = (m.group(0), text[m.end():]) if m else ("", text)

    heading = PROGRESS_HEADING
    marker = f"\n{heading}\n"
    idx = body.find(marker)
    line = f"- {_progress_now()} {entry}"
    if idx >= 0:
        start = idx + 1                              # 指向标题行首
        rest_at = start + len(heading) + 1
        nxt = re.search(r"\n## ", body[rest_at:])
        end = rest_at + nxt.start() if nxt else len(body)
        lines = [ln for ln in body[start:end].splitlines() if ln.strip()]
        lines = lines[:1] + lines[1:][-keep_last:] + [line]
        body = body[:start] + "\n".join(lines) + "\n" + body[end:]
    else:
        body = body.rstrip("\n") + f"\n\n{heading}\n\n{line}\n"
    try:
        path.write_text(head + body, encoding="utf-8")
    except OSError:
        pass


def append_body_section(path: Path, entry: str) -> bool:
    """向任务正文追加一条「补充需求（评论区采纳）」条目（评论 → 执行输入的
    受控通道，正文仍是唯一真值）。

    正文已有该节则条目追加到节内（节结束于下一个 ## 标题）；否则在「## 执行进度」
    系统节之前新建该节（无系统节则追加到正文末尾）——需求始终归在描述区，不混进
    进度节。I/O 失败返回 False 不抛异常，由调用方转用户提示。
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    m = _FRONTMATTER_SPLIT_RE.match(text)
    head, body = (m.group(0), text[m.end():]) if m else ("", text)
    heading = ADOPT_HEADING
    marker = f"\n{heading}\n"
    idx = body.find(marker)
    if idx >= 0:
        start = idx + 1                              # 指向标题行首
        rest_at = start + len(heading) + 1
        nxt = re.search(r"\n## ", body[rest_at:])
        end = rest_at + nxt.start() if nxt else len(body)
        body = body[:end].rstrip("\n") + "\n\n" + entry + "\n" + body[end:]
    else:
        prog = body.find(f"\n{PROGRESS_HEADING}\n")
        block = f"\n{heading}\n\n{entry}\n"
        if prog >= 0:
            body = body[:prog] + block + body[prog:]
        else:
            body = body.rstrip("\n") + "\n" + block
    try:
        path.write_text(head + body, encoding="utf-8")
    except OSError:
        return False
    return True


def _insert_frontmatter_field(text: str, head: str, rest_start: int,
                              line: str) -> str:
    """把一行字段插进已有 frontmatter 的收尾 --- 之前。

    _FRONTMATTER_SPLIT_RE 的 group(0) 含收尾的 "---\\n"——直接往后拼会把字段
    写到 frontmatter 外面（曾导致 order 行落在正文前、且每次重排叠加一段）。
    """
    assert head.endswith("---\n")
    return head[: -len("---\n")] + line + "---\n" + text[rest_start:]


def set_task_file_order(path: Path, order: int | None) -> bool:
    """改写/清除任务文件 frontmatter 的 order 字段（看板拖拽排序落盘用）。

    order=None 时删除该行（回到「未手动排序」）；写法与 set_task_file_status 同构。
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    m = _FRONTMATTER_SPLIT_RE.match(text)
    if order is None:
        if not m or not re.search(r"^order:.*$", m.group(0), re.MULTILINE):
            return True  # 本就没有 order 行，无需写盘
        front = re.sub(r"^order:.*\n?", "", m.group(0), flags=re.MULTILINE)
        text = front + text[m.end():]
    elif not m:
        text = f"---\norder: {order}\n---\n\n{text}"
    elif re.search(r"^order:.*$", m.group(0), re.MULTILINE):
        front = re.sub(r"^order:.*$", f"order: {order}", m.group(0), flags=re.MULTILINE)
        text = front + text[m.end():]
    else:
        text = _insert_frontmatter_field(text, m.group(0), m.end(),
                                         f"order: {order}\n")
    try:
        path.write_text(text, encoding="utf-8")
        return True
    except OSError:
        return False


def set_task_file_review_pending(path: Path, pending: bool) -> bool:
    """改写/清除任务文件 frontmatter 的 review_pending 字段（审查门状态落盘）。

    WIP 提交后写 true（崩溃可无损恢复），出结论（pass/fail/返工/受阻）写
    false；审查 error 待重试路径保持 true。写法与 set_task_file_status 同构。
    """
    return _set_frontmatter_field(path, None, "review_pending",
                                  "true" if pending else None)


def set_task_file_resume(path: Path, resume: bool) -> bool:
    """改写/清除 frontmatter 的 resume_run 标记（V1-R2 断点续跑）。"""
    return _set_frontmatter_field(path, None, "resume_run",
                                  "true" if resume else None)


def set_task_file_block_reason(path: Path, reason: str) -> bool:
    """写入/清除 frontmatter 的 block_reason（预算超限、stale_lease 等）。"""
    return _set_frontmatter_field(path, None, "block_reason",
                                  str(reason or "").strip() or None)


def set_task_file_block_notes(path: Path, notes: str) -> bool:
    """写入/清除 frontmatter 的 block_notes（受阻原因全文）。

    与 block_reason（分类码）配对：block_reason 决定统计聚合，block_notes
    提供看板卡片直接展示的完整说明。空值 = 删除该行。
    """
    return _set_frontmatter_field(path, None, "block_notes",
                                  str(notes or "").strip() or None)


def set_task_file_approval_granted(path: Path, decision_id: str | None) -> bool:
    """写入/清除 frontmatter 的审批批准凭证（None/空 = 删除该行）。"""
    clean = str(decision_id or "").strip()
    return _set_frontmatter_field(path, None, "approval_granted", clean or None)


def increment_task_file_review_round(path: Path) -> int:
    """任务文件 frontmatter 的 review_round 加一并返回新值（审查 fail 落盘用）。

    读取-改写在单线程调度循环内执行，无并发竞争。任何 I/O 问题按 0 处理。
    """
    current = 0
    try:
        meta, _ = _parse_frontmatter(path.read_text(encoding="utf-8"))
        raw = meta.get("review_round")
        if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
            current = raw
        elif isinstance(raw, str) and raw.strip().isdigit():
            current = int(raw.strip())
    except OSError:
        pass
    nxt = current + 1
    _set_frontmatter_field(path, None, "review_round", str(nxt))
    return nxt


def set_task_file_status(path: Path, status: str) -> bool:
    """改写任务文件 frontmatter 的 status 字段（无 frontmatter 时补一个）。

    重新入队（→ open）时同时写递增的 requeue_seq：受阻任务重入队后下一轮
    扫描优先领取（不排到队尾）；离开 open（标 done/blocked 等）时清除该戳。
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    if status == "open":
        seq = _next_requeue_seq(path.parent)
        changed = (_set_frontmatter_field(path, text, "status", str(status))
                   and _set_frontmatter_field(path, None, "requeue_seq", str(seq)))
        if changed:
            _set_frontmatter_field(path, None, "finished_at", None)
        return changed
    changed = _set_frontmatter_field(path, text, "status", str(status))
    if changed:
        _set_frontmatter_field(path, None, "requeue_seq", None)  # 清除受阻戳
        if status in ("done", "blocked", "cancelled"):
            _set_frontmatter_field(
                path, None, "finished_at",
                _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    return changed


def archive_task_file(path: Path, tasks_dir: Path) -> Path | None:
    """把已完成/已取消的任务文件移进 tasks/done/（与 Agent 完成归档同一落点）。

    手工在看板「标记完成」也走这里，保证归档列表状态一致。同名文件已存在时
    跳过（避免覆盖），返回目标路径；移动失败返回 None（任务留在原地，不影响状态）。
    """
    done_dir = tasks_dir / "done"
    target = done_dir / path.name
    if target == path:
        return target
    try:
        done_dir.mkdir(parents=True, exist_ok=True)
        if target.exists():
            return None
        path.replace(target)
        # 评论 sidecar 随任务归档（.comments/ → .comments/done/）
        from orcsy.tasks.comments import move_comments
        move_comments(tasks_dir, path.stem, archived=True)
        return target
    except OSError:
        return None


def _next_requeue_seq(tasks_dir: Path) -> int:
    """下一个受阻重入队轮次戳：全项目现有最大值 +1（无则 1）。"""
    seq = 0
    try:
        for f in tasks_dir.glob("*.md"):
            t = parse_task_file(f)
            seq = max(seq, t.requeue_seq)
        for f in (tasks_dir / "done").glob("*.md"):
            t = parse_task_file(f)
            seq = max(seq, t.requeue_seq)
    except OSError:
        pass
    return seq + 1


_YAML_PLAIN_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./ -]*$")


def _yaml_scalar(value: str) -> str:
    """frontmatter 标量安全写法：普通值裸写，含 YAML 特殊字符时双引号转义。"""
    raw = str(value)
    if _YAML_PLAIN_RE.fullmatch(raw):
        return raw
    return json.dumps(raw, ensure_ascii=False)


def _set_frontmatter_field(path: Path, text: str | None, field: str,
                           value: str | None) -> bool:
    """写入/更新/删除 frontmatter 的单行字段（value=None 表示删除该行）。

    text=None 时自行读文件；frontmatter 不存在则新建。任何 I/O 失败返回 False。
    """
    if text is None:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return False
    safe_value = _yaml_scalar(value) if value is not None else None
    m = _FRONTMATTER_SPLIT_RE.match(text)
    if m:
        if value is None:
            if not re.search(rf"^{field}:.*$", m.group(0), re.MULTILINE):
                return True  # 本就没有该行，无需写盘
            front = re.sub(rf"^{field}:.*\n?", "", m.group(0), flags=re.MULTILINE)
            new_text = front + text[m.end():]
        elif re.search(rf"^{field}:.*$", m.group(0), re.MULTILINE):
            front = re.sub(rf"^{field}:.*$", f"{field}: {safe_value}",
                           m.group(0), flags=re.MULTILINE)
            new_text = front + text[m.end():]
        else:
            new_text = _insert_frontmatter_field(text, m.group(0), m.end(),
                                                 f"{field}: {safe_value}\n")
    elif value is not None:
        new_text = f"---\n{field}: {safe_value}\n---\n\n{text}"
    else:
        return True  # 无 frontmatter 也没有可删的字段
    try:
        path.write_text(new_text, encoding="utf-8")
        return True
    except OSError:
        return False


def set_task_file_assignee(path: Path, assignee: str | None) -> bool:
    """改写或清除任务文件 frontmatter 的 assignee 字段。"""
    clean = str(assignee or "").strip()
    return _set_frontmatter_field(path, None, "assignee", clean if clean else None)


def set_task_file_dependencies(path: Path, deps: list[str]) -> bool:
    """改写或清除任务文件 frontmatter 的 depends_on 字段（兼容单行与多行列表）。"""
    clean: list[str] = []
    seen: set[str] = set()
    for d in deps:
        s = str(d).strip()
        if s and s != path.stem and s not in seen:
            seen.add(s)
            clean.append(s)

    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False

    m = _FRONTMATTER_SPLIT_RE.match(text)
    if m:
        front = m.group(0)
        # 剥离可能存在的单行或缩进多行 depends_on 块（(?!-) 防止误匹配收尾 ---）
        stripped_front = re.sub(
            r"^depends_on:.*(?:\n[ \t]*-(?!-).*)*\n?",
            "",
            front,
            flags=re.MULTILINE,
        )
        if clean:
            formatted = "[" + ", ".join(clean) + "]"
            new_text = _insert_frontmatter_field(
                stripped_front + text[m.end():],
                stripped_front,
                len(stripped_front),
                f"depends_on: {formatted}\n",
            )
        else:
            if stripped_front == front:
                return True
            new_text = stripped_front + text[m.end():]
    elif clean:
        formatted = "[" + ", ".join(clean) + "]"
        new_text = f"---\ndepends_on: {formatted}\n---\n\n{text}"
    else:
        return True

    try:
        path.write_text(new_text, encoding="utf-8")
        return True
    except OSError:
        return False


def append_task_dependencies(path: Path, new_deps: list[str]) -> list[str]:
    """向任务文件追加新的前置依赖（去重保序）并返回更新后的列表。"""
    t = parse_task_file(path)
    merged = list(t.depends_on)
    seen = set(merged)
    for d in new_deps:
        s = str(d).strip()
        if s and s != path.stem and s not in seen:
            seen.add(s)
            merged.append(s)
    if merged != t.depends_on:
        set_task_file_dependencies(path, merged)
    return merged


def increment_task_file_qa_round(path: Path) -> int:
    """任务文件 frontmatter 的 qa_round 加一并返回新值（QA 回归计数）。"""
    current = 0
    try:
        meta, _ = _parse_frontmatter(path.read_text(encoding="utf-8"))
        raw = meta.get("qa_round")
        if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
            current = raw
        elif isinstance(raw, str) and raw.strip().isdigit():
            current = int(raw.strip())
    except OSError:
        pass
    nxt = current + 1
    _set_frontmatter_field(path, None, "qa_round", str(nxt))
    return nxt
