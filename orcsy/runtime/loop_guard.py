"""工具循环死循环护栏（纯逻辑，便于单测与复用）。

背景（2026-12-07/08 生产事故）
--------------------------------
模型用递增参数绕过「完全相同参数」检测：``browser_eval`` 反复
``router.push('/x?x=1')``、``?x=2`` …… 结果恒为 ``ok:/home``，实际跑了
1300+ 轮、1.7 亿输入 token。旧实现还有两个致命缺口：

1. 护栏警告被追加进工具结果之后才做「相同结果」比较，而警告里的次数
   （第 N 次）每轮递增，于是两个结果永远不相等——完全相同参数的循环只
   会被反复警告，永远不会熔断。
2. 完全相同参数只警告、不熔断；30 次相同结果的阈值又太高，打转期间仍
   在持续烧 token。

分层检测
--------
1. 连续完全相同参数（JSON 归一化，键序/空白无关；轮询/只读调用不打断）：
   ``repeat_warn`` 次警告，``repeat_stop`` 次熔断。
2. 连续相同结果（结果先归一化时间戳/耗时/UUID/临时路径）：``same_warn``
   次警告，``same_stop`` 次熔断。
3. 滑动窗口重复：最近 ``window_size`` 次非只读调用中同一结果出现
   ``window_warn`` 次警告、``window_stop`` 次熔断——抓 A/B 交替打转。
4. 无新信息：连续 ``stale_warn`` 轮既没有成功写文件、也没有拿到新结果时
   警告，``stale_stop`` 轮熔断——抓「换工具/换参数但信息量不变」的打转。
5. 复读：连续 ``content_warn`` 轮正文相同且无进展/新信息时警告，
   ``content_stop`` 轮熔断——抓模型反复输出同一段说明。

边界（刻意保留，避免误杀）
------------------------
- 只读工具（read_file/list_dir/find_files/grep/read_skill）的重复读取交给
  既有的「只读熔断」（同文件 >5 次拦截 + 连续只读预算），本模块不重复
  计数，也不把纯只读轮计入「无新信息」。
- 轮询类工具（browser_snapshot/browser_wait/browser_console/browser_network/
  dev_server_logs）豁免重复检测：等待条件/看日志天然会以相同参数反复调用；
  但连续 40 次提醒、60 次熔断，避免用「轮询」名义无限刷。
- 成功写文件/拆分任务会重置所有计数：TDD 的「改代码 → 跑测试 → 再改」是
  正常循环，不能因为测试输出相同就被判死循环。
- 不设整体轮数硬上限：``max_turns=-1`` 的合法长任务只要持续产生新信息或
  文件改动就不会被本模块收尾。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, deque
from dataclasses import dataclass
from typing import Any

# 只读工具：重复读取由 llm.run_task_loop 的只读熔断负责，本模块只记录
# 「是否产生新信息」，不对其做重复调用判定。
READ_ONLY_TOOLS = frozenset({
    "read_file", "list_dir", "find_files", "grep", "read_skill", "read_knowledge",
})

# 轮询类调试工具：等待条件/拉取新日志/查看快照天然会以相同参数反复调用。
POLLING_EXEMPT_TOOLS = frozenset({
    "browser_snapshot", "browser_wait", "browser_console",
    "browser_network", "dev_server_logs",
})

# 成功即代表「任务有实质推进」的工具：重置全部循环计数。
# run_command 不在此列——它常被用来扫描/构建，重置计数会让「读文件之间
# 穿插扫描命令」绕过只读熔断（实际事故）。记忆写入（update_architecture）
# 太廉价，同样不计入。
PROGRESS_TOOLS = frozenset({
    "write_file", "edit_file", "multi_edit", "delete_file", "move_file",
    "create_tasks",
})

_RESULT_LIMIT = 8000       # 归一化后参与比较的最大字符数（限制哈希成本）
_SEEN_RESULTS_LIMIT = 8000  # 「历史已见结果」集合上限，防止超长任务内存膨胀

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
# ISO/常见日期时间；单独日期也算（日志里的日期不构成新信息）
_DATETIME_RE = re.compile(
    r"\b(?:19|20)\d{2}[-/]\d{1,2}[-/]\d{1,2}"
    r"(?:[T ]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?\b")
_TIME_RE = re.compile(r"\b\d{1,2}:\d{2}:\d{2}(?:\.\d+)?\b")
_DURATION_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*"
    r"(?:ms|milliseconds?|s|secs?|seconds?|mins?|minutes?|h|hrs?|hours?"
    r"|毫秒|秒|分钟|小时)(?![A-Za-z])",
    re.IGNORECASE)
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_TMP_PATH_RE = re.compile(
    r"(?:[A-Za-z]:\\[^\s\"']*?\\Temp\\[^\s\"']*|/tmp/[^\s\"']*)",
    re.IGNORECASE)
_PID_RE = re.compile(r"\b(?:pid|process\s*id)\s*[=:]\s*\d+\b", re.IGNORECASE)
# 不归一化 git SHA / 长十六进制串：不同提交/构建的结果差异是有效信息，
# 抹掉会把「检查了 6 个不同版本」误判成重复观测。
_TOOL_BLOCK_RE = re.compile(r"<<TOOL_CALLS>>.*?<<END>>", re.DOTALL)
# 低信息量成功结果：点击/填写类工具常统一返回 ok/成功，不同动作看起来完全
# 相同。对这类结果放宽「连续相同」阈值（仍然有上限），避免误杀正常 UI 操作。
_GENERIC_RESULT_RE = re.compile(
    r"^(?:ok|okay|true|success|done|finished|undefined|null|none|0|"
    r"成功|完成|操作成功|已点击|已填写|已提交|保存成功|删除成功|"
    r"clicked|filled|submitted)[.!。！]?$",
    re.IGNORECASE)
# run_command 常被用来轮询服务是否就绪（curl 健康检查/等待端口），同一失败
# 输出连续出现属于正常等待；给它更高阈值，但仍会在 10~12 次内收口。
_REPEAT_WARN_OVERRIDE = {"run_command": 6}
_REPEAT_STOP_OVERRIDE = {"run_command": 12}
_SAME_RESULT_WARN_OVERRIDE = {"run_command": 5}
_SAME_RESULT_STOP_OVERRIDE = {"run_command": 10}


def normalize_result(text: str) -> str:
    """归一化工具结果：剥 ANSI、时间/耗时/UUID/临时路径/PID/长十六进制串。

    只用于「两次结果是否等价」的判定，不改变展示给模型/用户的原文。
    """
    if not text:
        return ""
    s = _ANSI_RE.sub("", str(text))
    s = _UUID_RE.sub("<uuid>", s)
    s = _DATETIME_RE.sub("<datetime>", s)
    s = _TIME_RE.sub("<time>", s)
    s = _DURATION_RE.sub("<duration>", s)
    s = _TMP_PATH_RE.sub("<tmp>", s)
    s = _PID_RE.sub("<pid>", s)
    s = s[:_RESULT_LIMIT]
    return re.sub(r"\s+", " ", s).strip()


def result_digest(text: str) -> str:
    """工具结果指纹（归一化后哈希）。"""
    normalized = normalize_result(text)
    return hashlib.sha256(normalized.encode("utf-8", "replace")).hexdigest()


def canonical_args(args_json: Any) -> str:
    """参数归一化：JSON 键序/空白不同也视为同一调用。"""
    if isinstance(args_json, (dict, list)):
        obj = args_json
    else:
        raw = str(args_json or "").strip()
        try:
            obj = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return raw
    try:
        return json.dumps(obj, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"))
    except (TypeError, ValueError):
        return str(args_json or "").strip()


def normalize_content(text: str) -> str:
    """归一化模型正文（去掉文本协议的工具块），用于复读检测。"""
    if not text:
        return ""
    s = _TOOL_BLOCK_RE.sub("", str(text))
    return re.sub(r"\s+", " ", s).strip()


@dataclass(frozen=True)
class LoopGuardLimits:
    repeat_warn: int = 3
    repeat_stop: int = 8
    same_result_warn: int = 3
    same_result_stop: int = 6
    window_size: int = 10
    window_repeat_warn: int = 4
    # 10 次窗口内同一结果出现 5 次：严格 A/B 交替在第 9 次调用即命中。
    # 不能再高——A/B 交替时单个结果在窗口内的上限只有 5。
    window_repeat_stop: int = 5
    stale_warn: int = 10
    stale_stop: int = 16
    content_warn: int = 3
    content_stop: int = 6
    content_min_chars: int = 40
    # 纯轮询调用（截图/等待/日志）不参与重复结果判定，但不能无限刷：
    # 连续 40 次提醒、60 次熔断；正常等待应使用 browser_wait 而不是狂刷快照。
    polling_warn: int = 40
    polling_stop: int = 60


@dataclass
class LoopVerdict:
    """一次工具调用/一轮结束后的护栏结论。"""

    level: int = 0            # 0=无 1=警告 2=熔断
    message: str = ""         # level=1 时追加给模型的提醒
    stop_reason: str = ""     # level=2 时写入 forced_reason

    @property
    def should_stop(self) -> bool:
        return self.level >= 2


class LoopGuard:
    """有状态的分层死循环检测器：一个任务一个实例。"""

    def __init__(self, limits: LoopGuardLimits | None = None) -> None:
        self.limits = limits or LoopGuardLimits()
        # 「完全相同参数」按连续计数：任何非轮询/只读调用都会打断 streak。
        # 旧实现用 Counter 累计整个 run（只在写文件时清空），会把 QA 多轮
        # 回归里分散的「登录点击」判成连续 8 次死循环（2026-12-08 生产误判）。
        self.repeat_key: tuple[str, str] | None = None
        self.repeat_streak = 0
        self.same_key: tuple[str, str] | None = None
        self.same_streak = 0
        self.window: deque[tuple[str, str]] = deque(maxlen=self.limits.window_size)
        self.polling_streak = 0
        self.seen_results: set[str] = set()
        self.stale_turns = 0
        self.content_streak = 0
        self.last_content = ""
        # 单轮状态（begin_turn/observe_tool/end_turn 之间）
        self._turn_has_nonread = False
        self._turn_new_info = False

    # ---- 生命周期 -------------------------------------------------
    def begin_turn(self) -> None:
        self._turn_has_nonread = False
        self._turn_new_info = False

    def _reset_after_progress(self) -> None:
        self.repeat_key = None
        self.repeat_streak = 0
        self.same_key = None
        self.same_streak = 0
        self.window.clear()
        self.polling_streak = 0
        self.stale_turns = 0
        self.content_streak = 0
        self.last_content = ""

    def _remember(self, digest: str) -> bool:
        """记录结果指纹；返回是否是本任务首次见到（= 有新信息）。"""
        if digest in self.seen_results:
            return False
        if len(self.seen_results) >= _SEEN_RESULTS_LIMIT:
            # 超长任务：清空重来。老结果早已消费完，误判风险远小于内存膨胀。
            self.seen_results.clear()
        self.seen_results.add(digest)
        return True

    # ---- 工具调用级 -----------------------------------------------
    def observe_tool(self, tool: str, args_json: Any, result: str,
                     ok: bool = True) -> LoopVerdict:
        """登记一次已执行的工具调用，返回是否需要警告/熔断。"""
        digest = result_digest(result)
        if self._remember(digest):
            self._turn_new_info = True

        if tool == "finish":
            return LoopVerdict()
        if tool in POLLING_EXEMPT_TOOLS:
            self.polling_streak += 1
            if self.polling_streak == self.limits.polling_warn:
                return LoopVerdict(
                    level=1,
                    message=(
                        f"WARNING Loop Guard: {self.polling_streak} consecutive polling tool calls"
                        " (snapshot/wait/logs). If waiting for a condition, use browser_wait instead;"
                        f" reaching {self.limits.polling_stop} polling calls will force termination."
                    ),
                )
            if self.polling_streak >= self.limits.polling_stop:
                return LoopVerdict(
                    level=2,
                    stop_reason=(
                        f"polling loop detected: {self.polling_streak} consecutive"
                        " screenshot/wait/log tool calls"
                    ),
                )
            return LoopVerdict()

        # 任何非轮询工具都打断「连续轮询」计数。
        self.polling_streak = 0

        if tool in PROGRESS_TOOLS and ok:
            self._reset_after_progress()
            return LoopVerdict()

        if tool in READ_ONLY_TOOLS:
            # 重复读取交给只读熔断；纯只读轮也不计入无新信息。
            return LoopVerdict()

        self._turn_has_nonread = True
        canon = canonical_args(args_json)
        key = (tool, canon)
        if key == self.repeat_key:
            self.repeat_streak += 1
        else:
            self.repeat_key = key
            self.repeat_streak = 1
        repeats = self.repeat_streak
        repeat_warn_at = max(self.limits.repeat_warn,
                             _REPEAT_WARN_OVERRIDE.get(tool, 0))
        repeat_stop_at = max(self.limits.repeat_stop,
                             _REPEAT_STOP_OVERRIDE.get(tool, 0))
        if repeats == repeat_warn_at:
            return LoopVerdict(
                level=1,
                message=(
                    f"WARNING Loop Guard: {tool} has used identical arguments {repeats} times in a row."
                    " Repeating will not produce new information; change strategy now (change tool/args, write files"
                    f" to make progress, or finish). Reaching {repeat_stop_at} will force termination."
                ),
            )
        if repeats >= repeat_stop_at:
            return LoopVerdict(
                level=2,
                stop_reason=(
                    f"repeated tool-call loop detected: {tool} ran {repeats} times in a row"
                    " with identical arguments"
                ),
            )

        # 连续相同结果（参数可能每次都变）
        generic = bool(_GENERIC_RESULT_RE.match(normalize_result(result)))
        same_warn_at = (self.limits.same_result_warn + 3 if generic
                        else self.limits.same_result_warn)
        same_stop_at = (self.limits.same_result_stop * 2 if generic
                        else self.limits.same_result_stop)
        same_warn_at = max(same_warn_at, _SAME_RESULT_WARN_OVERRIDE.get(tool, 0))
        same_stop_at = max(same_stop_at, _SAME_RESULT_STOP_OVERRIDE.get(tool, 0))
        result_key = (tool, digest)
        if result_key == self.same_key:
            self.same_streak += 1
        else:
            self.same_key = result_key
            self.same_streak = 1
        if self.same_streak == same_warn_at:
            return LoopVerdict(
                level=1,
                message=(
                    f"WARNING Loop Guard: {tool} returned the same result {self.same_streak} times in a row"
                    " (arguments changed but observation did not). This path is likely futile; stop repeating the"
                    f" same check and change strategy; {same_stop_at} in a row will force termination."
                ),
            )
        if self.same_streak >= same_stop_at:
            return LoopVerdict(
                level=2,
                stop_reason=(
                    f"repeated tool-result loop detected: {tool} returned the same result"
                    f" {self.same_streak} times in a row"
                ),
            )

        # 滑动窗口：抓 A/B 交替或穿插其他调用造成的重复。
        # 低信息量结果（ok/成功）不参与窗口判定：点击不同元素都回 ok，
        # 不能据此认定交替打转；它们只受上面的放宽连续阈值约束。
        if generic:
            return LoopVerdict()
        self.window.append((tool, digest))
        digest_counts = Counter(d for _t, d in self.window)
        # 至少两种结果且每种都出现 ≥2 次才算交替：首次调用附带的信任声明/
        # 一次性提示会造成「一个独特结果 + 一串相同结果」，那是连续重复，
        # 交给 same_streak，不在这里重复报「交替」。
        alternating = (len(digest_counts) >= 2
                       and min(digest_counts.values()) >= 2)
        occurrences = digest_counts[digest]
        if alternating and occurrences == self.limits.window_repeat_warn:
            return LoopVerdict(
                level=1,
                message=(
                    f"WARNING Loop Guard: among the last {len(self.window)} tool calls, the same result"
                    f" appeared {occurrences} times (even interleaved with other calls). Make progress, split, or"
                    f" finish; reaching {self.limits.window_repeat_stop} will force termination."
                ),
            )
        if alternating and occurrences >= self.limits.window_repeat_stop:
            return LoopVerdict(
                level=2,
                stop_reason=(
                    "alternating repeat loop detected: among the last "
                    f"{len(self.window)} tool calls the same result appeared {occurrences} times"
                ),
            )
        return LoopVerdict()

    # ---- 轮次级 ---------------------------------------------------
    def end_turn(self, assistant_text: str, progressed: bool = False) -> LoopVerdict:
        """一轮工具处理结束后登记：无新信息计数 + 正文复读检测。"""
        if progressed:
            self._reset_after_progress()
            return LoopVerdict()

        # 纯只读/轮询轮：交给只读熔断/轮询豁免，不参与无新信息与复读判定。
        if not self._turn_has_nonread and not self._turn_new_info:
            return LoopVerdict()

        if self._turn_new_info:
            self.stale_turns = 0
            self.content_streak = 0
            self.last_content = ""
            return LoopVerdict()

        self.stale_turns += 1
        if self.stale_turns == self.limits.stale_warn:
            return LoopVerdict(
                level=1,
                message=(
                    f"WARNING Loop Guard: for {self.stale_turns} consecutive turns there were no file changes"
                    " and no new tool results. Repeating will not advance the task; change approach now, or"
                    f" finish(blocked) explaining the block. Reaching {self.limits.stale_stop} turns will force termination."
                ),
            )
        if self.stale_turns >= self.limits.stale_stop:
            return LoopVerdict(
                level=2,
                stop_reason=(
                    f"no-progress loop detected: {self.stale_turns} consecutive turns without file changes"
                    " or new tool results"
                ),
            )

        content = normalize_content(assistant_text)
        if len(content) < self.limits.content_min_chars:
            self.content_streak = 0
            self.last_content = ""
            return LoopVerdict()
        if content == self.last_content:
            self.content_streak += 1
        else:
            self.content_streak = 1
            self.last_content = content
        if self.content_streak == self.limits.content_warn:
            return LoopVerdict(
                level=1,
                message=(
                    f"WARNING Loop Guard: you output the same explanation {self.content_streak} turns in a row"
                    " without advancing the task. Do not restate the plan; take a different action or finish"
                    f"(blocked); reaching {self.limits.content_stop} turns will force termination."
                ),
            )
        if self.content_streak >= self.limits.content_stop:
            return LoopVerdict(
                level=2,
                stop_reason=(
                    f"repetition loop detected: {self.content_streak} consecutive turns with the same"
                    " explanation and no task progress"
                ),
            )
        return LoopVerdict()
