"""LLM 错误类型与公共日志器（从 orcsy/llm.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

from orcsy.runtime.logging_setup import get_logger

log = get_logger("llm")
class LLMError(RuntimeError):
    pass
class LLMResponseError(LLMError):
    """HTTP 成功但响应不可用（非 JSON / 结构异常 / 空内容），可原地重试。"""
class LLMTimeoutError(LLMError):
    """保留超时与重试信息，供调用场景提供准确的恢复指引。"""

    def __init__(self, message: str, timeout_seconds: int, attempts: int = 1) -> None:
        super().__init__(message)
        self.timeout_seconds = timeout_seconds
        self.attempts = attempts


__all__ = [
    "log",
    "LLMError",
    "LLMResponseError",
    "LLMTimeoutError",
]
