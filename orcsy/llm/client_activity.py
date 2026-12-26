"""LLMClient 活动轨迹与用量累计 mixin。"""

from __future__ import annotations

from orcsy.llm.runtime import log


class LLMActivityMixin:
    """LLMClient 拆分方法集。"""

    def _act_start(self, *, action: str, tool: str = "", target: str = "",
                   phase: str = "", turn: int | None = None) -> str:
        act = getattr(self, "activity", None)
        if act is None:
            return ""
        try:
            return str(act.start(action=action, tool=tool, target=target,
                                 phase=phase, turn=turn) or "")
        except Exception:  # noqa: BLE001 — 活动轨迹旁路
            return ""

    def _act_finish(self, activity_id: str | None, *, ok: bool = True,
                    summary: str = "", status: str = "",
                    turn: int | None = None,
                    metrics: dict | None = None) -> None:
        act = getattr(self, "activity", None)
        if act is None:
            return
        try:
            act.finish(activity_id, ok=ok, summary=summary, status=status,
                       turn=turn, metrics=metrics)
        except Exception:  # noqa: BLE001 — 活动轨迹旁路
            pass

    @staticmethod
    def _usage_metrics(*, duration_ms: int, prompt_tokens: int,
                       completion_tokens: int, cached_tokens: int = 0,
                       cache_write_tokens: int = 0) -> dict | None:
        try:
            from orcsy.activity import build_model_metrics
            return build_model_metrics(
                duration_ms=duration_ms,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cached_tokens=cached_tokens,
                cache_write_tokens=cache_write_tokens,
            )
        except Exception:  # noqa: BLE001 — 指标旁路
            return None

    def _act_tool_start(self, name: str, args_json: str, turn: int) -> str:
        try:
            from orcsy.activity import describe_activity
            action, tool, target, phase = describe_activity(name, args_json)
        except Exception:  # noqa: BLE001
            action, tool, target, phase = "call_tool", str(name or ""), "", "working"
        return self._act_start(action=action, tool=tool, target=target,
                               phase=phase, turn=turn)

    def _emit(self, kind: str, **data) -> None:
        sink = getattr(self, "event_sink", None)
        if sink is None:
            return
        try:
            sink(kind, **data)
        except Exception:  # noqa: BLE001 — 留痕失败绝不能打断模型调用
            log.warning("运行台账事件写入失败（忽略）：%s", kind, exc_info=True)

    def _acc_usage(self, data: dict, provider: str) -> None:
        def _int(value: object) -> int:
            try:
                return int(value or 0)
            except (TypeError, ValueError):
                return 0
        u = data.get("usage") if isinstance(data, dict) else None
        if not isinstance(u, dict):
            u = {}
        if provider == "anthropic":
            pt = _int(u.get("input_tokens"))
            ct = _int(u.get("output_tokens"))
            cached = _int(u.get("cache_read_input_tokens"))
            cache_write = _int(u.get("cache_creation_input_tokens"))
        else:
            pt = _int(u.get("prompt_tokens"))
            ct = _int(u.get("completion_tokens"))
            details = u.get("prompt_tokens_details") or {}
            if not isinstance(details, dict):
                details = {}
            cached = _int(details.get("cached_tokens")
                          or u.get("prompt_cache_hit_tokens"))
            cache_write = _int(u.get("cache_creation_input_tokens"))
        self.usage["turns"] += 1
        self.usage["prompt_tokens"] += pt
        self.usage["completion_tokens"] += ct
        self.usage["cached_tokens"] += cached
        self.usage["cache_write_tokens"] += cache_write
        self._emit("model_call", model=self.cfg.model, prompt_tokens=pt,
                   completion_tokens=ct, turn=self.usage["turns"],
                   cached_tokens=cached, cache_write_tokens=cache_write)
        if self.budget is not None:
            # 超限在这里抛 BudgetExceeded：executor 收敛为 blocked + 预算原因
            self.budget.record(self.cfg.model, pt, ct, cached)
