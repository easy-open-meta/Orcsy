"""ProjectAgent 公共辅助：结果节改写、任务新鲜度、重启恢复（从 orcsy/agent.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path

from orcsy.config import ProjectConfig
from orcsy.runtime.claims import ProjectClaims
from orcsy.runtime.logging_setup import get_logger
from orcsy.tasks.model import (
    Task,
    _parse_frontmatter,
    append_progress,
    parse_task_file,
    set_task_file_resume,
    set_task_file_status,
)

# 回写到任务文件的结果节
_RESULT_HEADING = "## Agent 处理结果"
# 系统结果节标记：带标记的精确保留/替换，避免旧实现按「到下一个 ## 标题」
# 删除时把夹在结果节与下一个标题之间的原始任务正文一起吃掉（2026-12-09）。
_RESULT_START = "<!-- orcsy:agent-result:start -->"
_RESULT_END = "<!-- orcsy:agent-result:end -->"
def _strip_result_section(body: str) -> str:
    """移除旧结果节：带标记的精确删除；旧格式只删标题后的连续列表块。

    旧格式没有结束标记，旧实现用 ``.*?(?=\\n## |\\Z)`` 删到下一个标题，
    会把「结果节 → 下一个标题」之间的纯文本正文（PM 创建任务的标题/范围）
    一并删掉。这里对无标记的旧结果节只消费连续的列表/表格/缩进行，遇到
    正文段落立即停止，优先保住任务正文。
    """
    marked = re.compile(
        re.escape(_RESULT_START) + r".*?" + re.escape(_RESULT_END) + r"\n?",
        re.DOTALL)
    if _RESULT_START in body:
        return marked.sub("", body, count=1)
    lines = body.splitlines(keepends=True)
    out: list[str] = []
    i = 0
    while i < len(lines):
        if lines[i].strip() == _RESULT_HEADING:
            i += 1
            # 只认「结果节」的固定形态（首行 `- 时间：`）；否则仅移除标题行，
            # 避免把以列表开头的任务正文（如验收清单）误当旧结果删掉。
            j = i
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and lines[j].strip().startswith("- 时间："):
                i = j
                # 生成的结果节是连续行（空行即与正文的分界）；吃到空行/标题为止，
                # 这样以列表开头的任务正文（前面有空行分隔）不会被误删。
                while i < len(lines):
                    s = lines[i].strip()
                    if not s or s.startswith("#"):
                        break
                    i += 1
            continue
        out.append(lines[i])
        i += 1
    return "".join(out)
def _result_block(result_section: str) -> str:
    """系统结果节（带起止标记，供下一次精确替换）。"""
    return (f"{_RESULT_START}\n{_RESULT_HEADING}\n\n"
            f"{result_section.strip()}\n\n{_RESULT_END}\n")
# 审查结论节（通过/不通过共用；问题清单逐条列在其下）
_REVIEW_HEADING = "## 审查结果"
_CI_HEADING = "## CI 门禁结果"
_QUALITY_HEADING = "## 质量门结果"
_SECURITY_HEADING = "## 安全审查结果"
# 合入前风险审批节（仅实际触发审批的任务写，避免日常噪音）
_RISK_HEADING = "## 风险审批"
# 审查模型确定性错误（鉴权/配额/模型名/请求非法）：重试不会自愈，直接转人工
_PERMANENT_REVIEW_ERROR_RE = re.compile(r"HTTP\s+(?:400|401|403|404)\b")
_FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)
def _now_str() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
def parse_task_fresh(path: Path) -> Task:
    """实时解析单个任务文件（补审扫描用）：扫描间隔内文件可能已被改写。"""
    return parse_task_file(path)
def recover_interrupted_tasks(project: ProjectConfig,
                              claims: ProjectClaims | None = None) -> list[str]:
    """进程启动时恢复上次意外退出遗留的 in_progress 任务。

    强杀/断电等场景下任务文件停在 in_progress，而扫描只认 open——不处理
    就永远卡死。这里把遗留任务重置为 open 重新入队，并在「执行进度」节
    写入中断说明（最后活动时间取自文件 mtime，即最后一次进度落盘时刻）。
    返回被重置的任务 ID 列表。只在进程启动时调用一次（配置热重载不触发，
    避免误伤正在执行中的任务）。

    review_pending=true 的任务跳过：那是「已完成、WIP 提交已落、审查门未出
    结论」的残留——交给补审扫描只重跑审查，不整任务重跑（否则执行 Agent 的
    token 白烧一遍）。

    V1-R2：若租约状态里有续跑标记（WIP 提交已落 / 审查阶段中断），保留
    worktree 成果，写 resume_run=true 让下次执行续跑而不是从头重放。
    """
    tasks_dir = project.path / project.tasks_dir
    if not tasks_dir.is_dir():
        return []
    reset: list[str] = []
    for path in sorted(tasks_dir.glob("*.md")):
        try:
            meta, _ = _parse_frontmatter(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        if str(meta.get("status") or "").strip().lower() != "in_progress":
            continue
        task_id = path.stem
        if bool(meta.get("review_pending", False)):
            # 审中止残留：WIP 已落，只差补审。状态回到 open（扫描会因
            # review_pending 跳过执行），由补审扫描接续；不再长期冒充
            # 「执行中」让看板误以为任务还在跑。
            if set_task_file_status(path, "open"):
                append_progress(
                    path,
                    "**进程意外退出，审查未出结论**：已重置为待办，等待补审扫描"
                    "（只重跑审查，不重跑执行 Agent）。")
                try:
                    from orcsy.tasks.state import update_state
                    update_state(
                        tasks_dir, task_id, status="open",
                        phase="review_interrupted",
                        summary="Process interrupted before review concluded; pending re-review",
                        resume=True)
                except Exception:  # noqa: BLE001 — 状态外化旁路
                    pass
                reset.append(task_id)
            continue
        try:
            last = _dt.datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        except OSError:
            last = "未知时间"
        resumed = False
        if claims is not None:
            try:
                resumed = claims.has_resume(task_id)
            except Exception:  # noqa: BLE001 — 租约状态读失败按普通中断处理
                get_logger(f"agent.{project.name}").warning(
                    "读取续跑标记失败（按普通中断处理）", exc_info=True)
        if resumed:
            set_task_file_resume(path, True)
            append_progress(
                path,
                f"**进程意外退出，任务被中断**（最后活动 {last}）。"
                "检测到中断前已产生 WIP 提交/审查成果：worktree 已保留，"
                "重新入队后从现有成果继续，不从头重放。")
        else:
            set_task_file_resume(path, False)
            append_progress(
                path,
                f"**进程意外退出，任务被中断**（最后活动 {last}）。"
                "已重置为待办重新执行；git 项目 worktree 里未提交的改动会在下次执行时重置丢弃。")
        if claims is not None:
            try:
                claims.release(task_id)
            except Exception:  # noqa: BLE001 — 过期租约由 TTL 自然回收
                get_logger(f"agent.{project.name}").warning(
                    "释放中断任务租约失败（忽略）", exc_info=True)
        if set_task_file_status(path, "open"):
            try:
                from orcsy.tasks.state import update_state
                update_state(
                    tasks_dir, task_id, status="open", phase="interrupted",
                    summary=(
                        f"Run interrupted (last activity {last}); "
                        + ("resume preserved artifacts" if resumed else "queued for fresh execution")),
                    resume=resumed)
            except Exception:  # noqa: BLE001 — 状态外化旁路
                pass
            reset.append(task_id)
    return reset


__all__ = [
    "_RESULT_HEADING",
    "_RESULT_START",
    "_RESULT_END",
    "_strip_result_section",
    "_result_block",
    "_REVIEW_HEADING",
    "_CI_HEADING",
    "_QUALITY_HEADING",
    "_SECURITY_HEADING",
    "_RISK_HEADING",
    "_PERMANENT_REVIEW_ERROR_RE",
    "_FRONTMATTER_RE",
    "_now_str",
    "parse_task_fresh",
    "recover_interrupted_tasks",
]
