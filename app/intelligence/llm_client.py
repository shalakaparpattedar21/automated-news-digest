"""Provider-independent LLM interface.

Extraction code depends only on `LLMClient.complete()`. Providers are chosen with environment variables:

    LLM_PROVIDER   openai | anthropic | gemini   ("openai" = any OpenAI-compatible /chat/completions endpoint)
    LLM_API_KEY    secret (never logged, never in repr)
    LLM_MODEL      model name (required)
    Gemini uses its own variables instead:  GEMINI_API_KEY, GEMINI_MODEL (optional: GEMINI_THINKING_LEVEL | GEMINI_THINKING_BUDGET, GEMINI_OUTPUT_HEADROOM).
    For gemini-3.* models the thinking level defaults to "low" (extraction needs no deep reasoning); set GEMINI_THINKING_LEVEL=default to send nothing.
    If LLM_PROVIDER is unset and GEMINI_API_KEY is set, the provider is gemini.
    LLM_BASE_URL   optional override (OpenAI-compatible gateways, local servers)
    LLM_JSON_MODE  true|false   request response_format=json_object (openai-compatible only; default true)
    LLM_PRICE_INPUT_PER_MTOK / LLM_PRICE_OUTPUT_PER_MTOK   optional USD prices; cost is only reported when set

HTTP adapters use httpx directly (no vendor SDK dependency). They are tested against mocked responses only;
they have not been exercised against the live APIs in this repository's test environment.
"""
from __future__ import annotations

import os
import re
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
    output_tokens: int | None  # for Gemini this INCLUDES hidden thinking tokens (they are billed as output)
    thinking_tokens: int | None = None  # reported separately by Gemini when available; informational only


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
    thinking_budget: int | None = None  # gemini only: thinkingConfig.thinkingBudget (2.5-style models)
    thinking_level: str | None = None  # gemini only: thinkingConfig.thinkingLevel (3.x models): minimal|low|medium|high; None = model default
    output_headroom: int = 8192  # gemini only: extra maxOutputTokens for hidden thinking, which shares the output budget

    @classmethod
    def from_env(cls, environ: "dict[str, str] | None" = None) -> "LLMConfig":
        if environ is None and os.environ.get("DIGEST_NO_DOTENV") != "1":  # tests/CI set this so a developer's .env can never leak in
            load_dotenv()
        env = os.environ if environ is None else environ
        provider = (env.get("LLM_PROVIDER") or "").strip().lower()
        if not provider and env.get("GEMINI_API_KEY"):
            provider = "gemini"
        if provider not in ("openai", "anthropic", "gemini"):
            raise LLMConfigError("no LLM provider configured; see .env.example (GEMINI_API_KEY, or LLM_PROVIDER=openai|anthropic)")
        key_var, model_var = ("GEMINI_API_KEY", "GEMINI_MODEL") if provider == "gemini" else ("LLM_API_KEY", "LLM_MODEL")
        if not env.get(key_var):
            raise LLMConfigError(f"{key_var} is not set")
        if not env.get(model_var):
            raise LLMConfigError(f"{model_var} is not set")

        def _price(name: str) -> float | None:
            raw = env.get(name)
            if not raw:
                return None
            try:
                return float(raw)
            except ValueError as exc:
                raise LLMConfigError(f"{name} must be a number") from exc

        budget = None
        if provider == "gemini" and env.get("GEMINI_THINKING_BUDGET"):
            try:
                budget = int(env["GEMINI_THINKING_BUDGET"])
            except ValueError as exc:
                raise LLMConfigError("GEMINI_THINKING_BUDGET must be an integer") from exc

        level = (env.get("GEMINI_THINKING_LEVEL") or "").strip().lower() or None if provider == "gemini" else None
        if level is not None and level not in ("default", "minimal", "low", "medium", "high"):
            raise LLMConfigError("GEMINI_THINKING_LEVEL must be one of default, minimal, low, medium, high")
        if level is not None and level != "default" and budget is not None:
            raise LLMConfigError("set only one of GEMINI_THINKING_LEVEL and GEMINI_THINKING_BUDGET (Gemini 3 returns 400 for both)")
        if level is None and budget is None and provider == "gemini" and env[model_var].removeprefix("models/").startswith("gemini-3"):
            level = "low"  # Gemini 3 thinks by default and cannot fully disable it; "low" keeps extraction cheap and inside the budget
        if level == "default":
            level = None
        headroom = 8192
        if provider == "gemini" and env.get("GEMINI_OUTPUT_HEADROOM"):
            try:
                headroom = int(env["GEMINI_OUTPUT_HEADROOM"])
            except ValueError as exc:
                raise LLMConfigError("GEMINI_OUTPUT_HEADROOM must be an integer") from exc
            if not 0 <= headroom <= 60000:
                raise LLMConfigError("GEMINI_OUTPUT_HEADROOM must be between 0 and 60000")

        return cls(
            provider=provider, api_key=SecretStr(env[key_var]), model=env[model_var], thinking_budget=budget,
            thinking_level=level, output_headroom=headroom,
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

    def _check(self, resp: httpx.Response) -> None:
        _raise_for_status(resp)

    async def _post(self, url: str, headers: dict, payload: dict) -> dict:
        try:
            resp = await self._http.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise LLMError("llm_timeout", type(exc).__name__, transient=True) from None
        except httpx.TransportError as exc:
            raise LLMError("llm_network_error", type(exc).__name__, transient=True) from None
        self._check(resp)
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


_ENUM = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
_MAX_OUTPUT_CEILING = 65536  # documented max output tokens for gemini-3.5/3.6-flash
_RETRY_DELAY = re.compile(r"^(\d+(?:\.\d+)?)s$")
_BLOCKED_FINISH = frozenset({"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION", "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "LANGUAGE"})


def _safe_enum(v: object) -> str:
    """Only well-formed enum names (e.g. MAX_TOKENS) are ever echoed into errors; anything else is 'unknown'."""
    return v if isinstance(v, str) and _ENUM.match(v) else "unknown"


class GeminiClient(_HTTPClient):
    """Google Gemini via the public REST `models/{model}:generateContent` endpoint (no SDK dependency).

    The key is sent in the `x-goog-api-key` header, never in the URL, so it cannot leak through URL logging.
    Error bodies are never copied into exceptions; only enumerated status/reason codes (e.g. API_KEY_INVALID) are used.
    """

    provider = "gemini"

    def __init__(self, cfg: LLMConfig, timeout: float = 60.0, transport: httpx.AsyncBaseTransport | None = None):
        super().__init__(cfg, timeout, transport)
        self.model = cfg.model.removeprefix("models/")
        base = (cfg.base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        self._url = f"{base}/models/{self.model}:generateContent"

    def _check(self, resp: httpx.Response) -> None:
        if resp.status_code < 400:
            return
        status, reason, delay = None, None, None
        try:
            err = resp.json().get("error", {})
            status = err.get("status") if isinstance(err.get("status"), str) and _ENUM.match(err["status"]) else None
            for d in err.get("details") or []:
                if isinstance(d, dict):
                    if isinstance(d.get("reason"), str) and _ENUM.match(d["reason"]):
                        reason = d["reason"]
                    m = _RETRY_DELAY.match(d.get("retryDelay", "")) if isinstance(d.get("retryDelay"), str) else None
                    if m:
                        delay = float(m.group(1))
        except (ValueError, AttributeError):
            pass
        if resp.status_code in (401, 403) or reason in ("API_KEY_INVALID", "API_KEY_EXPIRED", "API_KEY_SERVICE_BLOCKED") or status == "UNAUTHENTICATED":
            raise LLMError("llm_auth_failed", "Gemini rejected the API key or the key lacks access; check GEMINI_API_KEY", transient=False)
        detail = " ".join(x for x in (f"status={status}" if status else "", f"reason={reason}" if reason else "") if x)
        raise LLMError(f"llm_http_{resp.status_code}", detail or "provider returned an error status",
                       transient=resp.status_code in TRANSIENT_STATUS, retry_after=delay if delay is not None else _retry_after(resp))

    async def complete(self, system: str, user: str, *, max_tokens: int, temperature: float = 0.0) -> LLMResponse:
        # Thinking models spend hidden "thought" tokens from the SAME maxOutputTokens budget (documented for Gemini 3), so the
        # visible-JSON budget alone gets cut off (finishReason=MAX_TOKENS). Headroom is added on top; the model's output limit
        # (65,536 tokens for gemini-3.5/3.6-flash) is the ceiling, so it is clamped.
        gen: dict = {"maxOutputTokens": min(max_tokens + self._cfg.output_headroom, _MAX_OUTPUT_CEILING)}
        if not self.model.startswith("gemini-3"):
            gen["temperature"] = temperature  # Google tells Gemini 3 callers to leave temperature at its default; others get ours
        if self._cfg.json_mode:
            gen["responseMimeType"] = "application/json"
        if self._cfg.thinking_budget is not None:
            gen["thinkingConfig"] = {"thinkingBudget": self._cfg.thinking_budget}
        elif self._cfg.thinking_level is not None:
            gen["thinkingConfig"] = {"thinkingLevel": self._cfg.thinking_level.upper()}  # REST enum, e.g. "LOW"
        payload = {"systemInstruction": {"parts": [{"text": system}]},
                   "contents": [{"role": "user", "parts": [{"text": user}]}], "generationConfig": gen}
        t0 = time.perf_counter()
        body = await self._post(self._url, {"x-goog-api-key": self._cfg.api_key.get_secret_value()}, payload)

        cands = body.get("candidates")
        if not isinstance(cands, list) or not cands or not isinstance(cands[0], dict):
            fb = body.get("promptFeedback")
            block = fb.get("blockReason") if isinstance(fb, dict) else None
            if block is not None:
                raise LLMError("llm_blocked", f"prompt blocked by provider ({_safe_enum(block)})")
            raise LLMError("llm_bad_response", "no candidates in response")
        cand = cands[0]
        finish = cand.get("finishReason")
        u = body.get("usageMetadata") if isinstance(body.get("usageMetadata"), dict) else {}

        # finishReason is checked BEFORE any text is returned: truncated or blocked output must never reach the JSON parser.
        if finish == "MAX_TOKENS":
            th = u.get("thoughtsTokenCount") if isinstance(u.get("thoughtsTokenCount"), int) else None
            raise LLMError("llm_truncated", "Gemini stopped at the output token limit before finishing the JSON"
                           + (f" ({th} tokens went to hidden thinking)" if th is not None else "")
                           + "; set GEMINI_THINKING_LEVEL=low (or GEMINI_THINKING_BUDGET) and/or raise GEMINI_OUTPUT_HEADROOM", transient=False)
        if finish in _BLOCKED_FINISH:
            raise LLMError("llm_blocked", f"response blocked by provider ({finish})")
        if finish != "STOP":
            raise LLMError("llm_bad_response", f"unexpected finishReason ({_safe_enum(finish)})")

        content = cand.get("content")
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list):
            raise LLMError("llm_bad_response", "candidate has no content parts")
        # Keep every normal text part in order; drop only parts explicitly flagged as thoughts (and non-text parts).
        text = "".join(p["text"] for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str) and p.get("thought") is not True)
        if not text.strip():
            raise LLMError("llm_bad_response", "candidate contained no text (finishReason=STOP)")

        # Usage is reported only from provider-supplied counts. Output = total - prompt, which covers thinking tokens (billed as
        # output). Without totalTokenCount, fall back to candidates + thoughts only if BOTH are present; otherwise None.
        usage = None
        pt, tt, ct, th = (u.get(k) if isinstance(u.get(k), int) else None
                          for k in ("promptTokenCount", "totalTokenCount", "candidatesTokenCount", "thoughtsTokenCount"))
        if pt is not None and tt is not None and tt >= pt:
            usage = LLMUsage(pt, tt - pt, th)
        elif pt is not None and ct is not None and th is not None:
            usage = LLMUsage(pt, ct + th, th)
        return LLMResponse(text=text, model=body.get("modelVersion") or self.model, usage=usage, latency_s=time.perf_counter() - t0)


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
    if cfg.provider == "gemini":
        return GeminiClient(cfg, timeout, transport)
    raise LLMConfigError(f"unknown provider: {cfg.provider}")


def estimate_cost_usd(input_tokens: int, output_tokens: int, cfg: LLMConfig | None) -> float | None:
    """Cost from configured prices and *reported* token counts; None when either is unavailable. Never guessed."""
    if cfg is None or cfg.price_input_per_mtok is None or cfg.price_output_per_mtok is None:
        return None
    return round(input_tokens / 1e6 * cfg.price_input_per_mtok + output_tokens / 1e6 * cfg.price_output_per_mtok, 6)