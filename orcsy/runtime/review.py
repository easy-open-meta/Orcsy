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

import hashlib
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from orcsy.config import LLMConfig, ProjectConfig
from orcsy.llm import FinishSignal, LLMClient, LLMError, finish_response
from orcsy.runtime.logging_setup import get_logger
from orcsy.runtime.prompts import build_review_prompt, build_review_system_prompt, prompt_cache_info
from orcsy.tasks.control import get_task_controls
from orcsy.tasks.model import Task
from orcsy.tools import TaskStopped, ToolContext

# 审查结论（ReviewResult.verdict）
VERDICT_PASS = "pass"
VERDICT_FAIL = "fail"
VERDICT_ERROR = "error"
VERDICT_SKIPPED = "skipped"


# 审查证据保留量（默认值，可被 review.max_issues 覆盖）：
# 任务正文与返工输入只保留有限条问题，避免多轮返工把上下文撑爆；
# 未列出的问题仍计入 verdict/汇总计数，落盘工件同样受上限约束。
MAX_REVIEW_ISSUES = 100
MAX_ISSUE_MESSAGE_CHARS = 1200
MAX_ISSUES_RAW_CHARS = 4000
MAX_CRITERION_CHARS = 500
MAX_EVIDENCE_CHARS = 2000
MAX_REPRO_COMMAND_ARGS = 20
MAX_REPRO_ARG_CHARS = 300
_SEVERITY_ORDER = {"blocker": 0, "major": 1, "minor": 2}


@dataclass
class ReviewIssue:
    """结构化审查意见（finish.issues 的规范化形态）。

    severity：blocker / major / minor；pre_existing：改动前已存在（不阻断本次）。
    证据契约（P1 审查可靠性）：重要问题必须附 criterion（违反的验收标准）与
    evidence（可核实证据）；缺失时由 apply_evidence_policy 降级为提示。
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
    # 证据契约与申诉追踪（issue_id 供执行 Agent 申诉/人工裁决；fingerprint
    # 由 file+line+severity 生成，人工驳回按指纹跨轮生效）
    issue_id: str = ""
    criterion: str = ""
    evidence: str = ""
    repro_command: list[str] = field(default_factory=list)
    repro_verified: bool | None = None
    repro_detail: str = ""
    rebuttal: str = ""
    # 人工/系统裁决："" / accepted / rejected / withdrawn
    disposition: str = ""
    disposition_reason: str = ""
    disposition_actor: str = ""
    disposition_at: str = ""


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
    # 本轮是否有问题被证据策略降级/被人工裁决过滤
    evidence_downgraded: int = 0
    overrode_prior: bool = False


def issue_fingerprint(issue: ReviewIssue) -> str:
    """人工驳回/申诉跨轮匹配键：file + line + severity。

    只按位置与严重度匹配，不按 message（模型每轮措辞不同）；代码行移动后
    指纹变化，会作为新问题重新进入审查。
    """
    return f"{str(issue.file or '').strip()}|{int(issue.line or 0)}|{str(issue.severity or '').strip()}"


def issue_id_for(issue: ReviewIssue) -> str:
    """稳定短 ID：file/line/severity/message 的 sha1 前 10 位。"""
    raw = (f"{str(issue.file or '').strip()}|{int(issue.line or 0)}|"
           f"{str(issue.severity or '').strip()}|{str(issue.message or '').strip()}")
    return hashlib.sha1(raw.encode("utf-8", errors="replace")).hexdigest()[:10]


def ensure_issue_ids(issues: list[ReviewIssue]) -> None:
    for issue in issues:
        if not issue.issue_id:
            issue.issue_id = issue_id_for(issue)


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


def apply_evidence_policy(result: ReviewResult,
                          required: bool = True) -> int:
    """证据契约：重要问题缺少验收标准/证据 → 降级为提示。

    只处理已核实、非 pre_existing 的 blocker/major；minor 与未核实问题不强制。
    `repro_command` 视为证据（后续由 verify_repro_issues 复跑核验）。
    返回降级条数；若降级后不再有重要问题，fail 转 pass 并在 summary 说明。
    """
    if not required:
        return 0
    downgraded = 0
    for issue in result.issues:
        if issue.severity not in ("blocker", "major") or issue.pre_existing:
            continue
        if not getattr(issue, "verified", True):
            continue
        has_evidence = bool(issue.evidence.strip() or issue.repro_command)
        if issue.criterion.strip() and has_evidence:
            continue
        missing = []
        if not issue.criterion.strip():
            missing.append("验收标准")
        if not has_evidence:
            missing.append("证据")
        issue.severity = "minor"
        issue.message = (f"{issue.message}（原为阻断项：缺少"
                         f"{'与'.join(missing)}，已降级为提示）")
        downgraded += 1
    if not downgraded:
        return 0
    result.evidence_downgraded = downgraded
    result.summary = (f"{result.summary}（{downgraded} 条阻断项缺少验收标准/证据，"
                      "已降级为提示）").strip()
    important = [i for i in result.issues
                 if i.severity in ("blocker", "major") and not i.pre_existing
                 and getattr(i, "verified", True)]
    if result.verdict == VERDICT_FAIL and not important:
        result.verdict = VERDICT_PASS
        result.summary = ("审查通过：原阻断项缺少验收标准/证据，已降级为提示；"
                          "完整证据见 review.json").strip()
    return downgraded


def apply_prior_decisions(result: ReviewResult,
                          prior_issues: list[dict] | None,
                          disputes: list[dict] | None) -> tuple[int, int]:
    """应用人工裁决与执行 Agent 申诉（跨轮）。

    - 上一轮已被人工驳回/撤回的问题（按 file+line+severity 指纹）不再阻断；
    - 本轮审查重新列出被申诉的问题时，必须填写 `rebuttal` 说明为何申诉不成立；
      没有 rebuttal 的重复项降级为提示；
    - 过滤后若不再有重要问题，fail 转 pass 并标记 overrode_prior。
    返回 (dropped, downgraded)。
    """
    prior = [p for p in (prior_issues or []) if isinstance(p, dict)]
    rejected_fp = {str(p.get("fingerprint") or "") for p in prior
                   if str(p.get("disposition") or "") in ("rejected", "withdrawn")}
    rejected_fp.discard("")
    by_id = {str(p.get("issue_id") or ""): p for p in prior
             if str(p.get("issue_id") or "")}
    disputed_fp: set[str] = set()
    for dispute in disputes or []:
        if not isinstance(dispute, dict):
            continue
        prev = by_id.get(str(dispute.get("issue_id") or ""))
        if prev is not None and prev.get("fingerprint"):
            disputed_fp.add(str(prev["fingerprint"]))
    dropped = downgraded = 0
    kept: list[ReviewIssue] = []
    for issue in result.issues:
        fp = issue_fingerprint(issue)
        if fp in rejected_fp:
            dropped += 1
            continue
        if fp in disputed_fp and not issue.rebuttal.strip():
            issue.severity = "minor"
            issue.message = (f"{issue.message}（该问题上一轮已被执行 Agent 申诉，"
                             "本轮未说明申诉为何不成立，已降级为提示）")
            downgraded += 1
        kept.append(issue)
    result.issues = kept
    if not dropped and not downgraded:
        return 0, 0
    notes = []
    if dropped:
        notes.append(f"{dropped} 条已被人工驳回/撤回")
    if downgraded:
        notes.append(f"{downgraded} 条重复申诉未提供 rebuttal")
    result.summary = (f"{result.summary}（{'；'.join(notes)}，不再阻断）").strip()
    important = [i for i in result.issues
                 if i.severity in ("blocker", "major") and not i.pre_existing
                 and getattr(i, "verified", True)]
    if result.verdict == VERDICT_FAIL and not important:
        result.verdict = VERDICT_PASS
        result.overrode_prior = True
        result.summary = ("审查通过：原阻断问题已被人工驳回/申诉撤回，"
                          "不再阻断；完整记录见 review.json").strip()
    return dropped, downgraded


def cap_review_issues(result: ReviewResult,
                      limit: int = MAX_REVIEW_ISSUES) -> ReviewResult:
    """限制保留到任务正文/返工输入的问题条数与文本长度（保留量调优）。

    - 每条 message 截断到固定长度（完整文本仍可由台账工件追溯）；
    - 超过 limit 时按严重度优先保留（blocker → major → minor），同级保持
      原顺序，并在 summary 中明确「另有 N 条未列出」；
    - 纯文本兜底 issues_raw 同样截断并标注。

    本函数只影响展示与后续返工输入，不改变 verdict；必须在
    enforce_structured_verdict 之后调用，避免截断影响「通过但仍有重要问题」
    的确定性守卫。
    """
    for issue in result.issues:
        if len(issue.message) > MAX_ISSUE_MESSAGE_CHARS:
            issue.message = (issue.message[:MAX_ISSUE_MESSAGE_CHARS].rstrip()
                             + "…（本条已截断）")
    if limit > 0 and len(result.issues) > limit:
        indexed = list(enumerate(result.issues))
        indexed.sort(key=lambda pair: (_SEVERITY_ORDER.get(pair[1].severity, 3),
                                       pair[0]))
        kept = sorted(indexed[:limit], key=lambda pair: pair[0])
        omitted = len(result.issues) - limit
        result.issues = [issue for _idx, issue in kept]
        result.summary = (f"{result.summary} "
                          f"（仅保留 {limit} 条问题：按严重度优先，另有 {omitted} 条"
                          "未列出；判定与计数按完整问题集计算）").strip()
    if result.issues_raw and len(result.issues_raw) > MAX_ISSUES_RAW_CHARS:
        result.issues_raw = (
            result.issues_raw[:MAX_ISSUES_RAW_CHARS].rstrip()
            + "\n…（审查说明过长，已截断）")
    return result


def verify_repro_issues(result: ReviewResult, *, work_root: Path,
                        allowed_commands: list[str] | None,
                        extra_env: dict[str, str] | None,
                        sandbox=None, stop_event=None,
                        run_recorder=None, timeout: int = 120) -> int:
    """复跑审查问题声明的复现命令，核验“测试确实失败”。

    只允许命令白名单内、且 classify_verification 归类为 test/build/lint/
    typecheck 的 argv；经现有 run_command 执行（Runner/沙箱/超时同任务）。
    退出码 0 → 未复现，问题降级为 minor；非 0 → 复现成功，记录退出码；
    超时/被拒绝/无法解析 → 标记 repro_verified=None，保留原严重度。
    返回实际复跑条数。
    """
    from orcsy.tools.cmd import classify_verification, tool_run_command

    checked = 0
    for issue in result.issues:
        if (issue.severity not in ("blocker", "major") or issue.pre_existing
                or not issue.repro_command):
            continue
        if not classify_verification(issue.repro_command):
            issue.repro_detail = "复现命令不是测试/构建/静态检查类，未自动复跑"
            continue
        ctx = ToolContext(
            root=work_root, allowed_commands=allowed_commands,
            enabled_tools=frozenset({"run_command"}), stop_event=stop_event,
            extra_env=extra_env, sandbox=sandbox)
        try:
            out = tool_run_command(
                ctx, {"command": issue.repro_command,
                      "timeout_seconds": max(1, min(int(timeout), 600))})
        except TaskStopped:
            raise
        except Exception as e:  # noqa: BLE001 — 复跑失败不阻断审查结论
            issue.repro_verified = None
            issue.repro_detail = f"复跑异常：{e}"
            out = ""
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001 — 收尾旁路
                pass
        checked += 1
        hit = re.match(r"^退出码 (-?\d+)", out or "")
        if not hit:
            issue.repro_verified = None
            issue.repro_detail = ("复跑未得到退出码（超时/被拒绝/执行异常）："
                                  + (out or "")[:300])
        elif int(hit.group(1)) == 0:
            issue.repro_verified = False
            issue.severity = "minor"
            issue.message = (f"{issue.message}（系统复跑该复现命令退出码 0，"
                             "未能复现，已降级为提示）")
        else:
            issue.repro_verified = True
            issue.repro_detail = f"复跑退出码 {hit.group(1)}"
            if issue.evidence:
                issue.evidence = f"{issue.evidence}；复跑退出码 {hit.group(1)}"
            else:
                issue.evidence = f"复跑退出码 {hit.group(1)}"
        if run_recorder is not None:
            try:
                run_recorder.event(
                    "review_repro", issue_id=issue.issue_id,
                    verified=issue.repro_verified,
                    detail=issue.repro_detail[:200])
            except Exception:  # noqa: BLE001 — 台账旁路
                pass
    if checked and result.verdict == VERDICT_FAIL:
        important = [i for i in result.issues
                     if i.severity in ("blocker", "major") and not i.pre_existing
                     and getattr(i, "verified", True)]
        if not important:
            result.verdict = VERDICT_PASS
            result.summary = ("审查通过：原阻断问题的复现命令未能复现，"
                              "已降级为提示").strip()
    return checked


def disputes_from_task_body(description: str) -> list[dict]:
    """从任务正文「## 审查申诉」节提取 issue_id（补审路径没有 TaskResult 申诉）。"""
    text = str(description or "")
    idx = text.find("\n## 审查申诉")
    if idx >= 0:
        idx += 1
    elif text.startswith("## 审查申诉"):
        idx = 0
    else:
        return []
    section = text[idx:]
    nxt = re.search(r"\n## ", section[1:])
    if nxt:
        section = section[:nxt.start() + 1]
    ids = re.findall(r"issue_id\s*[:：]\s*([A-Za-z0-9_-]{4,40})", section)
    return [{"issue_id": x} for x in dict.fromkeys(ids)]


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
                security_summary: str = "",
                sandbox=None, code_graph_cfg=None,
                code_graph_cache_dir: Path | None = None,
                max_issues: int = MAX_REVIEW_ISSUES,
                prior_issues: list[dict] | None = None,
                disputes: list[dict] | None = None,
                require_evidence: bool = True,
                verify_repro: bool = True,
                parent_activity_id: str = "",
                knowledge_refs: list[dict] | None = None) -> ReviewResult:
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
    activity = None
    try:
        from orcsy.activity import get_activity_registry
        activity = get_activity_registry().begin_agent(
            project=project.name,
            task_id=task.id,
            task_title=str(getattr(task, "title", "") or task.id),
            run_id=str(getattr(run_recorder, "run_id", "") or "") if run_recorder else "",
            agent_kind="review",
            role="review",
            agent_name="审查 Agent",
            model=str(getattr(review_llm, "model", "") or ""),
            parent_agent_id=parent_activity_id or None,
        )
    except Exception:  # noqa: BLE001 — 实时轨迹旁路
        activity = None
    controls = get_task_controls()
    # 执行器调用审查时外层已有本任务的停止信号：复用它而不要覆盖/提前注销，
    # 否则审查结束后的合并/落地窗口会脱离看门狗与「强制停止」控制。
    existing_stop = controls.event(project.name, task.id)
    owns_control = existing_stop is None
    stop_event = (existing_stop if existing_stop is not None
                  else controls.begin(project.name, task.id))
    try:
        system_prompt = build_review_system_prompt(
            project, work_root, guide_content,
            allow_test_commands=allow_test_commands,
            skill_bodies=skill_bodies or {},
            knowledge_refs=knowledge_refs or [])
        if run_recorder is not None:
            try:
                run_recorder.event("prompt_cache", **prompt_cache_info(system_prompt))
            except Exception:  # noqa: BLE001 — 台账旁路
                pass
        if not disputes:
            disputes = disputes_from_task_body(getattr(task, "description", ""))
        original_requirement = ""
        if getattr(task, "parent_id", ""):
            try:
                from orcsy.tasks.model import task_original_requirement
                original_requirement = task_original_requirement(task)
            except Exception:  # noqa: BLE001 — prompt injection 旁路，失败不影响审查
                original_requirement = ""
        task_prompt = build_review_prompt(
            task, agent_summary, agent_notes, diff_text,
            allow_test_commands=allow_test_commands,
            ci_summary=ci_summary, quality_summary=quality_summary,
            security_summary=security_summary, prior_issues=prior_issues,
            disputes=disputes, original_requirement=original_requirement)

        # 审查工具集：只读探索 + finish；allow_test_commands 时追加 run_command
        # （跑测试实测验证；受项目命令白名单与审批门约束，与任务 agent 同闸门）
        enabled = {"list_dir", "find_files", "read_file", "grep", "read_skill",
                   "read_knowledge", "finish"}
        if allow_test_commands:
            enabled.add("run_command")
        from orcsy.runtime.lsp import get_lsp_config
        if ((code_graph_cfg is not None and getattr(code_graph_cfg, "enabled", False))
                or getattr(get_lsp_config(), "enabled", False)):
            enabled.add("code_map")

        ctx = ToolContext(root=work_root,
                          allowed_commands=allowed_commands,
                          skills=skill_bodies or {},
                          knowledge_refs=knowledge_refs or [],
                          enabled_tools=frozenset(enabled),
                          approval_gate=approval_gate,
                          stop_event=stop_event,
                          extra_env=extra_env, sandbox=sandbox,
                          code_graph_cfg=code_graph_cfg,
                          code_graph_cache_dir=code_graph_cache_dir,
                          current_task=task,
                          run_recorder=run_recorder,
                          activity=activity)
        client = LLMClient(review_llm)
        if run_recorder is not None:
            # 审查的模型调用同样计入本 run 的事件流
            client.event_sink = run_recorder.event
        client.activity = activity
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
        result.issues = [ReviewIssue(
                             file=i["file"], severity=i["severity"],
                             message=i["message"], line=i.get("line"),
                             pre_existing=bool(i.get("pre_existing")),
                             criterion=str(i.get("criterion") or "")[:MAX_CRITERION_CHARS],
                             evidence=str(i.get("evidence") or "")[:MAX_EVIDENCE_CHARS],
                             repro_command=[str(x)[:MAX_REPRO_ARG_CHARS]
                                            for x in (i.get("repro_command") or [])
                                            if str(x).strip()][:MAX_REPRO_COMMAND_ARGS],
                             rebuttal=str(i.get("rebuttal") or "")[:MAX_EVIDENCE_CHARS])
                         for i in resp.issues]
        ensure_issue_ids(result.issues)
        # 结构化清单为空但模型给了文字说明：留作兜底展示
        if not result.issues and resp.notes:
            result.issues_raw = resp.notes

        if resp.action == "completed":
            result.verdict = VERDICT_PASS
        elif resp.action == "blocked":
            if not resp.summary:
                # 模型未给出结构化结论（finish 参数重试耗尽 / 强制收尾 / 协议异常）：
                # 属审查执行失败，按 error 保持待审自动补审，绝不误判为代码不通过触发返工。
                result.verdict = VERDICT_ERROR
                result.error = (
                    "审查模型未给出有效结论："
                    + (resp.notes or "未返回 finish 结论"))
            else:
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
        # 证据契约 → 人工裁决/申诉过滤 → 复现命令核验 → 最终守卫
        apply_evidence_policy(result, required=require_evidence)
        apply_prior_decisions(result, prior_issues, disputes)
        if verify_repro:
            verify_repro_issues(
                result, work_root=work_root,
                allowed_commands=allowed_commands, extra_env=extra_env,
                sandbox=sandbox, stop_event=stop_event,
                run_recorder=run_recorder)
        enforce_structured_verdict(result)
        cap_review_issues(result, max_issues)
    except LLMError as e:
        result.verdict = VERDICT_ERROR
        result.error = f"审查调用大模型失败：{e}"
    except TaskStopped:
        result.verdict = VERDICT_ERROR
        # 如实回报停止来源：看门狗兜底停止（状态漂移）不是用户点的停止，
        # 写成「用户在看板强制停止」会把排查方向带偏（2026-12-30 补审自旋）。
        src = controls.stop_source(project.name, task.id) if controls else ""
        result.error = ("审查已被强制停止" if not src
                        else f"审查已被{src}强制停止")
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
        if activity is not None:
            try:
                status = ("done" if result.verdict in ("pass", "fail")
                          else "error")
                activity.end(status=status,
                             summary=result.summary or result.error or result.verdict)
            except Exception:  # noqa: BLE001 — 实时轨迹旁路
                pass
        if owns_control:
            controls.end(project.name, task.id)
    log.info("任务 %s 审查结论：%s（%.1fs，%d 轮）%s",
             task.id, result.verdict, time.monotonic() - started, result.turns,
             result.summary[:80] if result.summary else result.error[:80])
    return result
