"""模型响应层健壮性自检：转瞬 HTTP 状态、非 JSON/非法结构、usage 异常不误判 blocked。"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx

from orcsy.config import LLMConfig
from orcsy.llm import LLMClient, LLMError, LLMResponseError


class FakeResp:
    def __init__(self, status: int, data=None, text: str | None = None):
        self.status_code = status
        self._data = data
        self.text = text if text is not None else f"body-{status}"

    def json(self):
        if self._data is None:
            raise ValueError("not json")
        return self._data


def _client() -> LLMClient:
    c = LLMClient(LLMConfig(api_key="k", base_url="http://localhost:9",
                            model="m", timeout_seconds=10))
    c.retry_backoff = (0, 0, 0)
    c._stop_event = threading.Event()
    c.reset("system")
    return c


def check_retryable_status_extended() -> None:
    """Anthropic 529 overloaded / Cloudflare 520-524 应属于可重试瞬态，不再一次判死。"""
    calls = {"n": 0}

    def decoding_flaky(url, content=None, headers=None, timeout=None, **kw):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise httpx.DecodingError("truncated gzip body")
        return FakeResp(200, data={"ok": 1})

    orig = httpx.post
    httpx.post = decoding_flaky
    try:
        c = _client()
        c._stop_event = None
        c.retry_backoff = (0, 0, 0)
        assert c._post("http://localhost:9/x", {}, {}) == {"ok": 1}
        assert calls["n"] == 3, calls
    finally:
        httpx.post = orig

    for status in (529, 520, 524):
        calls = {"n": 0}

        def flaky(url, content=None, headers=None, timeout=None, **kw):
            calls["n"] += 1
            return FakeResp(status if calls["n"] <= 2 else 200,
                            data={"ok": 1})

        orig = httpx.post
        httpx.post = flaky
        try:
            c = _client()
            assert c._post("http://localhost:9/x", {}, {}) == {"ok": 1}
            assert calls["n"] == 3, (status, calls)
        finally:
            httpx.post = orig
    print("ok: 529 overloaded / 520 / 524 / 响应解码错误会重试后成功")


def check_non_json_and_non_object() -> None:
    calls = {"n": 0}

    def bad_json(url, content=None, headers=None, timeout=None, **kw):
        calls["n"] += 1
        return FakeResp(200, data=None, text="<html>gateway</html>")

    orig = httpx.post
    httpx.post = bad_json
    try:
        c = _client()
        try:
            c._post("http://localhost:9/x", {}, {})
            raise AssertionError("非 JSON 200 应抛 LLMResponseError")
        except LLMResponseError as e:
            assert "非 JSON" in str(e)
        assert calls["n"] == 1
    finally:
        httpx.post = orig

    # 200 返回 JSON 数组而非对象：归为响应异常，不会在后续 .get() 里 AttributeError
    calls["n"] = 0

    httpx.post = lambda *a, **kw: FakeResp(200, data=[1, 2, 3])
    try:
        c = _client()
        try:
            c._post("http://localhost:9/x", {}, {})
            raise AssertionError("非对象 JSON 200 应抛 LLMResponseError")
        except LLMResponseError as e:
            assert "非对象 JSON" in str(e)
        # _step_llm 会把该响应异常再重试 2 次（共 3 次尝试）后上抛
        seen = {"n": 0}

        def bad_step(use_tools):
            seen["n"] += 1
            raise LLMResponseError("大模型返回非对象 JSON：[1, 2, 3]")

        c._step_openai = bad_step  # type: ignore[method-assign]
        try:
            c._step_llm(True)
            raise AssertionError("应上抛 LLMResponseError")
        except LLMResponseError as e:
            assert "非对象" in str(e)
        assert seen["n"] == 3, seen
    finally:
        httpx.post = orig
    print("ok: 非 JSON / 非对象响应归为可重试响应异常（3 次尝试后上抛）")


def check_malformed_shapes_do_not_crash() -> None:
    # OpenAI: message 不是对象 → LLMResponseError（而非 AttributeError）
    c = _client()
    c._post = lambda url, payload, headers: {"choices": [{"message": "oops"}]}  # type: ignore[method-assign]
    try:
        c._step_llm(True)
        raise AssertionError("应抛 LLMResponseError")
    except LLMResponseError as e:
        assert "结构异常" in str(e)
    except AttributeError:
        raise AssertionError("malformed message 不应抛 AttributeError")

    # OpenAI: tool_calls 含非对象
    c2 = _client()
    c2.retry_backoff = (0, 0, 0)
    c2._post = lambda url, payload, headers: {  # type: ignore[method-assign]
        "choices": [{"message": {"content": None, "tool_calls": ["bad"]}}]}
    try:
        c2._step_llm(True)
        raise AssertionError("应抛 LLMResponseError")
    except LLMResponseError as e:
        assert "tool_calls" in str(e)

    # OpenAI: content 分片数组可拼接；usage 异常字段不崩
    c3 = _client()
    c3._post = lambda url, payload, headers: {  # type: ignore[method-assign]
        "choices": [{"message": {"content": [
            {"type": "text", "text": "hello "},
            {"type": "output_text", "text": "world"}]}}],
        "usage": {"prompt_tokens": "not-an-int", "completion_tokens": None,
                  "prompt_tokens_details": "bad"},
    }
    msg, calls, reasoning = c3._step_openai(True)
    assert msg["content"] == "hello world", msg
    assert calls == []
    assert c3.usage["prompt_tokens"] == 0 and c3.usage["completion_tokens"] == 0

    # Anthropic: content 非数组 / 含非对象条目 → LLMResponseError
    c4 = LLMClient(LLMConfig(provider="anthropic", api_key="k",
                             base_url="http://localhost:9", model="claude-test"))
    c4.retry_backoff = (0, 0, 0)
    c4._stop_event = threading.Event()
    c4.reset("system")
    c4._post = lambda url, payload, headers: {"content": "bad"}  # type: ignore[method-assign]
    try:
        c4._step_llm(True)
        raise AssertionError("应抛 LLMResponseError")
    except LLMResponseError as e:
        assert "content" in str(e)
    c4b = LLMClient(LLMConfig(provider="anthropic", api_key="k",
                              base_url="http://localhost:9", model="claude-test"))
    c4b.retry_backoff = (0, 0, 0)
    c4b._stop_event = threading.Event()
    c4b.reset("system")
    c4b._post = lambda url, payload, headers: {"content": ["bad-block"]}  # type: ignore[method-assign]
    try:
        c4b._step_llm(True)
        raise AssertionError("应抛 LLMResponseError")
    except LLMResponseError as e:
        assert "非对象条目" in str(e)
    print("ok: 畸形响应结构转为响应异常重试，不再崩溃成未预期 blocked")


def main() -> int:
    check_retryable_status_extended()
    check_non_json_and_non_object()
    check_malformed_shapes_do_not_crash()
    print("\n模型响应健壮性测试全部通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
