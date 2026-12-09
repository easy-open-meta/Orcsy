"""审查 Agent：任务合并前的独立结果审查（合并前审查门，见 docs/design-review-agent.md）。

与任务 agent 的分工：
- 任务 agent（executor.py）：改代码、自验证，结论落在 finish 工具；
- 审查 agent（本模块）：用**另一个模型**只读核查任务成果（对照需求与验收
  标准抽查实现真实性，可选跑测试实测验证），结论同样落在 finish 工具——
  action=completed 映射 pass、blocked 映射 fail。

执行方式复用 LLMClient.run_task_loop + 只读工具集（可选 run_command 跑测试），
不引入第二套循环；停止信号与任务共用同一注册表，看板「强制停止」审查期间
同样生效。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import LLMConfig, ProjectConfig
from .llm import FinishSignal, LLMClient, LLMError, finish_response
from .logging_setup import get_logger
from .prompts import build_review_prompt, build_review_system_prompt, prompt_cache_info
from .task_control import get_task_controls
from .task_model import Task
from .tools import TaskStopped, ToolContext

# 审查结论（ReviewResult.verdict）
VERDICT_PASS = "pass"
VERDICT_FAIL = "fail"
VERDICT_ERROR = "error"
VERDICT_SKIPPED = "skipped"


@dataclass
class ReviewIssue:
    """结构化审查意见（finish.issues 的规范化形态）。

    severity：blocker / major / minor；pre_existing：改动前已存在（不阻断本次）。
    """

    file: str
    severity: str   # blocker / major / minor
    message: str
    line: int | None = None
    pre_existing: bool = False
    # 审查发现核实结果（VAL-02）：文件/行号能在当前工作区定位才可信；
    # 无法核实的发现保留展示但不参与「强制不通过」判定
    verified: bool = True
    verification: str = ""


@dataclass
class ReviewResult:
    """审查结论：verdict + 审计信息。error 表示审查本身失败（非任务不合格）。

    source：review（AI 审查）/ ci（CI 门禁）/ quality（确定性质量门）。
    后两者复用同一返工闭环，但不产生审查用量与模型信息。
    """

    verdict: str          # pass / fail / error / skipped
    summary: str = ""     # 一句话审查结论
    issues: list[ReviewIssue] = field(default_factory=list)
    issues_raw: str = ""  # 结构化清单为空时的纯文本兜底（finish notes 原文）
    model: str = ""       # 实际审查模型（审计）
    turns: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    error: str = ""       # error 时的失败原因
    source: str = "review"  # review / ci / quality


def verify_review_issues(work_root: Path,
                         issues: list[ReviewIssue]) -> list[ReviewIssue]:
    """核对审查问题的文件与行号是否真实存在（VAL-02）。

    只做确定性核实，不做语义判断：文件不存在、路径越界、行号超出文件范围
    或行号非法时标记 verified=False，并给出简短原因。核实结果会写进任务
    正文与 review.json，供人工判断「待核实」项。
    """
    root = Path(work_root).resolve()
    line_counts: dict[Path, int | None] = {}
    for issue in issues:
        issue.verified = True
        issue.verification = ""
        rel = str(issue.file or "").strip()
        if not rel:
            issue.verified = False
            issue.verification = "缺少文件路径"
            continue
        path = (root / rel).resolve()
        try:
            path.relative_to(root)
        except ValueError:
            issue.verified = False
            issue.verification = "路径越出工作区"
            continue
        if not path.is_file():
            issue.verified = False
            issue.verification = "文件不存在"
            continue
        if issue.line is None:
            continue
        if issue.line < 1:
            issue.verified = False
            issue.verification = "行号非法"
            continue
        if path not in line_counts:
            try:
                with path.open("rb") as f:
                    line_counts[path] = sum(1 for _ in f)
            except OSError:
                line_counts[path] = None
        count = line_counts[path]
        if count is None:
            issue.verified = False
            issue.verification = "文件无法读取"
        elif issue.line > count:
            issue.verified = False
            issue.verification = f"行号超出文件范围（共 {count} 行）"
    return issues


def enforce_structured_verdict(result: ReviewResult) -> ReviewResult:
    """确定性守卫：结论为通过、但仍有已核实的未处置重要问题 → 强制不通过。

    重要 = severity 为 blocker/major、pre_existing 不为 true，且 verified
    不为 false。未核实的问题只展示、不单独阻断，避免幻觉行号把任务卡死。
    """
    important = [i for i in result.issues
                 if i.severity in ("blocker", "major") and not i.pre_existing
                 and getattr(i, "verified", True)]
    if result.verdict == VERDICT_PASS and important:
        result.verdict = VERDICT_FAIL
        prefix = (f"审查结论与问题清单矛盾（存在 {len(important)} 个未处置的重要问题），"
                  "按不通过处理。")
        result.summary = f"{prefix} {result.summary}".strip()
    return result


def review_task(project: ProjectConfig, task: Task, work_root: Path,
                agent_summary: str, agent_notes: str, diff_text: str,
                review_llm: LLMConfig, *, guide_content: str = "",
                skill_bodies: dict[str, str] | None = None,
                allowed_commands: list[str] | None = None,
                approval_gate=None, max_turns: int = 10,
                allow_test_commands: bool = True,
                extra_env: dict[str, str] | None = None,
                run_recorder=None,
                budget_tracker=None,
                ci_summary: str = "", quality_summary: str = "",
                sandbox=None, code_graph_cfg=None,
                code_graph_cache_dir: Path | None = None) -> ReviewResult:
    """执行一次审查，返回结论。本函数不抛异常——所有失败都体现在结果里。

    work_root：审查工具的根目录（git 项目 = worktree，非 git 项目 = 项目根），
    由调用方传入——审查读到的都是待合并形态。approval_gate 由执行器按访问
    权限模式构建后传入（审查的 run_command 与任务 agent 同一审批语义）。
    """
    log = get_logger(f"review.{project.name}")
    started = time.monotonic()
    result = ReviewResult(verdict=VERDICT_ERROR, model=review_llm.model)
    # 审查根是唯一事实来源：不存在时直接返回 error，不进模型循环。否则模型
    # 会逐个目录换路径试探（工具全部报「目录不存在」），把环境故障误读成
    # 代码问题，几十轮后给出「不通过」。
    work_root = Path(work_root)
    if not work_root.is_dir():
        result.error = f"审查工作区不存在：{work_root}（审查未执行，修复后自动补审）"
        log.warning("任务 %s 审查跳过：工作区不存在（%s）", task.id, work_root)
        return result
    ctx = None
    controls = get_task_controls()
    stop_event = controls.begin(project.name, task.id)
    try:
        system_prompt = build_review_system_prompt(
            project, work_root, guide_content,
            allow_test_commands=allow_test_commands,
            skill_bodies=skill_bodies or {})
        if run_recorder is not None:
            try:
                run_recorder.event("prompt_cache", **prompt_cache_info(system_prompt))
            except Exception:  # noqa: BLE001 — 台账旁路
                pass
        task_prompt = build_review_prompt(
            task, agent_summary, agent_notes, diff_text,
            allow_test_commands=allow_test_commands,
            ci_summary=ci_summary, quality_summary=quality_summary)

        # 审查工具集：只读探索 + finish；allow_test_commands 时追加 run_command
        # （跑测试实测验证；受项目命令白名单与审批门约束，与任务 agent 同闸门）
        enabled = {"list_dir", "find_files", "read_file", "grep", "read_skill", "finish"}
        if allow_test_commands:
            enabled.add("run_command")
        from .lsp import get_lsp_config
        if ((code_graph_cfg is not None and getattr(code_graph_cfg, "enabled", False))
                or getattr(get_lsp_config(), "enabled", False)):
            enabled.add("code_map")

        ctx = ToolContext(root=work_root,
                          allowed_commands=allowed_commands,
                          skills=skill_bodies or {},
                          enabled_tools=frozenset(enabled),
                          approval_gate=approval_gate,
                          stop_event=stop_event,
                          extra_env=extra_env, sandbox=sandbox,
                          code_graph_cfg=code_graph_cfg,
                          code_graph_cache_dir=code_graph_cache_dir,
                          current_task=task,
                          run_recorder=run_recorder)
        client = LLMClient(review_llm)
        if run_recorder is not None:
            # 审查的模型调用同样计入本 run 的事件流
            client.event_sink = run_recorder.event
        client.budget = budget_tracker
        client.reset(system_prompt)
        try:
            resp = client.run_task_loop(task_prompt, ctx, max_turns=max_turns)
        except FinishSignal as sig:
            # run_task_loop 内部会捕获并转换；这里兜底处理（异常路径）
            resp = finish_response(sig.payload)

        result.turns = int(client.usage.get("turns", 0))
        result.prompt_tokens = int(client.usage.get("prompt_tokens", 0))
        result.completion_tokens = int(client.usage.get("completion_tokens", 0))
        result.cached_tokens = int(client.usage.get("cached_tokens", 0))
        result.cache_write_tokens = int(client.usage.get("cache_write_tokens", 0))
        result.summary = resp.summary
        result.issues = [ReviewIssue(file=i["file"], severity=i["severity"],
                                     message=i["message"], line=i.get("line"),
                                     pre_existing=bool(i.get("pre_existing")))
                         for i in resp.issues]
        # 结构化清单为空但模型给了文字说明：留作兜底展示
        if not result.issues and resp.notes:
            result.issues_raw = resp.notes

        if resp.action == "completed":
            result.verdict = VERDICT_PASS
        elif resp.action == "blocked":
            result.verdict = VERDICT_FAIL
        elif resp.action == "cannot_do":
            # 审查 Agent 明确报告环境不可用（工作区读不到等）：按 error 保持
            # 待审并自动补审。绝不能映射成 fail——环境故障不是代码缺陷，否则
            # 会触发无意义的返工/受阻。
            result.verdict = VERDICT_ERROR
            detail = (resp.summary or resp.notes or "未说明原因").strip()
            result.error = f"审查环境不可用（未访问到工作区）：{detail}"
        else:
            # split/wait_retest 不是合法审查结论：按 error 处理（不合并、可重试）
            result.verdict = VERDICT_ERROR
            result.error = f"审查结论不合法：action={resp.action}"
        verify_review_issues(work_root, result.issues)
        unverified = [i for i in result.issues
                      if not i.verified and not i.pre_existing]
        if result.verdict == VERDICT_PASS and unverified:
            result.summary = (result.summary
                              + f"（另有 {len(unverified)} 条发现未能在工作区核实，"
                                "已标记待核实，不单独阻断）").strip()
        enforce_structured_verdict(result)
    except LLMError as e:
        result.verdict = VERDICT_ERROR
        result.error = f"审查调用大模型失败：{e}"
    except TaskStopped:
        result.verdict = VERDICT_ERROR
        result.error = "审查已被用户在看板强制停止"
    except Exception as e:  # noqa: BLE001 — 审查失败不能拖垮调度循环
        log.exception("任务 %s 审查出现未预期异常", task.id)
        result.verdict = VERDICT_ERROR
        result.error = f"审查执行异常：{e}"
    finally:
        if ctx is not None:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001 — 收尾旁路
                pass
        controls.end(project.name, task.id)
    log.info("任务 %s 审查结论：%s（%.1fs，%d 轮）%s",
             task.id, result.verdict, time.monotonic() - started, result.turns,
             result.summary[:80] if result.summary else result.error[:80])
    return result
