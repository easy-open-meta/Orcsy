"""大模型接入与 Agent 工具循环。

两种协议均原生支持工具调用（function calling）：
- openai：OpenAI Chat Completions + tools（覆盖 DeepSeek/GLM/Kimi/通义/Ollama/vLLM 等）
- anthropic：Anthropic Messages API + tools

Agent 循环（run_task_loop）：
  任务提示 → 模型 → （工具调用 → 执行 → 结果回传）* N → 模型调用 finish 工具 → 结构化结论

模型的思考内容（OpenAI 兼容的 reasoning_content / Anthropic 的 thinking 块）在
模型返回时原样写入运行日志（💭 前缀条目），看板里可展开查看；不回传给服务端。

安全：文件工具被 ToolContext 禁锢在项目根内；命令工具有白名单；循环有轮数上限。
"""

from __future__ import annotations

import json as json
import time as time

import httpx as httpx

from orcsy.config import LLMConfig as LLMConfig
from orcsy.llm.client import LLMClient as LLMClient
from orcsy.llm.endpoints import _NESTED_REPO_RE as _NESTED_REPO_RE
from orcsy.llm.endpoints import _NUMSTAT_RE as _NUMSTAT_RE
from orcsy.llm.endpoints import DEFAULT_MAX_TURNS as DEFAULT_MAX_TURNS
from orcsy.llm.endpoints import MODEL_SPECS as MODEL_SPECS
from orcsy.llm.endpoints import _anthropic_base as _anthropic_base
from orcsy.llm.endpoints import _auth_headers as _auth_headers
from orcsy.llm.endpoints import _commit_diff_brief as _commit_diff_brief
from orcsy.llm.endpoints import _is_gitlink_pointer_chunk as _is_gitlink_pointer_chunk
from orcsy.llm.endpoints import list_models as list_models
from orcsy.llm.endpoints import model_spec as model_spec
from orcsy.llm.messages import _FALLBACK_ITEM_CHARS as _FALLBACK_ITEM_CHARS
from orcsy.llm.messages import _FALLBACK_ITEMS as _FALLBACK_ITEMS
from orcsy.llm.messages import _KEEP_RECENT_MSGS as _KEEP_RECENT_MSGS
from orcsy.llm.messages import _SOFT_BUDGET_TOKENS as _SOFT_BUDGET_TOKENS
from orcsy.llm.messages import _SUMMARY_INPUT_CHARS as _SUMMARY_INPUT_CHARS
from orcsy.llm.messages import _SUMMARY_ITEM_CHARS as _SUMMARY_ITEM_CHARS
from orcsy.llm.messages import _SUMMARY_MARK as _SUMMARY_MARK
from orcsy.llm.messages import _SUMMARY_MAX_TOKENS as _SUMMARY_MAX_TOKENS
from orcsy.llm.messages import _TEXT_CLOSE as _TEXT_CLOSE
from orcsy.llm.messages import _TEXT_OPEN as _TEXT_OPEN
from orcsy.llm.messages import _TEXT_PROTO_MARKER as _TEXT_PROTO_MARKER
from orcsy.llm.messages import _TEXT_THINK_RE as _TEXT_THINK_RE
from orcsy.llm.messages import _TEXT_TOOL_RESULT_PREFIX as _TEXT_TOOL_RESULT_PREFIX
from orcsy.llm.messages import _THINKING_LOG_CHARS as _THINKING_LOG_CHARS
from orcsy.llm.messages import _TOOL_KEEP_CHARS as _TOOL_KEEP_CHARS
from orcsy.llm.messages import _TRIM_PLACEHOLDER as _TRIM_PLACEHOLDER
from orcsy.llm.messages import _clip_thinking as _clip_thinking
from orcsy.llm.messages import _est_tokens as _est_tokens
from orcsy.llm.messages import _est_tokens_msg as _est_tokens_msg
from orcsy.llm.messages import _is_placeholder as _is_placeholder
from orcsy.llm.messages import _is_tool_result_msg as _is_tool_result_msg
from orcsy.llm.messages import _repair_double_escaped as _repair_double_escaped
from orcsy.llm.messages import _text_protocol_block as _text_protocol_block
from orcsy.llm.protocol import _FINISH_ACTIONS as _FINISH_ACTIONS
from orcsy.llm.protocol import _FINISH_MAX_ATTEMPTS as _FINISH_MAX_ATTEMPTS
from orcsy.llm.protocol import _NO_TOOL_FORCE_TURNS as _NO_TOOL_FORCE_TURNS
from orcsy.llm.protocol import _RESPONSE_RETRY_LIMIT as _RESPONSE_RETRY_LIMIT
from orcsy.llm.protocol import AgentResponse as AgentResponse
from orcsy.llm.protocol import _finish_retry_message as _finish_retry_message
from orcsy.llm.protocol import _parse_disputes as _parse_disputes
from orcsy.llm.protocol import _parse_issues as _parse_issues
from orcsy.llm.protocol import finish_response as finish_response
from orcsy.llm.protocol import finish_validation_error as finish_validation_error
from orcsy.llm.protocol import parse_finish_args as parse_finish_args
from orcsy.llm.runtime import LLMError as LLMError
from orcsy.llm.runtime import LLMResponseError as LLMResponseError
from orcsy.llm.runtime import LLMTimeoutError as LLMTimeoutError
from orcsy.llm.runtime import log as log
from orcsy.llm.transport import _DURATION_RE as _DURATION_RE
from orcsy.llm.transport import _LLM_MAX_ATTEMPTS as _LLM_MAX_ATTEMPTS
from orcsy.llm.transport import _LLM_RETRY_BACKOFF as _LLM_RETRY_BACKOFF
from orcsy.llm.transport import _RATE_LIMIT_STATUS as _RATE_LIMIT_STATUS
from orcsy.llm.transport import _RETRY_HINT_CAP_SECONDS as _RETRY_HINT_CAP_SECONDS
from orcsy.llm.transport import _RETRY_HINT_HEADERS as _RETRY_HINT_HEADERS
from orcsy.llm.transport import _RETRYABLE_STATUS as _RETRYABLE_STATUS
from orcsy.llm.transport import _RUNTIME_UNLIMITED_TIMEOUT as _RUNTIME_UNLIMITED_TIMEOUT
from orcsy.llm.transport import LLMTransportMixin as LLMTransportMixin
from orcsy.llm.transport import _parse_server_delay as _parse_server_delay
from orcsy.llm.transport import _parse_wait_value as _parse_wait_value
from orcsy.llm.transport import configure_runtime_timeout as configure_runtime_timeout
from orcsy.runtime.budget import BudgetExceeded as BudgetExceeded
from orcsy.tools import FinishSignal as FinishSignal
from orcsy.tools import TaskStopped as TaskStopped
from orcsy.tools import ToolContext as ToolContext
from orcsy.tools import dispatch_tool as dispatch_tool


def test_connection(provider: str, base_url: str, api_key: str, model: str,
                    timeout_seconds: int = 300) -> dict:
    """最小对话请求验证大模型接入连通性（看板「测试连接」按钮）。

    只发一条极短 user 消息、max_tokens=64、不带工具与思考参数，把失败面与
    费用压到最小：HTTP 200 即证明 网络可达 + 认证有效 + 模型名存在，回复正文
    仅作展示——推理模型（DeepSeek-R1 等）思考可能耗尽小额 max_tokens 导致
    正文为空，同样算连通。返回 {reply, elapsed_seconds}；失败抛 LLMError。
    """
    provider = provider.strip().lower()
    model = model.strip()
    if provider not in ("openai", "anthropic"):
        raise LLMError(f"provider 不合法：{provider}（openai / anthropic）")
    if not model:
        raise LLMError("model 不能为空")
    client = LLMClient(LLMConfig(
        provider=provider, api_key=api_key, base_url=base_url, model=model,
        # -1（不超时）对一次性探活没有意义：按 30s 兜底
        timeout_seconds=(30 if int(timeout_seconds) <= 0
                         else max(5, min(int(timeout_seconds), 120))),
    ))
    if provider == "anthropic":
        url = _anthropic_base(base_url) + "/messages"
        headers = _auth_headers("anthropic", api_key)
    else:
        url = base_url.rstrip("/") + "/chat/completions"
        headers = _auth_headers("openai", api_key)
    payload = {
        "model": model, "max_tokens": 64,
        "messages": [{"role": "user", "content": "Connection test, please reply: OK"}],
    }
    started = time.monotonic()
    data = client._post(url, payload, headers)
    elapsed = round(time.monotonic() - started, 1)
    if provider == "anthropic":
        reply = "".join(b.get("text", "") for b in data.get("content") or []
                        if isinstance(b, dict) and b.get("type") == "text").strip()
    else:
        try:
            reply = str(data["choices"][0]["message"].get("content") or "").strip()
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError(
                f"响应结构异常：{json.dumps(data, ensure_ascii=False)[:300]}") from e
    return {"reply": reply[:200], "elapsed_seconds": elapsed}
def generate_commit_message(provider: str, base_url: str, api_key: str,
                            model: str, diff_text: str,
                            timeout_seconds: int = 300,
                            enable_thinking: bool = False,
                            max_tokens: int = 4096,
                            reasoning_effort: str = "") -> dict:
    """根据工作区改动 diff 生成规范 commit message（人工把关提交页「AI 生成」）。

    单轮无工具请求。diff 组织为「改动文件全清单 + 按文件预算截断的 diff 正文」：
    大改动（几十上百个文件）时每个文件都保留开头片段让模型知道改了什么，
    而不是整体截断到前 12KB 导致后面的文件完全不可见。
    输出为多行规范格式：首行 type(scope): 标题，空行后列要点正文。
    返回 {message, elapsed_seconds}；失败抛 LLMError。
    """
    provider = provider.strip().lower()
    model = model.strip()
    if provider not in ("openai", "anthropic"):
        raise LLMError(f"provider 不合法：{provider}（openai / anthropic）")
    if not model:
        raise LLMError("model 不能为空")
    diff = (diff_text or "").strip()
    if not diff:
        raise LLMError("当前没有可分析的改动内容（工作区为干净状态）")
    body = _commit_diff_brief(diff)
    client = LLMClient(LLMConfig(
        provider=provider, api_key=api_key, base_url=base_url, model=model,
        enable_thinking=enable_thinking,
        reasoning_effort=reasoning_effort,
        # 生成不是短连接探活：保留长超时和 <=0 不超时的配置语义。
        timeout_seconds=int(timeout_seconds),
    ))
    client.apply_runtime_timeout = False
    prompt = (
        "You are a commit-message generator. Based on the git diff below, "
        "write ONE conventional-commit message in Chinese.\n"
        "Format (multi-line):\n"
        "Line 1: 'type: summary' (type = feat/fix/refactor/docs/test/chore; "
        "summary <= 50 chars, no trailing period)\n"
        "Then an empty line, then 2-6 bullet lines ('- ') summarizing the key "
        "changes grouped by module/file (merge trivial ones; skip noise).\n"
        "Cover ALL changed files listed below, not just the first few; "
        "files from nested Git repositories are prefixed with their repository "
        "path (e.g. backend/src/...), so cover every repository's changes too; "
        "do NOT invent changes that are not in the diff.\n\n"
        "Changed files and diffs:\n```\n" + body + "\n```\n\n"
        "Reply with the commit message text ONLY (no quotes, no explanation, "
        "no markdown headers)."
    )
    if provider == "anthropic":
        url = _anthropic_base(base_url) + "/messages"
        headers = _auth_headers("anthropic", api_key)
    else:
        url = base_url.rstrip("/") + "/chat/completions"
        headers = _auth_headers("openai", api_key)
    payload = {
        "model": model, "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    if enable_thinking and provider == "openai":
        # 与任务执行同约定：Qwen（enable_thinking）/ GLM（thinking 对象）
        payload["enable_thinking"] = True
        payload["thinking"] = {"type": "enabled"}
    tier = str(reasoning_effort or "").strip().lower()
    if provider == "openai" and tier:
        payload["reasoning_effort"] = tier
    started = time.monotonic()
    try:
        data = client._post(url, payload, headers)
    except LLMTimeoutError as e:
        detail = f"{e.timeout_seconds} 秒内未返回" if e.timeout_seconds > 0 else "连接或读取等待超时"
        retried = f"（含自动重试共 {e.attempts} 次尝试）" if e.attempts > 1 else ""
        raise LLMTimeoutError(
            f"AI 生成提交说明超时：{detail}。{retried}"
            "可在设置页「大模型接入」调整「超时秒数」（如 600~900；-1 = 不超时）后重试，"
            "或手动填写提交说明。本次失败不会修改任务状态、提交或推送代码。",
            timeout_seconds=e.timeout_seconds, attempts=e.attempts) from e
    elapsed = round(time.monotonic() - started, 1)
    if provider == "anthropic":
        reply = "".join(b.get("text", "") for b in data.get("content") or []
                        if isinstance(b, dict) and b.get("type") == "text").strip()
    else:
        try:
            msg = data["choices"][0]["message"] or {}
            reply = str(msg.get("content") or "").strip()
            # 推理模型思考优先耗尽 max_tokens 时 content 可能为空，
            # 但思考内容里往往带着结论——兜底取 reasoning_content
            if not reply:
                reply = str(msg.get("reasoning_content") or "").strip()
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError(
                f"响应结构异常：{json.dumps(data, ensure_ascii=False)[:300]}") from e
    if reply:
        # 多行规范输出：标题行（conventional 前缀）+ 空行 + 要点正文。
        # 思考块兜底时结论行常带「结论：feat: xxx」式包装，取结论行到末尾。
        lines = [ln.strip() for ln in reply.splitlines() if ln.strip()]
        start = None
        for i in reversed(range(len(lines))):
            ln = lines[i]
            probe = ln
            for sep in ("：", ":"):
                if sep in probe:
                    tail = probe.rsplit(sep, 1)[1].strip().lower()
                    head = (tail.split(":")[0].strip()
                            if ":" in tail else tail.split("：")[0].strip())
                    if head in ("feat", "fix", "refactor", "docs", "test",
                                "chore", "style", "perf"):
                        probe = tail
                    break
            first = probe.split('：')[0].split(':')[0].strip().lower()
            if first in ("feat", "fix", "refactor", "docs", "test",
                         "chore", "style", "perf"):
                start = i
                break
        if start is not None:
            message = "\n".join(lines[start:])
        else:
            message = lines[0] if lines else ""
        # 思考前缀清理（如「结论：feat: xxx」）
        for prefix in ("结论：", "结论:", "提交说明：", "提交信息：",
                       "最终答案：", "commit message:"):
            if message.lower().startswith(prefix.lower()):
                message = message[len(prefix):].strip()
                break
    else:
        message = ""
    if not message:
        raise LLMError(
            "模型未返回有效的提交说明（思考内容为空或全部超长）；"
            "可在设置页开启「请求侧开启模型思考」后重试，或手动填写")
    return {"message": message[:2000], "elapsed_seconds": elapsed}
__all__ = [
    "DEFAULT_MAX_TURNS",
    "MODEL_SPECS",
    "model_spec",
    "test_connection",
    "list_models",
    "LLMError",
    "LLMResponseError",
    "configure_runtime_timeout",
    "AgentResponse",
    "finish_response",
    "finish_validation_error",
    "LLMClient",
]
