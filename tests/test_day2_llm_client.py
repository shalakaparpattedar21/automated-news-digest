"""Day 2: provider adapters against MOCKED HTTP only (no network, no API key). Never run against live APIs here."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.intelligence.llm_client import (
    AnthropicClient, LLMConfig, LLMConfigError, LLMError, LLMResponse, LLMUsage, MockLLMClient, OpenAICompatibleClient,
    build_llm_client, estimate_cost_usd,
)
from pydantic import SecretStr


def cfg(provider="openai", **kw):
    return LLMConfig(provider=provider, api_key=SecretStr("sk-test-secret"), model="test-model", **kw)


def call(client, **kw):
    async def go():
        async with client:
            return await client.complete("sys", "user", max_tokens=100, **kw)
    return asyncio.run(go())


def transport(handler):
    return httpx.MockTransport(handler)


def test_openai_compatible_request_and_response_parsing():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["auth"], seen["body"] = str(req.url), req.headers["authorization"], json.loads(req.content)
        return httpx.Response(200, json={"model": "m-1", "choices": [{"message": {"content": '{"a":1}'}}],
                                         "usage": {"prompt_tokens": 120, "completion_tokens": 30}})

    r = call(OpenAICompatibleClient(cfg(), transport=transport(handler)))
    assert r.text == '{"a":1}' and r.usage == LLMUsage(120, 30) and r.model == "m-1"
    assert seen["url"] == "https://api.openai.com/v1/chat/completions" and seen["auth"] == "Bearer sk-test-secret"
    assert seen["body"]["messages"][0]["role"] == "system" and seen["body"]["response_format"] == {"type": "json_object"}
    assert seen["body"]["temperature"] == 0.0 and seen["body"]["max_tokens"] == 100


def test_openai_custom_base_url_and_json_mode_off():
    seen = {}

    def handler(req):
        seen["url"], seen["body"] = str(req.url), json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    r = call(OpenAICompatibleClient(cfg(base_url="http://localhost:8000/v1/", json_mode=False), transport=transport(handler)))
    assert seen["url"] == "http://localhost:8000/v1/chat/completions" and "response_format" not in seen["body"]
    assert r.usage is None  # no usage metadata returned => None, never invented


def test_anthropic_request_and_response_parsing():
    seen = {}

    def handler(req):
        seen["url"], seen["key"], seen["ver"], seen["body"] = str(req.url), req.headers["x-api-key"], req.headers["anthropic-version"], json.loads(req.content)
        return httpx.Response(200, json={"model": "m-2", "content": [{"type": "text", "text": '{"b":'}, {"type": "text", "text": "2}"}],
                                         "usage": {"input_tokens": 50, "output_tokens": 9}})

    r = call(AnthropicClient(cfg("anthropic"), transport=transport(handler)))
    assert r.text == '{"b":2}' and r.usage == LLMUsage(50, 9)
    assert seen["url"] == "https://api.anthropic.com/v1/messages" and seen["key"] == "sk-test-secret" and seen["ver"]
    assert seen["body"]["system"] == "sys" and seen["body"]["messages"] == [{"role": "user", "content": "user"}]


def test_partial_usage_metadata_is_treated_as_unavailable():
    def handler(req):
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": 5}})

    assert call(OpenAICompatibleClient(cfg(), transport=transport(handler))).usage is None


@pytest.mark.parametrize("status,transient", [(429, True), (500, True), (503, True), (529, True), (401, False), (400, False), (404, False)])
def test_http_error_classification(status, transient):
    client = OpenAICompatibleClient(cfg(), transport=transport(lambda r: httpx.Response(status, text="secret prompt echo")))
    with pytest.raises(LLMError) as exc:
        call(client)
    assert exc.value.code == f"llm_http_{status}" and exc.value.transient is transient
    assert "secret prompt echo" not in str(exc.value)  # response bodies are never surfaced


def test_retry_after_header_is_parsed():
    client = OpenAICompatibleClient(cfg(), transport=transport(lambda r: httpx.Response(429, headers={"Retry-After": "7"})))
    with pytest.raises(LLMError) as exc:
        call(client)
    assert exc.value.retry_after == 7.0 and exc.value.transient


def test_timeout_and_network_errors_are_transient():
    def timeout(req):
        raise httpx.ReadTimeout("slow", request=req)

    def refused(req):
        raise httpx.ConnectError("no route", request=req)

    for h, code in ((timeout, "llm_timeout"), (refused, "llm_network_error")):
        with pytest.raises(LLMError) as exc:
            call(AnthropicClient(cfg("anthropic"), transport=transport(h)))
        assert exc.value.code == code and exc.value.transient


@pytest.mark.parametrize("body", [{"choices": []}, {"nope": 1}, [1, 2]])
def test_malformed_provider_body_is_a_permanent_error(body):
    client = OpenAICompatibleClient(cfg(), transport=transport(lambda r: httpx.Response(200, json=body)))
    with pytest.raises(LLMError) as exc:
        call(client)
    assert exc.value.code == "llm_bad_response" and not exc.value.transient


def test_non_json_body_is_a_bad_response():
    client = OpenAICompatibleClient(cfg(), transport=transport(lambda r: httpx.Response(200, text="<html>")))
    with pytest.raises(LLMError) as exc:
        call(client)
    assert exc.value.code == "llm_bad_response"


def test_config_from_env_validation(monkeypatch):
    for k in ("LLM_PROVIDER", "LLM_API_KEY", "LLM_MODEL", "LLM_BASE_URL", "LLM_JSON_MODE", "LLM_PRICE_INPUT_PER_MTOK", "LLM_PRICE_OUTPUT_PER_MTOK"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr("app.intelligence.llm_client.load_dotenv", lambda *a, **k: None)
    with pytest.raises(LLMConfigError, match="LLM_PROVIDER"):
        LLMConfig.from_env()
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    with pytest.raises(LLMConfigError, match="LLM_API_KEY"):
        LLMConfig.from_env()
    monkeypatch.setenv("LLM_API_KEY", "k")
    with pytest.raises(LLMConfigError, match="LLM_MODEL"):
        LLMConfig.from_env()
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("LLM_JSON_MODE", "false")
    monkeypatch.setenv("LLM_PRICE_INPUT_PER_MTOK", "3")
    c = LLMConfig.from_env()
    assert c.provider == "anthropic" and c.json_mode is False and c.price_input_per_mtok == 3.0 and c.price_output_per_mtok is None
    monkeypatch.setenv("LLM_PRICE_OUTPUT_PER_MTOK", "abc")
    with pytest.raises(LLMConfigError, match="number"):
        LLMConfig.from_env()


def test_secret_never_appears_in_repr_or_dump():
    c = cfg()
    assert "sk-test-secret" not in repr(c) and "sk-test-secret" not in str(c.model_dump())


def test_factory_selects_provider():
    assert isinstance(build_llm_client(cfg("openai")), OpenAICompatibleClient)
    assert isinstance(build_llm_client(cfg("anthropic")), AnthropicClient)


def test_cost_only_from_configured_prices_and_reported_tokens():
    assert estimate_cost_usd(1_000_000, 500_000, cfg(price_input_per_mtok=2.0, price_output_per_mtok=10.0)) == 7.0
    assert estimate_cost_usd(1000, 1000, cfg(price_input_per_mtok=2.0)) is None  # output price missing
    assert estimate_cost_usd(1000, 1000, cfg()) is None
    assert estimate_cost_usd(1000, 1000, None) is None


def test_mock_client_records_calls_and_accepts_text_or_response():
    m = MockLLMClient(lambda s, u: "hello")
    assert call(m).text == "hello" and m.calls == [("sys", "user")]
    m2 = MockLLMClient(lambda s, u: LLMResponse(text="x", usage=LLMUsage(1, 2)))
    assert call(m2).usage == LLMUsage(1, 2)
