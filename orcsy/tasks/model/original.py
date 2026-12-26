"""派生任务原始用户需求提取与父链追溯。"""

from __future__ import annotations

from pathlib import Path

# 优先级 P0 最高，数字越大越低；无法解析时视为 P9
from orcsy.tasks.model.core import Task, find_task_by_id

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
