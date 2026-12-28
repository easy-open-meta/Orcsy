"""LLMClient 核心循环 mixin：消息历史、工具循环与上下文裁剪（从 orcsy/llm.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

from typing import Any

from orcsy.config import LLMConfig
from orcsy.llm.client_activity import LLMActivityMixin
from orcsy.llm.client_context import LLMContextMixin
from orcsy.llm.client_loop import LLMLoopMixin
from orcsy.llm.client_messages import LLMMessageMixin
from orcsy.llm.transport import _LLM_MAX_ATTEMPTS, _LLM_RETRY_BACKOFF, LLMTransportMixin
from orcsy.security.masking import MaskingSession
from orcsy.tools import FinishSignal as FinishSignal
from orcsy.tools import TaskStopped as TaskStopped
from orcsy.tools import ToolContext as ToolContext
from orcsy.tools import dispatch_tool as dispatch_tool
from orcsy.tools import tool_definitions_openai as tool_definitions_openai


class LLMClient(LLMActivityMixin, LLMMessageMixin, LLMLoopMixin, LLMContextMixin, LLMTransportMixin):
    """同一任务的对话客户端：维护完整消息历史（含工具调用轮次）。"""

    def __init__(self, cfg: LLMConfig) -> None:
        self.cfg = cfg
        self.messages: list[dict] = []
        # 每轮响应的 usage 累计（两种协议字段不同，这里统一收敛）
        self.usage = {"turns": 0, "prompt_tokens": 0, "completion_tokens": 0,
                      "cached_tokens": 0, "cache_write_tokens": 0}
        # 启用的工具名集合（run_task_loop 从 ToolContext 取）；None = 全量下发
        self._enabled_tools: frozenset[str] | None = None
        # 强制停止信号（run_task_loop 从 ToolContext 取）：HTTP 请求在子线程
        # 执行、主线程 0.2s 轮询它——不超时（timeout_seconds=-1）时挂起的
        # 请求也能被看板「强制停止」秒级打断
        self._stop_event: object | None = None
        # 瞬时故障重试参数（测试可覆盖以退避归零加速）；模型页可配置
        # retry_count（重试次数，不含首次）与 retry_cooldown_seconds（最短冷却）
        try:
            retry_count = int(getattr(self.cfg, "retry_count", _LLM_MAX_ATTEMPTS - 1))
        except (TypeError, ValueError):
            retry_count = _LLM_MAX_ATTEMPTS - 1
        self.retry_attempts = max(1, min(20, retry_count + 1))
        try:
            self.retry_cooldown = max(0, min(3600, int(
                getattr(self.cfg, "retry_cooldown_seconds", 0) or 0)))
        except (TypeError, ValueError):
            self.retry_cooldown = 0
        self.retry_backoff: tuple[float, ...] = _LLM_RETRY_BACKOFF
        # 是否接受全局「不超时安全上限」覆盖：长任务客户端默认接受；
        # 一次性生成（commit message 等）显式关闭，保留 -1 = 永不超时语义。
        self.apply_runtime_timeout = True
        # 数据脱敏会话（任务级）：出站 payload 掩除敏感信息，模型写回占位符
        # 时还原原文；映射仅存内存，任务循环结束即清除（masking.configure
        # 关闭总开关时 mask_payload 内部零开销透传）
        self._masking = MaskingSession()
        # 运行台账事件出口（V1-R1）：executor 注入 RunRecorder.event 的适配
        # 函数；None = 未启用台账。台账是旁路，异常一律吞掉，不影响任务。
        self.event_sink: Any = None
        # 预算硬闸：executor/review 注入 BudgetTracker；None = 不限制
        self.budget: Any = None
        # 实时行动轨迹句柄（OBS-04）：executor/review/subagent 注入；None = 不记录
        self.activity: Any = None

