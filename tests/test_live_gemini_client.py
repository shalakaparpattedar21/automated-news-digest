"""Gemini adapter against MOCKED HTTP only (never calls the real API)."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from pydantic import SecretStr

from app.intelligence.llm_client import (
    GeminiClient, LLMConfig, LLMConfigError, LLMError, build_llm_client,
)

KEY = "AIza-test-secret-key"


def cfg(**kw):
    return LLMConfig(provider="gemini", api_key=SecretStr(KEY), model="gemini-test", **kw)


def call(client):
    async def go():
        async with client:
            return await client.complete("sys", "user", max_tokens=100)
    return asyncio.run(go())


def ok_body(text='{"a":1}', **extra):
    b = {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}],
         "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20, "thoughtsTokenCount": 30, "totalTokenCount": 150},
         "modelVersion": "gemini-test-001"}
    b.update(extra)
    return b


def test_request_shape_key_in_header_not_url_and_usage_includes_thinking():
    seen = {}

    def handler(req):
        seen.update(url=str(req.url), key=req.headers.get("x-goog-api-key"), body=json.loads(req.content))
        return httpx.Response(200, json=ok_body())

    r = call(GeminiClient(cfg(), transport=httpx.MockTransport(handler)))
    assert seen["url"].endswith("/models/gemini-test:generateContent")
    assert KEY not in seen["url"] and seen["key"] == KEY
    assert seen["body"]["generationConfig"]["responseMimeType"] == "application/json"
    assert seen["body"]["systemInstruction"]["parts"][0]["text"] == "sys"
    assert r.text == '{"a":1}' and r.model == "gemini-test-001"
    assert (r.usage.input_tokens, r.usage.output_tokens) == (100, 50)


def test_usage_fallback_and_none_when_incomplete():
    def run(body):
        return call(GeminiClient(cfg(), transport=httpx.MockTransport(lambda q: httpx.Response(200, json=body)))).usage
    full = run(ok_body())
    assert (full.input_tokens, full.output_tokens, full.thinking_tokens) == (100, 50, 30)
    body = ok_body(); del body["usageMetadata"]["totalTokenCount"]  # prompt + candidates + thoughts are all present -> summed
    u = run(body)
    assert (u.input_tokens, u.output_tokens, u.thinking_tokens) == (100, 50, 30)
    body = ok_body(); del body["usageMetadata"]["totalTokenCount"]; del body["usageMetadata"]["thoughtsTokenCount"]  # thinking unknown -> never guess
    assert run(body) is None
    body = ok_body(); del body["usageMetadata"]
    assert run(body) is None


def test_auth_failure_is_permanent_and_clear_without_leaking_key():
    err_body = {"error": {"code": 400, "message": f"API key not valid {KEY}", "status": "INVALID_ARGUMENT",
                          "details": [{"reason": "API_KEY_INVALID"}]}}
    with pytest.raises(LLMError) as ei:
        call(GeminiClient(cfg(), transport=httpx.MockTransport(lambda q: httpx.Response(400, json=err_body))))
    e = ei.value
    assert e.code == "llm_auth_failed" and not e.transient and "GEMINI_API_KEY" in str(e)
    assert KEY not in str(e) and KEY not in repr(cfg())


def test_rate_limit_is_transient_with_retry_delay():
    err_body = {"error": {"status": "RESOURCE_EXHAUSTED", "message": "quota text",
                          "details": [{"retryDelay": "7s"}]}}
    with pytest.raises(LLMError) as ei:
        call(GeminiClient(cfg(), transport=httpx.MockTransport(lambda q: httpx.Response(429, json=err_body))))
    e = ei.value
    assert e.code == "llm_http_429" and e.transient and e.retry_after == 7.0
    assert "quota text" not in str(e)


def test_server_error_transient_other_4xx_permanent():
    with pytest.raises(LLMError) as ei:
        call(GeminiClient(cfg(), transport=httpx.MockTransport(lambda q: httpx.Response(503, text="x"))))
    assert ei.value.transient
    with pytest.raises(LLMError) as ei:
        call(GeminiClient(cfg(), transport=httpx.MockTransport(lambda q: httpx.Response(404, json={"error": {"status": "NOT_FOUND"}}))))
    assert not ei.value.transient and "NOT_FOUND" in str(ei.value)


def test_blocked_prompt_and_blocked_candidate_and_empty():
    with pytest.raises(LLMError) as ei:
        call(GeminiClient(cfg(), transport=httpx.MockTransport(
            lambda q: httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}}))))
    assert ei.value.code == "llm_blocked" and not ei.value.transient
    with pytest.raises(LLMError) as ei:
        call(GeminiClient(cfg(), transport=httpx.MockTransport(
            lambda q: httpx.Response(200, json={"candidates": [{"finishReason": "SAFETY"}]}))))
    assert ei.value.code == "llm_blocked"
    with pytest.raises(LLMError) as ei:
        call(GeminiClient(cfg(), transport=httpx.MockTransport(lambda q: httpx.Response(200, json={"candidates": []}))))
    assert ei.value.code == "llm_bad_response"


def test_thought_parts_excluded():
    body = ok_body()
    body["candidates"][0]["content"]["parts"] = [{"text": "thinking...", "thought": True}, {"text": "{}"}]
    r = call(GeminiClient(cfg(), transport=httpx.MockTransport(lambda q: httpx.Response(200, json=body))))
    assert r.text == "{}"


def test_config_from_env():
    c = LLMConfig.from_env({"GEMINI_API_KEY": "zz-secret-9", "GEMINI_MODEL": "gemini-x"})
    assert c.provider == "gemini" and c.model == "gemini-x" and "zz-secret-9" not in repr(c)
    assert isinstance(build_llm_client(c), GeminiClient)
    with pytest.raises(LLMConfigError, match="GEMINI_MODEL"):
        LLMConfig.from_env({"GEMINI_API_KEY": "zz-secret-9"})
    with pytest.raises(LLMConfigError, match="GEMINI_API_KEY"):
        LLMConfig.from_env({"LLM_PROVIDER": "gemini", "GEMINI_MODEL": "m"})
    with pytest.raises(LLMConfigError):
        LLMConfig.from_env({})


def test_output_budget_includes_headroom_for_hidden_thinking():
    seen = {}

    def handler(req):
        seen["gen"] = json.loads(req.content)["generationConfig"]
        return httpx.Response(200, json=ok_body())
    call(GeminiClient(cfg(), transport=httpx.MockTransport(handler)))
    assert seen["gen"]["maxOutputTokens"] == 100 + 8192  # complete() was called with max_tokens=100
    assert "thinkingConfig" not in seen["gen"] and seen["gen"]["temperature"] == 0.0
    call(GeminiClient(cfg(output_headroom=0, thinking_level="low"), transport=httpx.MockTransport(handler)))
    assert seen["gen"]["maxOutputTokens"] == 100 and seen["gen"]["thinkingConfig"] == {"thinkingLevel": "LOW"}


def test_max_tokens_finish_is_a_clear_permanent_error_not_truncated_text():
    """Regression: thinking ate the budget, Gemini returned a cut-off string (finishReason MAX_TOKENS) that was passed on as 'JSON'."""
    body = ok_body('{"category": "fundraising", "relevance_reason": "Seed ro')
    body["candidates"][0]["finishReason"] = "MAX_TOKENS"
    body["usageMetadata"]["thoughtsTokenCount"] = 1100
    with pytest.raises(LLMError) as ei:
        call(GeminiClient(cfg(), transport=httpx.MockTransport(lambda q: httpx.Response(200, json=body))))
    e = ei.value
    assert e.code == "llm_truncated" and not e.transient and "1100" in str(e) and "GEMINI_THINKING_LEVEL" in str(e)


def test_thinking_env_config_and_validation():
    base = {"GEMINI_API_KEY": "zz-secret-9", "GEMINI_MODEL": "m"}
    c = LLMConfig.from_env({**base, "GEMINI_THINKING_LEVEL": "LOW", "GEMINI_OUTPUT_HEADROOM": "4096"})
    assert c.thinking_level == "low" and c.output_headroom == 4096 and c.thinking_budget is None
    assert LLMConfig.from_env(base).output_headroom == 8192
    for bad in ({"GEMINI_THINKING_LEVEL": "extreme"}, {"GEMINI_THINKING_LEVEL": "low", "GEMINI_THINKING_BUDGET": "0"},
                {"GEMINI_OUTPUT_HEADROOM": "x"}, {"GEMINI_OUTPUT_HEADROOM": "-1"}):
        with pytest.raises(LLMConfigError):
            LLMConfig.from_env({**base, **bad})


def test_output_budget_is_clamped_to_model_ceiling():
    seen = {}

    def handler(req):
        seen["gen"] = json.loads(req.content)["generationConfig"]
        return httpx.Response(200, json=ok_body())
    async def go():
        async with GeminiClient(cfg(output_headroom=60000), transport=httpx.MockTransport(handler)) as c:
            await c.complete("sys", "user", max_tokens=20000)
    asyncio.run(go())
    assert seen["gen"]["maxOutputTokens"] == 65536


def test_gemini3_models_omit_temperature_and_default_to_low_thinking():
    seen = {}

    def handler(req):
        seen["gen"] = json.loads(req.content)["generationConfig"]
        return httpx.Response(200, json=ok_body())
    c = LLMConfig.from_env({"GEMINI_API_KEY": "zz-secret-9", "GEMINI_MODEL": "gemini-3.5-flash"})
    assert c.thinking_level == "low"
    call(build_llm_client(c, transport=httpx.MockTransport(handler)))
    assert "temperature" not in seen["gen"] and seen["gen"]["thinkingConfig"] == {"thinkingLevel": "LOW"}
    assert seen["gen"]["responseMimeType"] == "application/json" and seen["gen"]["maxOutputTokens"] == 100 + 8192
    # explicit opt-out sends no thinkingConfig at all; a different level is respected; other model families are untouched
    c = LLMConfig.from_env({"GEMINI_API_KEY": "zz-secret-9", "GEMINI_MODEL": "gemini-3.5-flash", "GEMINI_THINKING_LEVEL": "default"})
    call(build_llm_client(c, transport=httpx.MockTransport(handler)))
    assert "thinkingConfig" not in seen["gen"]
    assert LLMConfig.from_env({"GEMINI_API_KEY": "zz-secret-9", "GEMINI_MODEL": "gemini-3.5-flash", "GEMINI_THINKING_LEVEL": "medium"}).thinking_level == "medium"
    assert LLMConfig.from_env({"GEMINI_API_KEY": "zz-secret-9", "GEMINI_MODEL": "gemini-2.5-flash"}).thinking_level is None


def test_multiple_text_parts_are_concatenated_and_non_text_parts_ignored():
    body = ok_body()
    body["candidates"][0]["content"]["parts"] = [{"text": "{\"a\":"}, {"thoughtSignature": "abc"}, {"text": " 1}", "thought": False}]
    r = call(GeminiClient(cfg(), transport=httpx.MockTransport(lambda q: httpx.Response(200, json=body))))
    assert json.loads(r.text) == {"a": 1}


def test_blocked_finish_reasons_win_even_when_partial_text_is_present():
    for reason in ("SAFETY", "PROHIBITED_CONTENT", "RECITATION", "BLOCKLIST", "SPII"):
        body = ok_body('{"partial": "str')
        body["candidates"][0]["finishReason"] = reason
        with pytest.raises(LLMError) as ei:
            call(GeminiClient(cfg(), transport=httpx.MockTransport(lambda q: httpx.Response(200, json=body))))
        assert ei.value.code == "llm_blocked" and reason in str(ei.value) and "partial" not in str(ei.value) and not ei.value.transient


def test_max_tokens_with_partial_text_never_returns_the_text():
    body = ok_body('{"category": "fund')
    body["candidates"][0]["finishReason"] = "MAX_TOKENS"
    with pytest.raises(LLMError) as ei:
        call(GeminiClient(cfg(), transport=httpx.MockTransport(lambda q: httpx.Response(200, json=body))))
    assert ei.value.code == "llm_truncated" and "category" not in str(ei.value)


def test_unexpected_or_missing_finish_reason_and_malformed_candidates():
    def run(body):
        return call(GeminiClient(cfg(), transport=httpx.MockTransport(lambda q: httpx.Response(200, json=body))))
    for fr in ("OTHER", "MALFORMED_FUNCTION_CALL", None):
        body = ok_body()
        body["candidates"][0]["finishReason"] = fr
        with pytest.raises(LLMError) as ei:
            run(body)
        assert ei.value.code == "llm_bad_response" and not ei.value.transient
    bad_bodies = [{"candidates": "nope"}, {"candidates": [None]}, {"candidates": [{"finishReason": "STOP"}]},
                  {"candidates": [{"finishReason": "STOP", "content": {"parts": "x"}}]},
                  {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "   "}]}}]},
                  {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "t", "thought": True}]}}]}, {}]
    for b in bad_bodies:
        with pytest.raises(LLMError) as ei:
            run(b)
        assert ei.value.code == "llm_bad_response"


def test_errors_never_contain_prompt_or_response_text():
    secret_prompt = "TOP-SECRET-PROMPT-TEXT"
    body = ok_body("RESPONSE-BODY-SHOULD-NOT-LEAK")
    body["candidates"][0]["finishReason"] = "SAFETY"

    async def go():
        async with GeminiClient(cfg(), transport=httpx.MockTransport(lambda q: httpx.Response(200, json=body))) as c:
            await c.complete("sys", secret_prompt, max_tokens=10)
    with pytest.raises(LLMError) as ei:
        asyncio.run(go())
    assert secret_prompt not in str(ei.value) and "RESPONSE-BODY" not in str(ei.value) and KEY not in str(ei.value)