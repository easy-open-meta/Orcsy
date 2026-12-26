"""LLM 传输层 mixin：协议载荷、HTTP 重试/超时（从 orcsy/llm.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

import orcsy.security.masking as masking
from orcsy import USER_AGENT
from orcsy.llm.endpoints import _anthropic_base, _auth_headers
from orcsy.llm.messages import _SUMMARY_MAX_TOKENS
from orcsy.llm.protocol import parse_finish_args
from orcsy.llm.runtime import LLMError, LLMResponseError, LLMTimeoutError, log
from orcsy.runtime.budget import BudgetExceeded
from orcsy.runtime.concurrency import get_budget
from orcsy.runtime.model_tiers import anthropic_thinking_budget
from orcsy.security.egress import EgressDenied
from orcsy.security.egress import check as egress_check
from orcsy.tools import TaskStopped, tool_definitions_anthropic, tool_definitions_openai

# ---- 瞬时故障有界重试：单次超时/网关抖动不应判死整个任务 ----
# 实测（2026-11-03）：后端任务单请求 timed out 一次即整任务 blocked，
# 只能等下一调度周期重跑。对可重试错误自动退避重试，最终失败才抛 LLMError。
# 可重试的 HTTP 状态：408/429/5xx/Cloudflare 网关抖动（520-524）/Anthropic 529 overloaded
_RETRYABLE_STATUS = frozenset({
    408, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524, 529,
})
# 真·配额限流（其它 5xx 是网关抖动，不该收缩并发预算）
_RATE_LIMIT_STATUS = frozenset({429, 529})
_LLM_MAX_ATTEMPTS = 6            # 首次 + 5 次重试
# 每次重试前的退避秒数（总窗口 ~89s）。实测（2026-12-03）：WinError 10054
# 连接被远端重置属阵发抖动（本机代理/网关抖动常持续 30~60s），旧档位
# 4 次尝试 2+4+8=14s 窗口不够——跑了 19 轮的任务在最后一轮被判死 blocked。
# 传输类错误与可重试 HTTP 状态共用此档位；429 仍尊重厂商 Retry-After。
_LLM_RETRY_BACKOFF = (2, 4, 8, 15, 30, 30)
# 厂商建议等待时长的响应头：Retry-After（秒或 HTTP 日期）优先；部分 OpenAI
# 兼容网关与 Anthropic 用 *-reset-* 给「距配额重置还有多久」（形如 6m0s）
_RETRY_HINT_HEADERS = (
    "retry-after",
    "x-ratelimit-reset-requests",
    "anthropic-ratelimit-requests-reset",
    "x-ratelimit-reset-tokens",
)
# 厂商建议值上限：超过就不等了（4 次重试的窗口内等一小时等于挂死）
_RETRY_HINT_CAP_SECONDS = 120.0
_DURATION_RE = re.compile(r"([\d.]+)\s*(ms|s|m|h)", re.IGNORECASE)
# 「不超时」客户端的运行期安全上限：全局 timeout 改为正数后即时生效，
# 避免已在执行的任务继续以 timeout=None 无限挂起（配置保存后下一次请求即生效）。
_RUNTIME_UNLIMITED_TIMEOUT: int | None = None
def configure_runtime_timeout(seconds: int) -> None:
    global _RUNTIME_UNLIMITED_TIMEOUT
    try:
        value = int(seconds)
    except (TypeError, ValueError):
        value = -1
    _RUNTIME_UNLIMITED_TIMEOUT = value if value > 0 else None
def _parse_wait_value(raw: str) -> float | None:
    """解析一个等待时长值：纯秒数 / HTTP 日期 / 1s·100ms·6m0s 时长串。"""
    text = raw.strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        pass
    try:  # Retry-After 也可以是一个 HTTP 日期
        dt = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        dt = None
    if dt is not None:
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return max(0.0, (dt - datetime.now(UTC)).total_seconds())
    total = 0.0
    matched = False
    for num, unit in _DURATION_RE.findall(text):
        total += float(num) * {"ms": 0.001, "s": 1.0,
                               "m": 60.0, "h": 3600.0}[unit.lower()]
        matched = True
    return total if matched else None
def _parse_server_delay(resp) -> float | None:
    """从响应头取厂商建议的等待秒数；拿不到返回 None。

    不是所有厂商都给：OpenAI 兼容网关常见 ``x-ratelimit-reset-requests``，
    Anthropic 用 ``anthropic-ratelimit-requests-reset``（+``retry-after``），
    Gemini / DeepSeek 多数只回 429 不带窗口——那种情况交给 AIMD 自己收敛。
    """
    headers = getattr(resp, "headers", None)
    if not headers:
        return None
    for name in _RETRY_HINT_HEADERS:
        raw = headers.get(name)
        if not raw:
            continue
        value = _parse_wait_value(str(raw))
        if value is not None:
            return min(_RETRY_HINT_CAP_SECONDS, max(0.5, value))
    return None


class LLMTransportMixin:
    """LLMClient 传输层 mixin：协议载荷、HTTP 尝试、重试/超时与延迟解析。"""

    @staticmethod
    def _parse_finish_args(args_json: str | dict) -> dict:
        return parse_finish_args(args_json)

    def _request_summary(self, prompt: str) -> str:
        """单轮无工具摘要请求；失败返回空串由调用方降级，预算/停止异常照常上抛。"""
        provider = self.cfg.provider
        if provider == "anthropic":
            url = _anthropic_base(self.cfg.base_url) + "/messages"
            headers = _auth_headers("anthropic", self.cfg.api_key)
        else:
            url = self.cfg.base_url.rstrip("/") + "/chat/completions"
            headers = _auth_headers("openai", self.cfg.api_key)
        payload = {
            "model": self.cfg.model,
            "max_tokens": _SUMMARY_MAX_TOKENS,
            "temperature": 0.2,
            "messages": [{"role": "user", "content": prompt}],
        }
        try:
            data = self._post(url, payload, headers)
        except (TaskStopped, BudgetExceeded):
            raise
        except Exception as e:  # noqa: BLE001 — 摘要失败必须降级，不能打断任务
            log.warning("上下文摘要请求失败，改用降级摘要：%s", e)
            return ""
        self._acc_usage(data, provider)
        if provider == "anthropic":
            reply = "".join(b.get("text", "") for b in data.get("content") or []
                            if isinstance(b, dict) and b.get("type") == "text")
        else:
            try:
                msg = data["choices"][0]["message"] or {}
            except (KeyError, IndexError, TypeError):
                return ""
            reply = str(msg.get("content") or "").strip()
            if not reply:
                # 推理模型的正文可能为空，思考内容里常带结论
                reply = str(msg.get("reasoning_content") or "").strip()
        return reply.strip()

    def _payload_openai(self, use_tools: bool) -> dict:
        payload: dict = {
            "model": self.cfg.model,
            "messages": self.messages,
            "temperature": self.cfg.temperature,
            "max_tokens": self.cfg.max_tokens,
        }
        if self.cfg.enable_thinking:
            # 开关打开时才带上思考参数：Qwen/通义系认 enable_thinking，
            # GLM 系认 thinking 对象；严格校验未知字段的服务（如 OpenAI 官方）
            # 对不支持思考的模型请勿开此开关
            payload["enable_thinking"] = True
            payload["thinking"] = {"type": "enabled"}
        tier = str(getattr(self.cfg, "reasoning_effort", "") or "").strip().lower()
        if tier:
            # 仅在模型列表明确回报档位并保存配置后才会出现该值；不同厂商
            # 的线协议由 provider 决定，OpenAI 兼容面统一发 reasoning_effort。
            payload["reasoning_effort"] = tier
        if use_tools and self.cfg.tool_protocol != "text":
            payload["tools"] = tool_definitions_openai(self._enabled_tools)
        # 扩展请求体最后合并：用户配置的兼容开关（如 tool_choice/enable_thinking）
        # 有意覆盖上面生成的默认字段
        if self.cfg.extra_body:
            payload.update(self.cfg.extra_body)
        if self.cfg.tool_protocol == "text":
            # 文本协议：请求不带 tools，部分服务对「有 tool_choice 无 tools」
            # 直接 400，这里兜底剥掉
            payload.pop("tool_choice", None)
            payload.pop("tools", None)
        return payload

    def _step_openai(self, use_tools: bool) -> tuple[dict, list[tuple[str, str, str]], str]:
        text_mode = self.cfg.tool_protocol == "text"
        if text_mode:
            # 文本协议指令要在请求发出前注入 system（幂等：按标记判重）
            self._ensure_text_protocol()
        data = self._post(
            self.cfg.base_url.rstrip("/") + "/chat/completions",
            self._payload_openai(use_tools),
            _auth_headers("openai", self.cfg.api_key),
        )
        self._acc_usage(data, "openai")
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as e:
            raise LLMResponseError(
                f"OpenAI 响应结构异常：{json.dumps(data, ensure_ascii=False)[:500]}") from e
        if not isinstance(msg, dict):
            raise LLMResponseError(
                f"OpenAI 响应结构异常：message 不是对象：{json.dumps(data, ensure_ascii=False)[:500]}")
        raw_content = msg.get("content")
        if raw_content is None:
            content = ""
        elif isinstance(raw_content, str):
            content = raw_content
        elif isinstance(raw_content, list):
            # 部分兼容网关返回分片文本数组，拼接为纯文本避免整轮崩掉
            parts = []
            for part in raw_content:
                if isinstance(part, dict):
                    if part.get("type") in (None, "text", "output_text"):
                        parts.append(str(part.get("text") or part.get("content") or ""))
                elif isinstance(part, str):
                    parts.append(part)
            content = "".join(parts)
        else:
            raise LLMResponseError(
                f"OpenAI 响应结构异常：content 类型非法（{type(raw_content).__name__}）")
        # 推理模型的思考内容：DeepSeek/GLM 等走 reasoning_content，个别服务叫 reasoning
        reasoning = str(msg.get("reasoning_content") or msg.get("reasoning") or "").strip()
        if text_mode:
            # 文本协议：指令块从正文解析（think 先剥离，见 _parse_text_tool_calls）
            raw_had_text = bool(content.strip())
            content, tool_calls = self._parse_text_tool_calls(content)
            if not content and not tool_calls:
                if raw_had_text or reasoning:
                    # 思考-only 轮（推理烧满 max_tokens 被截断，think 未闭合被
                    # 整段剥离）：返回空轮走「未调用工具」nudge 恢复，不整任务
                    # 硬失败——实测模型下一轮即可直接给出结论/调用
                    return {"role": "assistant", "content": None}, [], reasoning
                raise LLMResponseError("大模型返回了空内容")
            assistant_dict: dict = {"role": "assistant", "content": content or None}
            return assistant_dict, tool_calls, reasoning
        tool_calls = []
        raw_tool_calls = msg.get("tool_calls") or []
        if not isinstance(raw_tool_calls, list):
            raise LLMResponseError("OpenAI 响应结构异常：tool_calls 不是数组")
        for tc in raw_tool_calls:
            if not isinstance(tc, dict):
                raise LLMResponseError("OpenAI 响应结构异常：tool_calls 含非对象条目")
            fn = tc.get("function") or {}
            if not isinstance(fn, dict):
                raise LLMResponseError("OpenAI 响应结构异常：tool_calls.function 不是对象")
            args_val = fn.get("arguments")
            if args_val is None:
                args_val = "{}"
            elif not isinstance(args_val, str):
                args_val = json.dumps(args_val, ensure_ascii=False)
            tool_calls.append((str(tc.get("id") or f"call_{len(tool_calls)}"),
                               str(fn.get("name") or ""), args_val))
        if not content and not tool_calls and not reasoning:
            raise LLMResponseError("大模型返回了空内容")
        assistant_dict = {"role": "assistant", "content": content or None}
        if tool_calls:
            assistant_dict["tool_calls"] = [
                {
                    "id": cid,
                    "type": "function",
                    "function": {"name": name, "arguments": args},
                }
                for cid, name, args in tool_calls
            ]
        return assistant_dict, tool_calls, reasoning

    def _payload_anthropic(self, use_tools: bool) -> dict:
        system_parts = [m["content"] for m in self.messages if m["role"] == "system"]
        rest = [m for m in self.messages if m["role"] != "system"]
        # OpenAI 形态的历史转 Anthropic 形态
        converted: list[dict] = []
        for m in rest:
            if m["role"] == "user":
                converted.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                blocks = []
                if m.get("content"):
                    blocks.append({"type": "text", "text": m["content"]})
                for tc in m.get("tool_calls") or []:
                    fn = tc["function"]
                    try:
                        args = json.loads(fn["arguments"])
                    except (json.JSONDecodeError, TypeError):
                        args = {}
                    blocks.append({"type": "tool_use", "id": tc["id"],
                                   "name": fn["name"], "input": args})
                if blocks:
                    converted.append({"role": "assistant", "content": blocks})
            elif m["role"] == "tool":
                converted.append({
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": m["tool_call_id"],
                                 "content": m["content"]}],
                })
        payload: dict = {
            "model": self.cfg.model,
            "system": "\n\n".join(system_parts),
            "messages": converted,
            "max_tokens": self.cfg.max_tokens,
            "temperature": self.cfg.temperature,
        }
        tier = str(getattr(self.cfg, "reasoning_effort", "") or "").strip().lower()
        if self.cfg.enable_thinking and tier not in ("none", "off", "disabled"):
            # extended thinking 必须显式开启，模型才会返回 thinking 块；
            # 官方约束：budget_tokens ≥ 1024 且 < max_tokens，temperature 固定 1
            # （直接省略 temperature，API 默认即为 1）。档位映射为预算比例：
            # low 25% / medium（或缺省）50% / high 75% / xhigh 85% / max 90%
            if self.cfg.max_tokens < 2048:
                raise LLMError("开启模型思考需要 max_tokens ≥ 2048（思考预留至少 1024）")
            payload["thinking"] = {
                "type": "enabled",
                "budget_tokens": anthropic_thinking_budget(
                    self.cfg.max_tokens,
                    getattr(self.cfg, "reasoning_effort", "")),
            }
            del payload["temperature"]
        if use_tools:
            payload["tools"] = tool_definitions_anthropic(self._enabled_tools)
        return payload

    def _step_anthropic(self, use_tools: bool) -> tuple[dict, list[tuple[str, str, str]], str]:
        data = self._post(
            _anthropic_base(self.cfg.base_url) + "/messages",
            self._payload_anthropic(use_tools),
            _auth_headers("anthropic", self.cfg.api_key),
        )
        self._acc_usage(data, "anthropic")
        try:
            blocks = data["content"]
        except (KeyError, TypeError) as e:
            raise LLMResponseError(
                f"Anthropic 响应结构异常：{json.dumps(data, ensure_ascii=False)[:500]}") from e
        if not isinstance(blocks, list):
            raise LLMResponseError("Anthropic 响应结构异常：content 不是数组")
        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_calls = []
        for i, b in enumerate(blocks):
            if not isinstance(b, dict):
                raise LLMResponseError("Anthropic 响应结构异常：content 含非对象条目")
            btype = b.get("type")
            if btype == "text":
                text_parts.append(str(b.get("text") or ""))
            elif btype == "thinking":
                reasoning_parts.append(str(b.get("thinking") or ""))
            elif btype == "tool_use":
                raw_input = b.get("input")
                if raw_input is None:
                    raw_input = {}
                if not isinstance(raw_input, dict):
                    try:
                        parsed_input = (json.loads(raw_input)
                                        if isinstance(raw_input, str) else None)
                    except (json.JSONDecodeError, TypeError):
                        parsed_input = None
                    if not isinstance(parsed_input, dict):
                        raise LLMResponseError(
                            "Anthropic 响应结构异常：tool_use.input 不是对象")
                    raw_input = parsed_input
                tool_calls.append((str(b.get("id") or f"call_{i}"),
                                   str(b.get("name") or ""),
                                   json.dumps(raw_input, ensure_ascii=False)))
        text = "".join(text_parts)
        # 扩展思考开启时（模型支持的前提下），thinking 块里是模型的思考过程
        reasoning = "".join(reasoning_parts).strip()
        if not text and not tool_calls and not reasoning:
            raise LLMResponseError("大模型返回了空内容")
        assistant_dict: dict = {"role": "assistant", "content": text or None}
        if tool_calls:
            assistant_dict["tool_calls"] = [
                {
                    "id": cid,
                    "type": "function",
                    "function": {"name": name, "arguments": args},
                }
                for cid, name, args in tool_calls
            ]
        return assistant_dict, tool_calls, reasoning

    def _request_timeout(self):
        """httpx 超时值：timeout_seconds <= 0（约定 -1）= 不超时，无限等待响应。

        运行期安全上限：看板把全局超时从 -1 改为正数后，已在执行、配置快照仍是
        -1 的 LLMClient 也会用新值作为下一次请求的上限（否则要等任务重跑才生效）。
        """
        ts = int(self.cfg.timeout_seconds)
        if ts <= 0:
            if self.apply_runtime_timeout:
                return _RUNTIME_UNLIMITED_TIMEOUT
            return None
        return ts

    def _timeout_error(self, e: Exception, attempts: int = 1) -> LLMTimeoutError:
        # 可行动指引：思考型模型 + 长上下文时单轮 300s 常不够，用户需要
        # 知道去哪儿调、任务怎么恢复，而不是只看到一个裸的 timed out
        retried = f"（含自动重试共 {attempts} 次尝试）" if attempts > 1 else ""
        ts = int(self.cfg.timeout_seconds)
        if ts <= 0 and _RUNTIME_UNLIMITED_TIMEOUT:
            detail = f"{_RUNTIME_UNLIMITED_TIMEOUT} 秒内未返回（不超时模式的运行期安全上限）"
        elif ts > 0:
            detail = f"{ts} 秒内未返回"
        else:
            detail = "连接或读取等待超时"
        return LLMTimeoutError(
            f"请求大模型超时：{detail}。{retried}"
            "思考型模型/长上下文单轮生成常需更久，可在看板设置页「大模型接入」"
            "把「超时秒数」调大（如 600~900；-1 = 不超时，挂起时靠「强制停止」"
            "打断）后重试；本任务会被标为 blocked，重置为待办即可按原优先级重跑"
            "（已完成的进度不受影响）。",
            timeout_seconds=self.cfg.timeout_seconds, attempts=attempts)

    def _post(self, url: str, payload: dict, headers: dict) -> dict:
        # 出网白名单（V1-R6）：模型调用也必须经统一出口；拒绝按 LLMError
        # 冒泡（executor 会转 blocked，任务正文不被消费）
        try:
            egress_check(url, purpose="model_chat")
        except EgressDenied as e:
            raise LLMError(str(e)) from e
        # 预算前置校验：已超限不再发请求（含子代理触发的超限）
        if self.budget is not None:
            self.budget.precheck()
        # 出站脱敏（数据脱敏唯一网络出口）：只动 payload 副本不碰 self.messages
        # ——本地历史保留原文（护栏计数、上下文裁剪依赖原文），重发历史幂等；
        # 关闭总开关时零开销透传。日志只记命中次数，绝不记脱敏内容
        if masking.enabled():
            payload, hits = self._masking.mask_payload(payload)
            if hits:
                log.debug("数据脱敏：本次请求掩除 %d 处敏感信息", hits)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers = {"User-Agent": USER_AGENT, **headers,
                       "Content-Type": "application/json"}
        timeout = self._request_timeout()
        log.debug("LLM 请求 %s model=%s msgs=%d timeout=%s",
                  url, self.cfg.model, len(self.messages), timeout)
        stop = self._stop_event
        max_attempts = self.retry_attempts
        backoff = self.retry_backoff
        # 厂商配额池（进程级共享）：许可只在「HTTP 请求在途」期间持有。主 Agent
        # 派子代理时手上没有许可（工具执行阶段已 release），因此父/子共用一个
        # 池不会死锁；多个项目并行时也共享同一预算，不会各限各的
        budget = get_budget(self.cfg.base_url, self.cfg.api_key, self.cfg.model)
        for attempt in range(1, max_attempts + 1):
            is_last = attempt == max_attempts
            server_delay: float | None = None
            link_failure = False  # 连接层故障（超时/RST）：退避时全池同步静默
            # 池满/静默期在这里排队（可被强制停止秒级打断），而不是直接失败
            if not budget.acquire(stop):
                raise TaskStopped()
            try:
                try:
                    if stop is not None:
                        resp = self._post_stop_aware(url, body, req_headers,
                                                     timeout, stop)
                    else:
                        resp = httpx.post(url, content=body, headers=req_headers,
                                          timeout=timeout)
                except httpx.TimeoutException as e:
                    if is_last:
                        raise self._timeout_error(e, attempt) from e
                    link_failure = True
                    reason = f"请求超时（timeout={timeout}）"
                except httpx.TransportError as e:
                    if is_last:
                        raise LLMError(
                            f"请求大模型失败：{e}（已自动重试 {attempt - 1} 次）") from e
                    link_failure = True
                    reason = f"网络传输错误：{e}"
                except httpx.DecodingError as e:
                    # 响应体压缩/编码在传输中被截断：属网络抖动，按传输故障重试
                    if is_last:
                        raise LLMError(
                            f"请求大模型失败：响应解码错误：{e}"
                            f"（已自动重试 {attempt - 1} 次）") from e
                    link_failure = True
                    reason = f"响应解码错误：{e}"
                except httpx.HTTPError as e:
                    # 非传输类 HTTP 层异常（重定向过多等）：重试无意义，保持旧行为
                    raise LLMError(f"请求大模型失败：{e}") from e
                else:
                    if resp.status_code == 200:
                        budget.on_success()
                        try:
                            data = resp.json()
                        except ValueError as e:
                            raise LLMResponseError(
                                f"大模型返回非 JSON：{resp.text[:500]}") from e
                        if not isinstance(data, dict):
                            raise LLMResponseError(
                                "大模型返回非对象 JSON："
                                + json.dumps(data, ensure_ascii=False)[:300])
                        return data
                    # 厂商建议等待时长（Retry-After / *-reset-*），没有则 None
                    server_delay = _parse_server_delay(resp)
                    if resp.status_code in _RETRYABLE_STATUS:
                        if resp.status_code in _RATE_LIMIT_STATUS:
                            # 真限流：收缩并发预算 + 全池静默，避免几个子代理
                            # 同时醒来再撞一次
                            budget.on_rate_limited(server_delay)
                        if is_last:
                            suffix = (f"（已自动重试 {attempt - 1} 次）"
                                      if attempt > 1 else "")
                            raise LLMError(
                                f"大模型返回 HTTP {resp.status_code}："
                                f"{resp.text[:500]}{suffix}")
                        err_msg = resp.text[:200].strip().replace("\n", " ")
                        reason = (f"HTTP {resp.status_code}: {err_msg}"
                                  if err_msg else f"HTTP {resp.status_code}")
                    else:
                        suffix = (f"（已自动重试 {attempt - 1} 次）"
                                  if attempt > 1 else "")
                        raise LLMError(f"大模型返回 HTTP {resp.status_code}："
                                       f"{resp.text[:500]}{suffix}")
            finally:
                # 先释放再退避：撞墙的请求不该占着名额干等
                budget.release()
            delay = backoff[min(attempt - 1, len(backoff) - 1)]
            if server_delay is not None:
                # 厂商给了窗口就按它来（至少不早于本地退避），避免白撞
                delay = max(delay, server_delay)
            if self.retry_cooldown:
                # 模型页配置的最短冷却：等待窗口不小于它（0 = 仅用内置退避）
                delay = max(delay, float(self.retry_cooldown))
            if link_failure:
                # 本机链路阵发故障（网关 RST 风暴）：全池随退避窗口一起静默，
                # 别让同池其他 Agent 在风暴期满速撞墙放大失败率
                budget.on_transport_error(delay)
            log.warning("LLM 请求第 %d/%d 次失败（%s），%.0f 秒后重试（并发上限 %d）",
                        attempt, max_attempts, reason, delay, budget.limit)
            self._sleep_stop_aware(delay, stop)
        raise LLMError("unreachable")  # pragma: no cover — 循环必经 return/raise

    @staticmethod
    def _sleep_stop_aware(seconds: float, stop) -> None:
        """重试退避等待：每 0.2s 看一眼停止信号，「强制停止」秒级生效。"""
        if stop is None:
            time.sleep(seconds)
            return
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if stop.is_set():
                raise TaskStopped()
            time.sleep(0.2)

    def _post_stop_aware(self, url: str, body: bytes, headers: dict,
                         timeout, stop) -> httpx.Response:
        """子线程发请求，主线程 0.2s 轮询强制停止信号。

        不超时（-1）时请求可能无限挂起，停止信号必须能打断等待；有限超时
        也顺带受益——「强制停止」秒级生效，而不是最长等满 timeout_seconds。
        打断后子线程（daemon）自生自灭：聊天完成是只读请求，服务端即使
        生成完也无人消费，零副作用。
        """
        out: dict = {}

        def worker() -> None:
            try:
                out["resp"] = httpx.post(url, content=body, headers=headers,
                                         timeout=timeout)
            except BaseException as e:  # noqa: BLE001 — 带回主线程按类型处理
                out["err"] = e

        t = threading.Thread(target=worker, daemon=True, name="llm-request")
        t.start()
        started = time.monotonic()
        last_warn = 0.0
        while True:
            if stop.is_set():
                raise TaskStopped()
            t.join(0.2)
            if not t.is_alive():
                break
            # 长等待可见性：timeout=-1 时请求可能无限挂起，定期告警提示人工介入
            waited = time.monotonic() - started
            if waited - last_warn >= 300:
                log.warning(
                    "LLM 请求已等待 %.0f 秒仍无响应（model=%s timeout=%s）；"
                    "可在看板对任务点「强制停止」中止",
                    waited, self.cfg.model, timeout)
                last_warn = waited
        if "err" in out:
            # 原样抛回主线程：超时/传输错误的「重试 + 文案」统一收敛在 _post
            raise out["err"]
        return out["resp"]


__all__ = [
    "_RETRYABLE_STATUS",
    "_RATE_LIMIT_STATUS",
    "_LLM_MAX_ATTEMPTS",
    "_LLM_RETRY_BACKOFF",
    "_RETRY_HINT_HEADERS",
    "_RETRY_HINT_CAP_SECONDS",
    "_DURATION_RE",
    "_RUNTIME_UNLIMITED_TIMEOUT",
    "configure_runtime_timeout",
    "_parse_wait_value",
    "_parse_server_delay",
    "LLMTransportMixin",
]
