"""任务模型、frontmatter 解析与任务目录扫描。"""

from __future__ import annotations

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
