"""任务文件模型与解析。

每个项目用 `tasks/` 目录管理任务，每个任务一个 Markdown 文件，文件名即任务 ID：

    tasks/P1-fix-login-crash.md
    tasks/P2-add-export-feature.md

文件格式（YAML frontmatter + 正文描述）：

    ---
    title: 修复登录页崩溃
    priority: P1
    status: open
    ---

    ## 现象
    登录按钮点击后应用闪退……

    ## 复现步骤
    1. …

    ## 验收标准
    - [ ] …
"""

from __future__ import annotations

import datetime as _dt
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# 优先级 P0 最高，数字越大越低；无法解析时视为 P9
_PRIORITY_RE = re.compile(r"^P(\d+)$", re.IGNORECASE)

# 任务正文里的执行进度节：执行中每轮追加，进程意外退出后由启动恢复流程接力
PROGRESS_HEADING = "## 执行进度"
# 评论区采纳进正文的需求节：正文是执行器唯一输入，这里是「讨论 → 需求」的受控落点
ADOPT_HEADING = "## 补充需求（评论区采纳）"
_FRONTMATTER_SPLIT_RE = re.compile(r"\A---\n.*?\n---\n", re.DOTALL)

# 任务状态域：awaiting_approval 是任务级人类审批门的挂起态（只由 task_approval
# 模块写入；调度器不领取，等待期不建 worktree、不消耗 token）
STATUS_AWAITING_APPROVAL = "awaiting_approval"
VALID_STATUSES = ("open", "in_progress", "done", "blocked", "cancelled",
                  STATUS_AWAITING_APPROVAL)

# 任务 ID 合法形态：ID 直接拼进任务/评论文件路径，畸形 ID（../ 等）会逃出任务
# 目录。task_service.task_path 与 task_approval 的审批端点共用这一份
TASK_ID_RE = re.compile(r"[\w][\w\-. ]{0,80}")


def priority_rank(priority: str) -> int:
    m = _PRIORITY_RE.match(priority.strip())
    return int(m.group(1)) if m else 9


@dataclass
class Task:
    id: str               # 文件名（不含 .md）
    path: Path
    title: str = ""
    priority: str = "P9"
    status: str = "open"
    labels: list[str] = field(default_factory=list)
    assignee: str = ""    # 留空表示任意 Agent 均可领取
    description: str = ""
    error: str = ""       # 解析失败原因（仅在 parse_errors 中出现）
    # 看板拖拽排序的手动序号（frontmatter order: N）；None = 未手动排过，
    # 同优先级内决定显示与领取顺序
    order: int | None = None
    # 最近一次受阻的轮次戳（frontmatter requeue_seq: N，重新入队时写入）。
    # 领取排序的最高优先信号：数值越大 = 越近被重新入队，越先领取——
    # 受阻任务（如后端失败）重跑不应排到队尾等所有新任务跑完
    requeue_seq: int = 0
    # 待审查标记（frontmatter review_pending: true）：Agent 已完成并落 WIP
    # 提交到工作分支，审查门未出结论（审查中 / 审查失败待重试 / 进程中断
    # 残留）。补审扫描只认此标记——旧任务文件无此字段（解析为 false）天然
    # 不受影响，已归档任务永不追溯
    review_pending: bool = False
    # 审查不通过累计轮数（frontmatter review_round: N）；达到生效返工上限
    # 转 blocked 等人工。通过后保留作审计
    review_round: int = 0
    # 续跑标记（frontmatter resume_run: true）：上次进程在 WIP 提交/审查阶段
    # 被强杀，worktree 与提交仍在；重新认领时保留成果继续，而不是从头重跑
    resume_run: bool = False
    # 审查阶段不运行测试/构建（frontmatter review_no_tests: true）：适合文档/
    # 配置类任务或项目本身没有测试；审查只做代码级核对，避免 pytest 无测试
    # 收集（退出码 5）被误判为失败
    review_no_tests: bool = False
    # 受阻原因（frontmatter block_reason）：budget_exceeded / stale_lease 等
    block_reason: str = ""
    # 受阻原因全文（frontmatter block_notes）：block_reason 只是分类码，
    # 这里存 Agent 给出的完整受阻说明（模型未按协议给结论、预算超限详情、
    # LLM 错误等），供看板卡片直接展示——避免原因只藏在任务正文结果节里，
    # 用户在卡片上只看到「受阻」却看不到为什么受阻
    block_notes: str = ""
    # 项目小组协同与 DAG 依赖字段（均可选，老任务缺省取默认值）
    depends_on: list[str] = field(default_factory=list)  # 前置任务 ID 列表；全部进入 done/ 后才可领取
    parent_id: str = ""      # 所属父需求或触发当前 Bug 的 QA 任务 ID
    split_depth: int = 0     # 拆分深度（用户下发=0，PM 拆出=1），防 PM 递归无限拆分
    qa_round: int = 0        # QA 回归测试已执行轮数（防 Bug 修复死循环）
    # 预估耗时（frontmatter estimate_minutes，分钟）：ORC-01 时间超限触发重规划；
    # None = 未预估，不参与时间判定
    estimate_minutes: int | None = None
    created_by: str = ""     # 创建者标识（user / issue / pm / qa）
    # 时间戳（frontmatter created_at / finished_at）：OBS-01 等待时间与端到端
    # 时长口径。旧任务缺省为空，指标按不可用处理，不伪造时间。
    created_at: str = ""
    finished_at: str = ""
    # 人工修订耗时（frontmatter manual_revision_minutes，可选）：人工在看板/
    # 评论中处理审查意见或改需求的耗时；由人工填写，系统只聚合，不自动猜测。
    manual_revision_minutes: float | None = None
    # 执行前是否需要人类审批（frontmatter requires_human_approval，三态）：
    # True 必等、False 必不等、None 未标注 → 继承全局开关 task_approval.enabled。
    # 判定逻辑在 task_approval.needs_approval，这里只承载原始标注
    requires_human_approval: bool | None = None
    # 审批批准凭证（frontmatter approval_granted）：值是审批决定评论的 ID。
    # 人类同意后写入，让标注了 requires_human_approval 的任务被放行**一次**——
    # 调度器领取时（标 in_progress）立即清除，下次再入队仍会重新触发审批。
    # 没有它，「同意 → 回 open → 再次挂起」会变成永远放行不了的死循环
    approval_granted: str = ""

    @property
    def rank(self) -> int:
        return priority_rank(self.priority)

    @property
    def is_actionable(self) -> bool:
        return self.status == "open" and not self.error

    @property
    def kind(self) -> str:
        """从文件名/标签粗略推断任务类型，供日志与提交信息使用。"""
        text = f"{self.id} {' '.join(self.labels)}".lower()
        if "bug" in text or "fix" in text or "修复" in text:
            return "bugfix"
        if "feat" in text or "add" in text or "功能" in text:
            return "feature"
        return "task"


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            try:
                meta = yaml.safe_load(parts[1]) or {}
                if isinstance(meta, dict):
                    return meta, parts[2].strip()
            except yaml.YAMLError:
                pass
    return {}, text.strip()


def parse_task_file(path: Path) -> Task:
    """解析单个任务文件；解析失败时返回带 error 的 Task（保留文件定位信息）。"""
    task_id = path.stem
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        return Task(id=task_id, path=path, error=f"无法读取文件：{e}")

    meta, body = _parse_frontmatter(text)
    title = str(meta.get("title") or "").strip()
    priority = str(meta.get("priority") or "P9").strip().upper()
    status = str(meta.get("status") or "open").strip().lower()
    labels_raw = meta.get("labels")
    labels = (
        [str(x).strip() for x in labels_raw if str(x).strip()]
        if isinstance(labels_raw, list) else []
    )
    # order 非法/缺失都当 None（未手动排序），不让脏值把任务判成解析失败
    order: int | None = None
    order_raw = meta.get("order")
    if isinstance(order_raw, int) and not isinstance(order_raw, bool):
        order = order_raw
    elif isinstance(order_raw, str) and order_raw.strip().lstrip("-").isdigit():
        order = int(order_raw.strip())
    # 受阻重入队轮次戳：缺失/非法按 0（从未受阻重入队）
    requeue_seq = 0
    seq_raw = meta.get("requeue_seq")
    if isinstance(seq_raw, int) and not isinstance(seq_raw, bool) and seq_raw > 0:
        requeue_seq = seq_raw
    elif isinstance(seq_raw, str) and seq_raw.strip().isdigit():
        requeue_seq = int(seq_raw.strip())

    # 待审查标记：truthy 即真（宽解析，不让脏值把任务判成解析失败）
    review_pending = bool(meta.get("review_pending", False))

    # 审查不通过轮数：缺失/非法按 0
    review_round = 0
    rr_raw = meta.get("review_round")
    if isinstance(rr_raw, int) and not isinstance(rr_raw, bool) and rr_raw > 0:
        review_round = rr_raw
    elif isinstance(rr_raw, str) and rr_raw.strip().isdigit():
        review_round = int(rr_raw.strip())

    # 续跑标记：缺失/非法按 false（旧任务文件天然兼容）
    resume_run = bool(meta.get("resume_run", False))
    review_no_tests = bool(meta.get("review_no_tests", False))
    block_reason = str(meta.get("block_reason") or "").strip()
    block_notes = str(meta.get("block_notes") or "").strip()

    # 前置依赖任务 ID 列表：支持列表或逗号分隔字符串，去重保序
    depends_on: list[str] = []
    deps_raw = meta.get("depends_on")
    if isinstance(deps_raw, list):
        raw_list = [str(x).strip() for x in deps_raw if str(x).strip()]
    elif isinstance(deps_raw, str) and deps_raw.strip():
        raw_list = [x.strip() for x in deps_raw.split(",") if x.strip()]
    else:
        raw_list = []
    seen_deps: set[str] = set()
    for d in raw_list:
        if d not in seen_deps:
            seen_deps.add(d)
            depends_on.append(d)

    parent_id = str(meta.get("parent_id") or "").strip()

    split_depth = 0
    sd_raw = meta.get("split_depth")
    if isinstance(sd_raw, int) and not isinstance(sd_raw, bool) and sd_raw > 0:
        split_depth = sd_raw
    elif isinstance(sd_raw, str) and sd_raw.strip().isdigit():
        split_depth = int(sd_raw.strip())

    qa_round = 0
    qa_raw = meta.get("qa_round")
    if isinstance(qa_raw, int) and not isinstance(qa_raw, bool) and qa_raw > 0:
        qa_round = qa_raw
    elif isinstance(qa_raw, str) and qa_raw.strip().isdigit():
        qa_round = int(qa_raw.strip())

    created_by = str(meta.get("created_by") or "").strip()
    created_at = str(meta.get("created_at") or "").strip()
    finished_at = str(meta.get("finished_at") or "").strip()
    manual_revision_minutes: float | None = None
    mr_raw = meta.get("manual_revision_minutes")
    if isinstance(mr_raw, (int, float)) and not isinstance(mr_raw, bool):
        manual_revision_minutes = max(0.0, float(mr_raw))
    elif isinstance(mr_raw, str):
        try:
            manual_revision_minutes = max(0.0, float(mr_raw.strip()))
        except ValueError:
            manual_revision_minutes = None

    estimate_minutes: int | None = None
    est_raw = meta.get("estimate_minutes")
    if isinstance(est_raw, int) and not isinstance(est_raw, bool) and est_raw > 0:
        estimate_minutes = est_raw
    elif isinstance(est_raw, str) and est_raw.strip().isdigit():
        estimate_minutes = int(est_raw.strip()) or None
    if estimate_minutes is not None and estimate_minutes > 1440:
        estimate_minutes = 1440

    # 三态审批标注：只认布尔（含 true/false 字符串），其余一律按未标注
    rha_raw = meta.get("requires_human_approval")
    if isinstance(rha_raw, bool):
        requires_human_approval: bool | None = rha_raw
    elif isinstance(rha_raw, str) and rha_raw.strip().lower() in ("true", "false"):
        requires_human_approval = rha_raw.strip().lower() == "true"
    else:
        requires_human_approval = None
    approval_granted = str(meta.get("approval_granted") or "").strip()

    if not title:
        return Task(id=task_id, path=path, error="缺少 frontmatter 中的 title 字段")
    if priority_rank(priority) > 4:
        return Task(id=task_id, path=path, title=title, error=f"priority 不合法：{priority}（应为 P0~P4）")
    if status not in VALID_STATUSES:
        return Task(id=task_id, path=path, title=title, error=f"status 不合法：{status}")
    if not body.strip():
        return Task(id=task_id, path=path, title=title, error="任务正文为空，缺少描述")

    return Task(
        id=task_id,
        path=path,
        title=title,
        priority=priority,
        status=status,
        labels=labels,
        assignee=str(meta.get("assignee") or "").strip(),
        description=body,
        order=order,
        requeue_seq=requeue_seq,
        review_pending=review_pending,
        review_round=review_round,
        resume_run=resume_run,
        review_no_tests=review_no_tests,
        block_reason=block_reason,
        block_notes=block_notes,
        depends_on=depends_on,
        parent_id=parent_id,
        split_depth=split_depth,
        qa_round=qa_round,
        estimate_minutes=estimate_minutes,
        created_by=created_by,
        created_at=created_at,
        finished_at=finished_at,
        manual_revision_minutes=manual_revision_minutes,
        requires_human_approval=requires_human_approval,
        approval_granted=approval_granted,
    )


def scan_tasks(tasks_dir: Path) -> tuple[list[Task], list[Task]]:
    """扫描任务目录，返回 (可执行任务按优先级升序, 解析失败任务)。

    只有 status=open 且解析成功的任务才会进入可执行列表。
    """
    tasks: list[Task] = []
    errors: list[Task] = []
    if not tasks_dir.is_dir():
        return tasks, errors

    for path in sorted(tasks_dir.glob("*.md")):
        task = parse_task_file(path)
        if task.error:
            errors.append(task)
        elif task.is_actionable:
            tasks.append(task)

    # 领取顺序：**受阻后重新入队的任务最优先**（requeue_seq 越大 = 越近受阻，
    # 如后端失败重跑应接着上次的上下文继续，而不是排到队尾等所有新任务），
    # 其次看板拖拽的手动序（同优先级内），最后回退优先级 → id
    tasks.sort(key=lambda t: (
        0 if t.requeue_seq > 0 else 1,
        -t.requeue_seq,
        t.rank,
        0 if t.order is not None else 1,
        t.order if t.order is not None else 0,
        t.id,
    ))
    return tasks, errors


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
        from .task_comments import move_comments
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


# ---- 任务 DAG 依赖引擎 ----

def collect_task_statuses(tasks_dir: Path) -> tuple[dict[str, str], set[str]]:
    """收集项目任务目录的状态映射与已完成集合（含 tasks/done/）。

    返回 (all_statuses, done_ids)：
    - done_ids: tasks/done/*.md 的文件名 stem，以及 tasks/*.md 中 status=="done" 的 ID；
    - all_statuses: 所有已知任务的 {task_id: status}（done/ 内固定为 "done"）。
    """
    all_statuses: dict[str, str] = {}
    done_ids: set[str] = set()
    if not tasks_dir.is_dir():
        return all_statuses, done_ids

    done_dir = tasks_dir / "done"
    if done_dir.is_dir():
        for f in done_dir.glob("*.md"):
            done_ids.add(f.stem)
            all_statuses[f.stem] = "done"

    for f in tasks_dir.glob("*.md"):
        t = parse_task_file(f)
        if t.error:
            all_statuses[f.stem] = "error"
        else:
            all_statuses[f.stem] = t.status
            if t.status == "done":
                done_ids.add(f.stem)
    return all_statuses, done_ids


def evaluate_task_dependencies(
    task: Task,
    all_statuses: dict[str, str],
    done_ids: set[str],
) -> dict:
    """评估单个任务的依赖就绪状态。

    返回字典：
    - dep_state: "ready"（可领取）| "waiting"（等待前置进行中）| "upstream_blocked"（前置受阻/取消/解析失败）
    - blocking_deps: 尚未满足的前置任务列表 [{"id": str, "status": str}]
    - done_count: 已完成前置数量
    - total_deps: 总前置数量
    """
    deps = task.depends_on
    if not deps:
        return {
            "dep_state": "ready",
            "blocking_deps": [],
            "done_count": 0,
            "total_deps": 0,
        }

    done_count = 0
    blocking_deps: list[dict[str, str]] = []
    has_upstream_blocked = False
    for dep_id in deps:
        if dep_id in done_ids:
            done_count += 1
        else:
            st = all_statuses.get(dep_id, "missing")
            blocking_deps.append({"id": dep_id, "status": st})
            if st in ("blocked", "cancelled", "error"):
                has_upstream_blocked = True

    if done_count == len(deps):
        dep_state = "ready"
    elif has_upstream_blocked:
        dep_state = "upstream_blocked"
    else:
        dep_state = "waiting"

    return {
        "dep_state": dep_state,
        "blocking_deps": blocking_deps,
        "done_count": done_count,
        "total_deps": len(deps),
    }


def detect_dependency_cycle(
    tasks_dir: Path,
    extra_edges: dict[str, list[str]] | None = None,
) -> list[str] | None:
    """检查任务依赖图是否存在环。无环返回 None，有环返回环路径列表 [a, b, ..., a]。"""
    adj: dict[str, list[str]] = {}
    if tasks_dir.is_dir():
        for f in tasks_dir.glob("*.md"):
            t = parse_task_file(f)
            if not t.error:
                adj[t.id] = list(t.depends_on)
    if extra_edges:
        for k, v in extra_edges.items():
            adj[k] = list(v)

    state: dict[str, int] = {}  # 0=未访问, 1=访问中, 2=已完成
    stack: list[str] = []

    def dfs(node: str) -> list[str] | None:
        state[node] = 1
        stack.append(node)
        for nxt in adj.get(node, ()):
            st = state.get(nxt, 0)
            if st == 1:
                idx = stack.index(nxt)
                return stack[idx:] + [nxt]
            if st == 0:
                cyc = dfs(nxt)
                if cyc:
                    return cyc
        stack.pop()
        state[node] = 2
        return None

    for nid in list(adj):
        if state.get(nid, 0) == 0:
            cyc = dfs(nid)
            if cyc:
                return cyc
    return None


def _agent_result_summary(description: str, max_chars: int) -> str:
    """从任务正文提取「## Agent 处理结果」节；超过上限截断。"""
    body = description or ""
    heading = "## Agent 处理结果"
    idx = body.find(heading)
    if idx >= 0:
        rest = body[idx + len(heading):]
        nxt = re.search(r"\n## (?!Agent 处理结果)", rest)
        section = rest[:nxt.start()].strip() if nxt else rest.strip()
        # 系统结果节的起止标记（HTML 注释）不属于摘要内容
        section = re.sub(r"<!--\s*orcsy:[^>]*-->\s*", "", section).strip()
    else:
        section = body.strip()
    if len(section) > max_chars:
        section = section[:max_chars].rstrip() + "\n…（已截断）"
    return section


def read_done_summaries(
    tasks_dir: Path,
    dep_ids: list[str],
    max_chars_per_dep: int = 1500,
) -> list[dict[str, str]]:
    """读取前置已完成任务的「## Agent 处理结果」摘要（供下游任务契约对齐）。"""
    out: list[dict[str, str]] = []
    if not dep_ids or not tasks_dir.is_dir():
        return out

    for dep_id in dep_ids:
        cand = tasks_dir / "done" / f"{dep_id}.md"
        if not cand.is_file():
            cand = tasks_dir / f"{dep_id}.md"
        if not cand.is_file():
            continue
        t = parse_task_file(cand)
        if t.error:
            continue
        out.append({
            "id": dep_id,
            "title": t.title,
            "assignee": t.assignee,
            "summary": _agent_result_summary(t.description, max_chars_per_dep),
        })
    return out


def read_dependency_overview(
    tasks_dir: Path,
    dep_ids: list[str],
    max_summary_chars: int = 600,
) -> list[dict]:
    """读取前置任务概览（看板任务详情用）：状态 + 是否归档 + 成果摘要。

    与 `read_done_summaries` 不同：不存在的依赖也返回 missing 条目，前端可
    提示「任务已删除」；未完成的任务只给状态，不把整段需求正文当成果展示。
    """
    out: list[dict] = []
    if not dep_ids:
        return out
    for dep_id in dep_ids:
        done_path = tasks_dir / "done" / f"{dep_id}.md"
        active_path = tasks_dir / f"{dep_id}.md"
        archived = done_path.is_file()
        path = done_path if archived else active_path
        if not path.is_file():
            out.append({
                "id": dep_id, "title": "", "status": "missing",
                "assignee": "", "archived": False, "missing": True,
                "summary": "", "qa_round": 0, "parent_id": "",
            })
            continue
        t = parse_task_file(path)
        summary = ""
        if not t.error and t.status == "done":
            summary = _agent_result_summary(t.description, max_summary_chars)
        out.append({
            "id": dep_id,
            "title": t.title,
            "status": t.status,
            "assignee": t.assignee,
            "archived": archived,
            "missing": False,
            "summary": summary,
            "qa_round": t.qa_round,
            "parent_id": t.parent_id,
        })
    return out


MAX_ORIGINAL_REQUIREMENT_CHARS = 6000

# 执行器/审查器回写到任务正文的运行时段落，不属于用户原始需求。
_ORIGINAL_REQUIREMENT_STOP_MARKERS = (
    "\n## 执行进度",
    "\n## 审查结果",
    "\n## 安全审查结果",
    "\n## 风险审批",
    "\n## Agent 处理结果",
    "\n<!-- orcsy:agent-result:start -->",
)


def extract_original_requirement(description: str,
                                 max_chars: int = MAX_ORIGINAL_REQUIREMENT_CHARS) -> str:
    """提取任务正文中用户/PM 写入的需求部分，剥离运行期追加的进度/审查/结果段。"""
    text = str(description or "")
    cut = len(text)
    for marker in _ORIGINAL_REQUIREMENT_STOP_MARKERS:
        idx = text.find(marker)
        if idx >= 0 and idx < cut:
            cut = idx
    cleaned = text[:cut].strip()
    if max_chars > 0 and len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rstrip() + "\n…(truncated)"
    return cleaned


def find_task_by_id(tasks_dir: Path, task_id: str) -> Task | None:
    """按任务 ID 在活动任务或 done/ 归档目录中查找并解析任务。"""
    tid = str(task_id or "").strip()
    if not tid or not tasks_dir.is_dir():
        return None
    for cand in (tasks_dir / f"{tid}.md", tasks_dir / "done" / f"{tid}.md"):
        if cand.is_file():
            t = parse_task_file(cand)
            if not t.error:
                return t
    return None


def task_original_requirement(task: Task, max_hops: int = 10) -> str:
    """返回派生任务所属根任务的原始用户需求；根任务/找不到父链时返回空串。

    子任务正文是 PM 重写后的描述，可能遗漏或改写用户原始约束（技术栈、离线/依赖
    限制、验收与 QA 要求）。执行与审查阶段把根任务需求作为权威上下文透传，避免
    需求在拆分交接中静默丢失。
    """
    if not getattr(task, "parent_id", ""):
        return ""
    task_path = getattr(task, "path", None)
    if task_path is None:
        return ""
    tasks_dir = Path(task_path).parent
    root = task
    seen: set[str] = {root.id}
    for _ in range(max(1, max_hops)):
        pid = str(getattr(root, "parent_id", "") or "").strip()
        if not pid or pid in seen:
            break
        parent = find_task_by_id(tasks_dir, pid)
        if parent is None:
            break
        seen.add(parent.id)
        root = parent
    if root is task:
        return ""
    return extract_original_requirement(root.description)


__all__ = [
    "Task",
    "MAX_ORIGINAL_REQUIREMENT_CHARS",
    "append_progress",
    "append_task_dependencies",
    "collect_task_statuses",
    "detect_dependency_cycle",
    "evaluate_task_dependencies",
    "extract_original_requirement",
    "find_task_by_id",
    "increment_task_file_qa_round",
    "increment_task_file_review_round",
    "parse_task_file",
    "priority_rank",
    "read_dependency_overview",
    "read_done_summaries",
    "remove_task_section",
    "scan_tasks",
    "set_task_file_assignee",
    "set_task_file_block_reason",
    "set_task_file_block_notes",
    "set_task_file_dependencies",
    "set_task_file_order",
    "set_task_file_resume",
    "set_task_file_review_pending",
    "set_task_file_status",
    "task_original_requirement",
    "upsert_task_section",
]


