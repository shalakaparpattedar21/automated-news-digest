"""Provider-independent LLM interface.

Extraction code depends only on `LLMClient.complete()`. Providers are chosen with environment variables:

    LLM_PROVIDER   openai | anthropic     ("openai" = any OpenAI-compatible /chat/completions endpoint)
    LLM_API_KEY    secret (never logged, never in repr)
    LLM_MODEL      model name (required)
    LLM_BASE_URL   optional override (OpenAI-compatible gateways, local servers)
    LLM_JSON_MODE  true|false   request response_format=json_object (openai-compatible only; default true)
    LLM_PRICE_INPUT_PER_MTOK / LLM_PRICE_OUTPUT_PER_MTOK   optional USD prices; cost is only reported when set

HTTP adapters use httpx directly (no vendor SDK dependency). They are tested against mocked responses only;
they have not been exercised against the live APIs in this repository's test environment.
"""
from __future__ import annotations

import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel, SecretStr

TRANSIENT_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 529})


class LLMConfigError(ValueError):
    """Missing or invalid LLM configuration (reported to the user without a stack trace)."""


class LLMError(Exception):
    """A failed LLM call. `code` is a stable reason; `transient` decides whether the caller may retry."""

    def __init__(self, code: str, message: str = "", *, transient: bool = False, retry_after: float | None = None):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message
        self.transient = transient
        self.retry_after = retry_after


@dataclass(frozen=True)
class LLMUsage:
    input_tokens: int | None
    output_tokens: int | None


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model: str | None = None
    usage: LLMUsage | None = None  # None when the provider returned no usage metadata
    latency_s: float = 0.0


class LLMClient(ABC):
    provider: str = "unknown"
    model: str = "unknown"

    @abstractmethod
    async def complete(self, system: str, user: str, *, max_tokens: int, temperature: float = 0.0) -> LLMResponse: ...

    async def aclose(self) -> None:
        return None

    async def __aenter__(self) -> "LLMClient":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()


class LLMConfig(BaseModel):
    provider: str
    api_key: SecretStr
    model: str
    base_url: str | None = None
    json_mode: bool = True
    price_input_per_mtok: float | None = None
    price_output_per_mtok: float | None = None

    @classmethod
    def from_env(cls) -> "LLMConfig":
        load_dotenv()
        env = os.environ
        provider = (env.get("LLM_PROVIDER") or "").strip().lower()
        if provider not in ("openai", "anthropic"):
            raise LLMConfigError("LLM_PROVIDER must be set to 'openai' or 'anthropic' (see .env.example), or use --mock-llm")
        if not env.get("LLM_API_KEY"):
            raise LLMConfigError("LLM_API_KEY is not set")
        if not env.get("LLM_MODEL"):
            raise LLMConfigError("LLM_MODEL is not set")

        def _price(name: str) -> float | None:
            raw = env.get(name)
            if not raw:
                return None
            try:
                return float(raw)
            except ValueError as exc:
                raise LLMConfigError(f"{name} must be a number") from exc

        return cls(
            provider=provider, api_key=SecretStr(env["LLM_API_KEY"]), model=env["LLM_MODEL"],
            base_url=env.get("LLM_BASE_URL") or None,
            json_mode=env.get("LLM_JSON_MODE", "true").strip().lower() not in ("0", "false", "no"),
            price_input_per_mtok=_price("LLM_PRICE_INPUT_PER_MTOK"), price_output_per_mtok=_price("LLM_PRICE_OUTPUT_PER_MTOK"),
        )


def _retry_after(resp: httpx.Response) -> float | None:
    try:
        return max(0.0, float(resp.headers.get("retry-after", "")))
    except ValueError:
        return None


def _raise_for_status(resp: httpx.Response) -> None:
    if resp.status_code < 400:
        return
    transient = resp.status_code in TRANSIENT_STATUS
    raise LLMError(f"llm_http_{resp.status_code}", "provider returned an error status", transient=transient,
                   retry_after=_retry_after(resp))  # response body deliberately not included (may echo prompts)


class _HTTPClient(LLMClient):
    def __init__(self, cfg: LLMConfig, timeout: float, transport: httpx.AsyncBaseTransport | None):
        self.model = cfg.model
        self._cfg = cfg
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0), transport=transport)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _post(self, url: str, headers: dict, payload: dict) -> dict:
        try:
            resp = await self._http.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise LLMError("llm_timeout", type(exc).__name__, transient=True) from None
        except httpx.TransportError as exc:
            raise LLMError("llm_network_error", type(exc).__name__, transient=True) from None
        _raise_for_status(resp)
        try:
            body = resp.json()
        except ValueError:
            raise LLMError("llm_bad_response", "response body is not JSON") from None
        if not isinstance(body, dict):
            raise LLMError("llm_bad_response", "unexpected response shape")
        return body


class OpenAICompatibleClient(_HTTPClient):
    provider = "openai"

    def __init__(self, cfg: LLMConfig, timeout: float = 60.0, transport: httpx.AsyncBaseTransport | None = None):
        super().__init__(cfg, timeout, transport)
        self._url = (cfg.base_url or "https://api.openai.com/v1").rstrip("/") + "/chat/completions"

    async def complete(self, system: str, user: str, *, max_tokens: int, temperature: float = 0.0) -> LLMResponse:
        payload: dict = {"model": self.model, "temperature": temperature, "max_tokens": max_tokens,
                         "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if self._cfg.json_mode:
            payload["response_format"] = {"type": "json_object"}
        t0 = time.perf_counter()
        body = await self._post(self._url, {"Authorization": f"Bearer {self._cfg.api_key.get_secret_value()}"}, payload)
        try:
            text = body["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise LLMError("llm_bad_response", "missing choices[0].message.content") from None
        usage = None
        u = body.get("usage")
        if isinstance(u, dict) and isinstance(u.get("prompt_tokens"), int) and isinstance(u.get("completion_tokens"), int):
            usage = LLMUsage(u["prompt_tokens"], u["completion_tokens"])
        return LLMResponse(text=text, model=body.get("model") or self.model, usage=usage, latency_s=time.perf_counter() - t0)


class AnthropicClient(_HTTPClient):
    provider = "anthropic"

    def __init__(self, cfg: LLMConfig, timeout: float = 60.0, transport: httpx.AsyncBaseTransport | None = None):
        super().__init__(cfg, timeout, transport)
        self._url = (cfg.base_url or "https://api.anthropic.com").rstrip("/") + "/v1/messages"

    async def complete(self, system: str, user: str, *, max_tokens: int, temperature: float = 0.0) -> LLMResponse:
        payload = {"model": self.model, "max_tokens": max_tokens, "temperature": temperature, "system": system,
                   "messages": [{"role": "user", "content": user}]}
        headers = {"x-api-key": self._cfg.api_key.get_secret_value(), "anthropic-version": "2023-06-01"}
        t0 = time.perf_counter()
        body = await self._post(self._url, headers, payload)
        blocks = body.get("content")
        if not isinstance(blocks, list):
            raise LLMError("llm_bad_response", "missing content blocks")
        text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
        usage = None
        u = body.get("usage")
        if isinstance(u, dict) and isinstance(u.get("input_tokens"), int) and isinstance(u.get("output_tokens"), int):
            usage = LLMUsage(u["input_tokens"], u["output_tokens"])
        return LLMResponse(text=text, model=body.get("model") or self.model, usage=usage, latency_s=time.perf_counter() - t0)


class MockLLMClient(LLMClient):
    """Offline client for tests and demos. `handler(system, user)` returns text or an LLMResponse, or raises LLMError."""

    provider = "mock"

    def __init__(self, handler: Callable[[str, str], "str | LLMResponse"], model: str = "mock-model"):
        self.model = model
        self._handler = handler
        self.calls: list[tuple[str, str]] = []

    async def complete(self, system: str, user: str, *, max_tokens: int, temperature: float = 0.0) -> LLMResponse:
        self.calls.append((system, user))
        out = self._handler(system, user)
        return out if isinstance(out, LLMResponse) else LLMResponse(text=out, model=self.model)


def build_llm_client(cfg: LLMConfig, timeout: float = 60.0, transport: httpx.AsyncBaseTransport | None = None) -> LLMClient:
    if cfg.provider == "openai":
        return OpenAICompatibleClient(cfg, timeout, transport)
    if cfg.provider == "anthropic":
        return AnthropicClient(cfg, timeout, transport)
    raise LLMConfigError(f"unknown provider: {cfg.provider}")


def estimate_cost_usd(input_tokens: int, output_tokens: int, cfg: LLMConfig | None) -> float | None:
    """Cost from configured prices and *reported* token counts; None when either is unavailable. Never guessed."""
    if cfg is None or cfg.price_input_per_mtok is None or cfg.price_output_per_mtok is None:
        return None
    return round(input_tokens / 1e6 * cfg.price_input_per_mtok + output_tokens / 1e6 * cfg.price_output_per_mtok, 6)
