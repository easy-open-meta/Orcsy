"""LLMClient 主工具循环 mixin。"""

from __future__ import annotations

import json
import time
from collections import Counter

from orcsy.llm.endpoints import DEFAULT_MAX_TURNS
from orcsy.llm.messages import (
    _clip_thinking,
)
from orcsy.llm.protocol import (
    _FINISH_MAX_ATTEMPTS,
    _NO_TOOL_FORCE_TURNS,
    _RESPONSE_RETRY_LIMIT,
    AgentResponse,
    _finish_retry_message,
    finish_validation_error,
)
from orcsy.llm.runtime import LLMError, LLMResponseError, log
from orcsy.runtime.loop_guard import PROGRESS_TOOLS, LoopGuard
from orcsy.security.trust import strip_leading_notices
from orcsy.tools import FinishSignal, TaskStopped, ToolContext


class LLMLoopMixin:
    """LLMClient 拆分方法集。"""

    def _step_llm(self, use_tools: bool):
        """单轮模型调用：HTTP 200 但响应非 JSON / 结构异常 / 空内容时原地重试。

        这类失败常见于网络波动/中转截断，无工具副作用；先重试有限次，
        仍失败才按 LLMError 上抛由执行器 blocked。HTTP 层错误的重试仍由
        _post 负责，避免两层叠加放大尝试次数。
        """
        attempts = _RESPONSE_RETRY_LIMIT + 1
        last_error: LLMResponseError | None = None
        for attempt in range(1, attempts + 1):
            try:
                if self.cfg.provider == "anthropic":
                    return self._step_anthropic(use_tools)
                return self._step_openai(use_tools)
            except LLMResponseError as e:
                last_error = e
                if attempt >= attempts:
                    break
                stop = getattr(self, "_stop_event", None)
                if stop is not None and stop.is_set():
                    raise TaskStopped() from None
                backoff = tuple(getattr(self, "retry_backoff", ()) or ())
                delay = float(backoff[min(attempt - 1, len(backoff) - 1)]
                              if backoff else 2.0)
                log.warning("模型返回异常（第 %d/%d 次尝试）：%s；%.0f 秒后重试",
                            attempt, attempts, e, delay)
                self._sleep_stop_aware(delay, stop)
        if last_error is None:  # pragma: no cover — 循环至少执行一次
            raise LLMError("模型调用失败")
        raise last_error

    def run_task_loop(self, task_prompt: str, ctx: ToolContext,
                      max_turns: int = DEFAULT_MAX_TURNS,
                      on_progress=None) -> AgentResponse:
        """执行一个任务的完整工具循环，返回结构化结论。

        on_progress(line) 在每次工具调用后触发（finish 除外），供执行器把
        进度落盘到任务文件——进程被强杀时进度不丢。
        """
        try:
            return self._run_task_loop(task_prompt, ctx, max_turns, on_progress)
        except TaskStopped:
            act = getattr(self, "activity", None)
            if act is not None:
                try:
                    act.finish(None, ok=False, status="stopped",
                               summary="任务已停止")
                except Exception:  # noqa: BLE001 — 活动轨迹旁路
                    pass
            raise
        finally:
            # 数据脱敏映射处理完即清除：任务结束（含异常/停止/熔断）不留任何
            # 原文↔占位符对应关系在内存
            self._masking.clear()

    def _run_task_loop(self, task_prompt: str, ctx: ToolContext,
                       max_turns: int = DEFAULT_MAX_TURNS,
                       on_progress=None) -> AgentResponse:
        import orcsy.llm.client as _client_mod

        self.messages.append(self._user(task_prompt))
        # 工具开关：schema 按启用集过滤下发（dispatch_tool 里还有兜底拦截）
        self._enabled_tools = ctx.enabled_tools
        self.dispatched_tools = []   # 本任务实际派发过的工具名（完成声明校验取证）
        # 停止信号传到 HTTP 层：请求挂起期间「强制停止」也能生效
        self._stop_event = ctx.stop_event
        use_tools = True

        turn = 0
        # max_turns <= 0（如 -1）= 不设轮数上限：只有 finish / 停止信号 /
        # 具体防死循环护栏（同文件重读、连续只读、连续无工具）能结束循环。
        # 绝不额外加「整体轮数硬上限」——用户显式写 -1 就是要不限轮数，
        # 长任务的 QA 全流程 E2E 合理需要数百轮，硬墙会误杀正常推进。
        unlimited = max_turns is None or max_turns <= 0
        no_tool_turns = 0        # 连续未调用工具的轮数（连续过多升级强制收尾）
        invalid_finish_attempts = 0  # finish 参数不完整的累计次数（先重试补齐）
        file_read_counts: Counter[str] = Counter()         # path -> 累计读取次数（防死循环）
        consecutive_read_turns = 0                         # 连续只读/扫描未产生文件改动的次数
        read_warning_sent = False                          # 本轮连续只读是否已发过警告
        has_edit_progress = False                          # 本任务是否已产生过文件改动
        read_guard_tripped = False                         # 只读预算耗尽后进入「落盘检查点」
        read_guard_violations = 0                          # 检查点内仍尝试只读的次数
        read_guard_notice_pending = False                  # 需要在本轮工具结果后追加检查点提示
        # 分层死循环护栏：相同参数/相同结果/滑动窗口/无新信息/复读。
        # 关键：用「原始工具结果」做指纹——护栏警告在指纹计算之后才追加，
        # 避免旧实现里「第 N 次」警告让相同结果永远不相等的问题。
        loop_guard = LoopGuard()
        # 落盘检查点内仍继续只读/扫描的容忍次数：超过后强制收尾，防止
        # 模型对「禁止读取」指令完全无视导致新一轮无限扫描。
        _READ_GUARD_MAX_VIOLATIONS = 5
        # 文档/分析类任务天然需要更多只读调研（如 90+ 页面 CRUD 矩阵），
        # 用更高的阈值避免正常文档任务被代码任务的 20 次阈值误杀；
        # 最终仍会强制收尾，只是给模型更充分的收集与落盘空间。
        #
        # 代码任务在「首次落盘前」也需要一轮真实的代码勘察（读控制器 / DTO /
        # 既有测试写法后才动手），20 次连读会把这类正常开工误判成死循环
        #（实际案例：backend 补齐 CRUD 测试，勘察 20 个不同文件即被熔断）。
        # 因此采用两段阈值：首次写文件前给 30/60 的勘察预算；一旦产生过
        # 文件改动，说明已进入实施阶段，恢复 10/20 的严格阈值——中途反复
        # 只读打转仍会被快速熔断。
        #
        # 达到熔断阈值不再立刻杀任务：先进入「落盘检查点」，禁止继续读取并
        # 要求模型立即写文件 / 拆分 / finish；连续无视仍会强制收尾。
        task_obj = getattr(ctx, "current_task", None)
        task_labels = {str(x).strip().lower()
                       for x in (getattr(task_obj, "labels", None) or [])}
        doc_task = bool(task_labels & {"docs", "doc", "documentation",
                                       "analysis", "research", "design"})

        def _read_thresholds() -> tuple[int, int]:
            if doc_task or not has_edit_progress:
                return 30, 60
            return 10, 20

        forced_reason = ""       # 非空 = 因卡住/轮数耗尽强制收尾（而非 finish）

        while unlimited or turn < max_turns:
            turn += 1
            # 强制停止（看板置位）：在模型请求之前先看一眼，避免多跑一轮
            if ctx.stop_event is not None and ctx.stop_event.is_set():
                raise TaskStopped()
            _pt0 = int(self.usage.get("prompt_tokens") or 0)
            _ct0 = int(self.usage.get("completion_tokens") or 0)
            _c0 = int(self.usage.get("cached_tokens") or 0)
            _cw0 = int(self.usage.get("cache_write_tokens") or 0)
            _model_t0 = time.monotonic()
            _model_act = self._act_start(
                action="call_model",
                target=f"{self.cfg.model or 'model'} · 第 {turn} 轮",
                phase="waiting", turn=turn)
            try:
                assistant_msg, tool_calls, reasoning = self._step_llm(use_tools)
            except TaskStopped:
                self._act_finish(_model_act, ok=False, status="stopped",
                                 summary="任务已停止", turn=turn)
                raise
            except Exception:
                self._act_finish(_model_act, ok=False, summary="模型调用失败",
                                 turn=turn)
                raise
            _pt = int(self.usage.get("prompt_tokens") or 0) - _pt0
            _ct = int(self.usage.get("completion_tokens") or 0) - _ct0
            _c = int(self.usage.get("cached_tokens") or 0) - _c0
            _cw = int(self.usage.get("cache_write_tokens") or 0) - _cw0
            _metrics = self._usage_metrics(
                duration_ms=int((time.monotonic() - _model_t0) * 1000),
                prompt_tokens=_pt, completion_tokens=_ct,
                cached_tokens=_c, cache_write_tokens=_cw)
            self._act_finish(_model_act, ok=True,
                             summary=f"输入 {_pt} / 输出 {_ct} tokens",
                             turn=turn, metrics=_metrics)
            self.messages.append(assistant_msg)
            # 模型返回了思考内容（DeepSeek-R1/GLM 等的 reasoning_content，
            # Anthropic 的 thinking 块）时写入运行日志，看板可展开查看；
            # 思考内容不回传给服务（多数协议禁止），只本地留档
            if reasoning:
                log.info("💭 模型思考（第 %d 轮）：\n%s", turn, _clip_thinking(reasoning))
            # 全过程留档（④ 回放增强）：正文/思考/计划调用进运行台账
            self._emit("chat", turn=turn,
                       content=_clip_thinking(assistant_msg.get("content") or ""),
                       reasoning=_clip_thinking(reasoning),
                       tool_calls=[{"name": n, "args": (a or "")[:300]}
                                   for _, n, a in tool_calls])
            loop_guard.begin_turn()
            turn_progressed = False
            processed_call_ids: set[str] = set()

            if not tool_calls:
                # 模型直接输出文字而非调用工具：提醒其走 finish 协议；
                # 连续多轮提醒仍不调工具视为卡住，升级强制收尾（防无限循环）
                no_tool_turns += 1
                said = (assistant_msg.get("content") or "").strip()[:200]
                log.debug("第 %d 轮模型未调用工具，输出：%s", turn, said)
                if no_tool_turns >= _NO_TOOL_FORCE_TURNS:
                    forced_reason = (f"no tool calls for {no_tool_turns} consecutive turns"
                                     " (agent appears stuck)")
                    break
                if self.cfg.tool_protocol == "text":
                    self.messages.append(self._user(
                        "No tool-call marker block was output in the previous turn. Call the finish tool to conclude, "
                        "using this format at the end of your reply body: <<TOOL_CALLS>>\\n"
                        '[{"tool": "finish", "args": {"action": "completed|blocked", "summary": "..."}}]\\n'
                        "<<END>>. The marker block MUST appear in the reply body (not only in thinking)."
                    ))
                else:
                    self.messages.append(self._user(
                        "Call the finish tool to conclude the task (action/summary fields). Do not reply with plain text."
                    ))
                continue

            no_tool_turns = 0

            for call in tool_calls:
                # 同一轮多个工具调用之间也检查：停止请求一个工具周期内即生效
                if ctx.stop_event is not None and ctx.stop_event.is_set():
                    raise TaskStopped()
                call_id, name, args_json = call
                processed_call_ids.add(call_id)
                self.dispatched_tools.append(name)
                log.info("工具调用 [%d] %s %s", turn, name,
                         (args_json or "")[:120].replace("\n", " "))
                if name == "finish":
                    # finish 不还原：结论（summary/notes）会写进任务文件落盘，
                    # 占位符保持脱敏形态正是需求效果（密钥不落盘）
                    _finish_act = self._act_tool_start("finish", args_json, turn)
                    payload = self._parse_finish_args(args_json)
                    reason = finish_validation_error(payload)
                    if reason:
                        invalid_finish_attempts += 1
                        log.warning(
                            "finish 参数不完整（第 %d/%d 次）：%s；要求模型补齐并重试",
                            invalid_finish_attempts, _FINISH_MAX_ATTEMPTS, reason)
                        rec = getattr(ctx, "run_recorder", None)
                        if rec is not None:
                            try:
                                rec.tool_event("finish", ok=False, ms=0,
                                               preview=f"finish incomplete: {reason}")
                            except Exception:  # noqa: BLE001 — 台账旁路
                                pass
                        if invalid_finish_attempts >= _FINISH_MAX_ATTEMPTS:
                            self._act_finish(_finish_act, ok=False,
                                             summary=f"finish 参数不完整：{reason}",
                                             turn=turn)
                            raise FinishSignal(payload)
                        correction = _finish_retry_message(reason, payload)
                        self.messages.append(self._tool_result(call_id, correction))
                        self._emit("tool_result", name="finish", ok=False,
                                   result=_clip_thinking(correction))
                        if on_progress is not None:
                            try:
                                on_progress(
                                    f"finish 参数不完整（{reason}），已要求模型补齐并重试"
                                    f"（第 {invalid_finish_attempts + 1}/{_FINISH_MAX_ATTEMPTS} 次尝试）")
                            except Exception:  # noqa: BLE001
                                pass
                        self._act_finish(_finish_act, ok=False,
                                         summary=f"finish 参数不完整：{reason}",
                                         turn=turn)
                        continue
                    rec = getattr(ctx, "run_recorder", None)
                    if rec is not None:
                        try:
                            rec.tool_event("finish", ok=True, ms=0, preview="finish")
                        except Exception:  # noqa: BLE001 — 台账旁路
                            pass
                    self._act_finish(_finish_act, ok=True,
                                     summary=f"提交结果：{payload.get('action') or 'finish'}",
                                     turn=turn)
                    raise FinishSignal(payload)
                # 写回还原（返回侧闭环）：模型把占位符当真实值引用时（复制密钥、
                # 整文件回写等），dispatch 前还原原文——还原在参数日志之后，
                # 日志里只有占位符形态不泄露
                args_json = self._masking.restore(args_json)
                _tool_act = self._act_tool_start(name, args_json, turn)
                if on_progress is not None:
                    try:
                        on_progress(f"第{turn}轮 · {name} · "
                                    f"{(args_json or '')[:60].strip()}".replace("\n", " "))
                    except Exception:  # noqa: BLE001 进度回调失败不影响执行
                        pass

                # 先统一算只读/写标记与连读计数（护栏 1、2 共用）。
                # 关键：护栏 1 的拦截分支不能 continue 跳过计数——否则「永远
                # 重读同一文件」的模型连读轮数永远停在拦截前的值，护栏 2 的
                # 熔断阈值再也达不到，`-1` 不限轮数时就会无限空转。
                produces_code = bool(getattr(ctx, "produces_code", True))
                is_read_op = name in ("read_file", "list_dir", "find_files", "grep",
                                      "read_skill", "read_knowledge")
                # 只有真正产生文件改动的工具才重置「只读死循环」计数。
                # run_command 不算写操作：它常被用来跑扫描/测试/构建，若重置计数，
                # 模型只要在 read_file 之间穿插扫描命令就能无限绕过熔断（实际事故）。
                # 记忆写入太廉价，计入会变成绕过只读熔断的通道（run_command 同类教训）
                is_edit_op = name in ("write_file", "edit_file", "multi_edit",
                                      "delete_file", "move_file", "update_architecture")
                if is_edit_op:
                    has_edit_progress = True
                    consecutive_read_turns = 0
                    read_warning_sent = False
                    read_guard_tripped = False
                    read_guard_violations = 0
                elif is_read_op:
                    consecutive_read_turns += 1

                # 防死循环 1：同一文件重复读取硬拦截（超过 5 次直接拒绝，迫使模型基于已知上下文开工）
                intercepted: str | None = None
                # 落盘检查点：只读预算耗尽后继续 read/list/find/grep/read_skill
                # 一律拦截，给模型一次「不再收集、立即输出」的纠偏机会；若仍
                # 无视，连续超过容忍次数后强制收尾。
                if produces_code and read_guard_tripped and is_read_op:
                    read_guard_violations += 1
                    intercepted = (
                        f"Error: read/scan budget exhausted ({consecutive_read_turns} consecutive"
                        " read/scan calls with no file changes). Read access is paused; this call was not executed."
                        " Act immediately on what you have collected: call write_file / edit_file to implement"
                        " completed parts, or create_tasks to split remaining work, or finish(action=blocked)"
                        " to report remaining work. More than "
                        f"{_READ_GUARD_MAX_VIOLATIONS} further read/scan calls will force termination."
                    )
                    log.warning(
                        "只读检查点拦截 [%d] %s（第 %d 次违规）",
                        turn, name, read_guard_violations)
                if intercepted is None and name == "read_file":
                    p_target = ""
                    try:
                        p_args = json.loads(args_json) if isinstance(args_json, str) else (args_json or {})
                        p_target = str(p_args.get("path") or "").strip()
                    except Exception:
                        pass
                    if p_target:
                        file_read_counts[p_target] += 1
                        if file_read_counts[p_target] > 5:
                            intercepted = (
                                f"Error: file {p_target} has already been read {file_read_counts[p_target] - 1} times in this task."
                                " This duplicate read was blocked. You already know the file content; stop reading and act:"
                                " call edit_file / write_file to implement code, or call finish with your result."
                            )
                            log.warning("拦截重复读取文件 [%s]（第 %d 次）", p_target, file_read_counts[p_target])

                tool_t0 = time.monotonic()
                if intercepted is not None:
                    # 被拦截的重读同样计作一次只读轮（已在上面计入），这里只回
                    # 错误结果给模型；tool_call/tool_result 配对保持完整
                    log.debug("工具结果 [%d] %s（拦截）：%s", turn, name, intercepted[:120])
                    self.messages.append(self._tool_result(call_id, intercepted))
                    rec = getattr(ctx, "run_recorder", None)
                    if rec is not None:
                        try:
                            rec.tool_event(name, ok=False,
                                           ms=int((time.monotonic() - tool_t0) * 1000),
                                           preview=(args_json or "")[:120],
                                           intercepted=True)
                        except Exception:  # noqa: BLE001 — 台账旁路
                            pass
                    self._act_finish(_tool_act, ok=False,
                                     summary="调用被只读/重复读取护栏拦截",
                                     status="intercepted", turn=turn)
                else:
                    result = _client_mod.dispatch_tool(ctx, name, args_json)
                    tool_ok = not result.startswith(("错误", "Error"))
                    tool_ms = int((time.monotonic() - tool_t0) * 1000)
                    try:
                        _summary_line = ""
                        for _line in str(result or "").splitlines():
                            if _line.strip():
                                _summary_line = _line.strip()
                                break
                        self._act_finish(_tool_act, ok=tool_ok,
                                         summary=_summary_line[:120], turn=turn)
                    except Exception:  # noqa: BLE001 — 活动轨迹旁路
                        pass
                    rec = getattr(ctx, "run_recorder", None)
                    if rec is not None:
                        try:
                            rec.tool_event(name, ok=tool_ok, ms=tool_ms,
                                           preview=(args_json or "")[:120])
                            if name == "run_command":
                                cmd_args = json.loads(args_json) if isinstance(args_json, str) else (args_json or {})
                                cmd_val = ((cmd_args or {}).get("command")
                                           or (cmd_args or {}).get("cmd") or "")
                                if isinstance(cmd_val, list):
                                    cmd_val = " ".join(str(x) for x in cmd_val)
                                rec.record_command_output(str(cmd_val), result)
                        except Exception:  # noqa: BLE001 — 台账旁路
                            pass

                    # 分层死循环护栏：用原始结果做指纹（在追加任何护栏/
                    # 只读提醒文案之前），相同参数/相同结果/窗口重复/
                    # 无新信息/复读由 LoopGuard 统一判定。警告只发一次，
                    # 不污染结果指纹。
                    guard_verdict = loop_guard.observe_tool(
                        name, args_json, strip_leading_notices(result),
                        ok=tool_ok)
                    if guard_verdict.message:
                        result += "\n\n" + guard_verdict.message
                        log.warning("循环护栏 [%d] %s：%s", turn, name,
                                    guard_verdict.message.splitlines()[0][:160])
                    if guard_verdict.should_stop:
                        forced_reason = guard_verdict.stop_reason
                    if tool_ok and name in PROGRESS_TOOLS:
                        turn_progressed = True

                    read_warn_at, _read_break_at = _read_thresholds()
                    if produces_code and consecutive_read_turns >= read_warn_at \
                            and not read_warning_sent:
                        read_warning_sent = True
                        result += (
                            f"\n\nWARNING: you have made {consecutive_read_turns} consecutive read/scan tool calls"
                            " with no file changes. The collected information is sufficient to proceed."
                            " If this is a docs/analysis task, create the target file and write incrementally now;"
                            " if the task is too large, split it with create_tasks, or call finish(action=blocked)"
                            " to report remaining work.")

                    # 日志预览剥掉固定安全声明（模型收到的原文不变），
                    # 否则 200 字符预览被声明占满、看不到真正结果
                    log.debug("工具结果 [%d] %s：%s", turn, name,
                              strip_leading_notices(result)[:200].replace("\n", " "))
                    self.messages.append(self._tool_result(call_id, result))
                    self._emit("tool_result", name=name, ok=not result.startswith(("错误", "Error")),
                               result=_clip_thinking(result))

                # 防死循环 2：代码生产类角色连续只读/扫描未产生文件改动
                # （含被拦截的重读）累计达上限 → 进入「落盘检查点」，而不是
                # 立即杀任务。检查点内继续只读会被硬拦截；连续无视超过容忍
                # 次数才强制收尾。首次落盘前放宽到勘察阈值；一旦写过文件，
                # 恢复严格阈值。
                _read_warn_at, read_break_at = _read_thresholds()
                if produces_code and consecutive_read_turns >= read_break_at:
                    if not read_guard_tripped:
                        read_guard_tripped = True
                        read_guard_notice_pending = True
                    if read_guard_violations >= _READ_GUARD_MAX_VIOLATIONS:
                        forced_reason = (
                            f"read-only loop detected: {consecutive_read_turns} consecutive"
                            " read/scan tool calls with no file changes, and continued reading"
                            f" {read_guard_violations} times inside the write checkpoint; forcing termination")
                        break
                if forced_reason:
                    # 循环护栏已判定熔断：不再执行本轮剩余工具调用
                    break

            # 循环护栏可能在多工具轮中途 break：给未执行的 tool_call 补一条
            # 结果，保证 assistant(tool_calls) / tool 消息严格配对，否则收尾轮
            # 请求会因协议不完整被厂商 400 拒绝。
            if forced_reason:
                for pending_id, _pn, _pa in tool_calls:
                    if pending_id not in processed_call_ids:
                        self.messages.append(self._tool_result(
                            pending_id,
                            "Error: loop guard determined this turn is spinning; remaining tool calls were not executed."))

            # 轮次级护栏：无新信息计数 + 正文复读检测。整轮工具处理完再判，
            # 避免把「一轮内多次调用」误当成多轮打转。
            if not forced_reason:
                turn_verdict = loop_guard.end_turn(
                    assistant_msg.get("content") or "", turn_progressed)
                if turn_verdict.message:
                    self.messages.append(self._user(turn_verdict.message))
                    log.warning("循环护栏 [%d] 轮级：%s", turn,
                                turn_verdict.message.splitlines()[0][:160])
                if turn_verdict.should_stop:
                    forced_reason = turn_verdict.stop_reason

            # 检查点提示放在本轮全部工具结果之后，避免插在 assistant/tool
            # 消息中间破坏协议顺序。
            if read_guard_notice_pending and not forced_reason:
                read_guard_notice_pending = False
                self.messages.append(self._user(
                    f"Read/scan budget exhausted ({_read_thresholds()[1]} consecutive"
                    " read/scan calls with no file changes). From the next turn you may NOT call"
                    " read_file / list_dir / find_files / grep / read_skill / read_knowledge;"
                    " act now with write_file / edit_file,"
                    " or create_tasks to split remaining work, or call finish(action=blocked) to report remaining"
                    f" work. More than {_READ_GUARD_MAX_VIOLATIONS} further read/scan calls will force termination."
                ))

            if forced_reason:
                break

            self._trim_context()

        # 强制收尾：轮数耗尽（仅有限轮数模式），或命中具体防死循环护栏
        forced_reason = forced_reason or f"maximum work turns {max_turns} reached"
        log.warning("%s，要求强制收尾", forced_reason)
        if ctx.stop_event is not None and ctx.stop_event.is_set():
            raise TaskStopped()
        if on_progress is not None:
            try:
                on_progress(f"{forced_reason}，要求强制收尾")
            except Exception:  # noqa: BLE001
                pass
        self.messages.append(self._user(
            f"{forced_reason}. Call the finish tool immediately: describe completion for finished parts;"
            " for unfinished parts use action=blocked and explain remaining work in notes."
        ))
        # 收尾轮同样允许补齐 finish 参数后重试（受总次数上限约束），
        # 不因一次被截断/漏字段的 finish 直接 blocked。
        last_incomplete: dict | None = None
        for _closing_turn in range(_FINISH_MAX_ATTEMPTS):
            _cpt0 = int(self.usage.get("prompt_tokens") or 0)
            _cct0 = int(self.usage.get("completion_tokens") or 0)
            _cc0 = int(self.usage.get("cached_tokens") or 0)
            _ccw0 = int(self.usage.get("cache_write_tokens") or 0)
            _close_t0 = time.monotonic()
            _close_act = self._act_start(
                action="call_model",
                target=f"{self.cfg.model or 'model'} · 收尾轮",
                phase="finishing", turn=turn)
            try:
                assistant_msg, tool_calls, reasoning = self._step_llm(True)
            except LLMError:
                self._act_finish(_close_act, ok=False, summary="收尾模型调用失败",
                                 turn=turn)
                break
            except TaskStopped:
                self._act_finish(_close_act, ok=False, status="stopped",
                                 summary="任务已停止", turn=turn)
                raise
            except Exception:
                self._act_finish(_close_act, ok=False, summary="收尾模型调用失败",
                                 turn=turn)
                raise
            _cpt = int(self.usage.get("prompt_tokens") or 0) - _cpt0
            _cct = int(self.usage.get("completion_tokens") or 0) - _cct0
            _cc = int(self.usage.get("cached_tokens") or 0) - _cc0
            _ccw = int(self.usage.get("cache_write_tokens") or 0) - _ccw0
            _close_metrics = self._usage_metrics(
                duration_ms=int((time.monotonic() - _close_t0) * 1000),
                prompt_tokens=_cpt, completion_tokens=_cct,
                cached_tokens=_cc, cache_write_tokens=_ccw)
            self._act_finish(_close_act, ok=True, summary="收尾模型响应",
                             turn=turn, metrics=_close_metrics)
            if reasoning:
                log.info("💭 模型思考（收尾轮）：\n%s", _clip_thinking(reasoning))
            self.messages.append(assistant_msg)
            if not tool_calls:
                break
            saw_incomplete_finish = False
            for _call_id, name, args_json in tool_calls:
                if name != "finish":
                    continue
                _close_finish_act = self._act_tool_start("finish", args_json, turn)
                payload = self._parse_finish_args(args_json)
                reason = finish_validation_error(payload)
                if reason:
                    saw_incomplete_finish = True
                    invalid_finish_attempts += 1
                    last_incomplete = payload
                    log.warning(
                        "收尾轮 finish 参数不完整（第 %d/%d 次）：%s；要求模型补齐并重试",
                        invalid_finish_attempts, _FINISH_MAX_ATTEMPTS, reason)
                    rec = getattr(ctx, "run_recorder", None)
                    if rec is not None:
                        try:
                            rec.tool_event("finish", ok=False, ms=0,
                                           preview=f"finish incomplete: {reason}")
                        except Exception:  # noqa: BLE001
                            pass
                    if invalid_finish_attempts >= _FINISH_MAX_ATTEMPTS:
                        self._act_finish(_close_finish_act, ok=False,
                                         summary=f"finish 参数不完整：{reason}",
                                         turn=turn)
                        return self._finish_response(payload)
                    self._act_finish(_close_finish_act, ok=False,
                                     summary=f"finish 参数不完整：{reason}",
                                     turn=turn)
                    continue
                rec = getattr(ctx, "run_recorder", None)
                if rec is not None:
                    try:
                        rec.tool_event("finish", ok=True, ms=0, preview="finish")
                    except Exception:  # noqa: BLE001
                        pass
                self._act_finish(_close_finish_act, ok=True,
                                 summary=f"提交结果：{payload.get('action') or 'finish'}",
                                 turn=turn)
                return self._finish_response(payload)
            if not saw_incomplete_finish:
                # 模型没有调用 finish（或只调用了其它工具）：保持旧语义，
                # 不再额外消耗收尾轮次，直接按强制终止兜底。
                break
            if invalid_finish_attempts >= _FINISH_MAX_ATTEMPTS:
                return self._finish_response(last_incomplete or {})
            # 收尾 round 的 finish 参数不完整：给所有 tool_call 补齐结果，再试一轮
            for call_id, name, args_json in tool_calls:
                if name == "finish":
                    payload = self._parse_finish_args(args_json)
                    reason = (finish_validation_error(payload)
                              or "finish was incomplete")
                    content = _finish_retry_message(reason, payload)
                else:
                    content = ("Error: forced closing phase; only a valid finish call "
                               "is accepted now -- do not call other tools.")
                self.messages.append(self._tool_result(call_id, content))
            self.messages.append(self._user(
                "Forced closing: call the finish tool now with a valid action and a "
                "non-empty summary."))
        return AgentResponse(
            action="blocked", summary="", files_changed=[],
            commit_message="",
            notes=(f"forced termination ({forced_reason}): the model did not give a finish conclusion in the final turn;"
                   " check task size and split/re-enqueue if needed"))
