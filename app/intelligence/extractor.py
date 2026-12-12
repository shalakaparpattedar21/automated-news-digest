"""LLM extraction for one StoryCluster: build bounded input, call the LLM, parse and validate its JSON.

Failure policy: every failure becomes an `ExtractionFailure` with a stable `code`; nothing is converted into an
empty successful result. Transient LLM errors are retried with backoff; malformed output gets a limited repair
re-prompt (`llm_repair_attempts`); everything else surfaces to the pipeline, which isolates it to this cluster.
"""
from __future__ import annotations

import asyncio
import json
import random
from dataclasses import dataclass
from typing import Awaitable, Callable

from pydantic import ValidationError

from app.config import Settings
from app.intelligence.llm_client import LLMClient, LLMError, LLMResponse
from app.intelligence.prompts import SYSTEM_PROMPT, build_repair_prompt, build_user_prompt
from app.intelligence.schemas import (
    ExtractionAdapter, IncludedArticle, InputInfo, OmittedArticle, SourceDoc,
)
from app.intelligence.textutil import is_syndicated_copy
from app.models.story import StoryCluster


class ExtractionFailure(Exception):
    def __init__(self, stage: str, code: str, detail: str | None = None):
        super().__init__(f"{stage}/{code}: {detail}" if detail else f"{stage}/{code}")
        self.stage, self.code, self.detail = stage, code, detail


class JSONParseError(ValueError):
    pass


@dataclass
class UsageTracker:
    """Run-wide LLM accounting. Token counts only ever come from provider-reported usage metadata."""
    requests: int = 0
    retries: int = 0
    repairs: int = 0
    responses: int = 0
    responses_with_usage: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def add_response(self, resp: LLMResponse) -> None:
        self.responses += 1
        u = resp.usage
        if u is not None and u.input_tokens is not None and u.output_tokens is not None:
            self.responses_with_usage += 1
            self.input_tokens += u.input_tokens
            self.output_tokens += u.output_tokens

    @property
    def usage_complete(self) -> bool:
        return self.responses > 0 and self.responses == self.responses_with_usage


@dataclass
class RawExtraction:
    extraction: object  # one of the schemas.Extraction union members
    docs: list[SourceDoc]
    input_info: InputInfo
    model: str | None
    repairs: int


def parse_json_object(text: str) -> dict:
    s = (text or "").strip().lstrip("﻿")
    if not s:
        raise JSONParseError("empty response")
    start = s.find("{")
    if start < 0:
        raise JSONParseError("no JSON object found in response")
    try:
        obj, _ = json.JSONDecoder().raw_decode(s[start:])  # tolerates code fences / trailing commentary
    except json.JSONDecodeError as exc:
        raise JSONParseError(f"invalid JSON: {exc.msg} at char {exc.pos}") from None
    if not isinstance(obj, dict):
        raise JSONParseError("top-level JSON value is not an object")
    return obj


def _cut(text: str, limit: int) -> str:
    """Truncate at a paragraph or sentence boundary near the limit when one exists."""
    if len(text) <= limit:
        return text
    window = text[:limit]
    for sep in ("\n", ". "):
        pos = window.rfind(sep, int(limit * 0.6))
        if pos > 0:
            return window[: pos + 1].rstrip()
    return window


def build_input(cluster: StoryCluster, s: Settings) -> tuple[list[SourceDoc], InputInfo, dict[str, str | None], dict[str, str]]:
    """Choose which article text goes to the LLM. Omissions and truncation are recorded in the returned InputInfo."""
    candidates: list = []
    omitted: list[OmittedArticle] = []
    for a in cluster.articles:  # Day 1 already sorted these best-first
        body = a.clean_text.strip()
        if not body:
            omitted.append(OmittedArticle(article_id=a.article_id, url=a.url, reason="empty_text"))
        elif len(candidates) >= s.llm_max_articles:
            omitted.append(OmittedArticle(article_id=a.article_id, url=a.url, reason="max_articles"))
        elif any(is_syndicated_copy(body, c.clean_text, s.syndication_similarity) for c in candidates):
            omitted.append(OmittedArticle(article_id=a.article_id, url=a.url, reason="syndicated_copy"))
        else:
            candidates.append(a)

    docs: list[SourceDoc] = []
    included: list[IncludedArticle] = []
    remaining = s.llm_max_input_chars
    for i, a in enumerate(candidates):
        body = a.clean_text.strip()
        share = remaining // (len(candidates) - i)  # unused budget flows to later articles
        sent = _cut(body, share)
        remaining -= len(sent)
        docs.append(SourceDoc(a.article_id, a.url, a.source_name, f"{a.title}\n{sent}"))
        included.append(IncludedArticle(article_id=a.article_id, url=a.url, chars_available=len(body),
                                        chars_sent=len(sent), truncated=len(sent) < len(body)))
    info = InputInfo(included=included, omitted=omitted,
                     chars_available=sum(x.chars_available for x in included),
                     chars_sent=sum(x.chars_sent for x in included),
                     truncated=any(x.truncated for x in included))
    by_id = {a.article_id: a for a in cluster.articles}
    dates = {d.article_id: (by_id[d.article_id].published_at.isoformat() if by_id[d.article_id].published_at else None) for d in docs}
    tsrc = {d.article_id: by_id[d.article_id].text_source for d in docs}
    return docs, info, dates, tsrc


def _summarize_validation(exc: ValidationError) -> str:
    return "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:5])


class Extractor:
    def __init__(self, client: LLMClient, settings: Settings, usage: UsageTracker | None = None,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, rng: random.Random | None = None):
        self.client = client
        self.s = settings
        self.usage = usage or UsageTracker()
        self._sleep = sleep
        self._rng = rng or random.Random()

    async def extract(self, cluster: StoryCluster) -> RawExtraction:
        s = self.s
        docs, info, dates, tsrc = build_input(cluster, s)
        if info.chars_sent < s.min_input_chars:
            raise ExtractionFailure("input", "no_source_text",
                                    f"{info.chars_sent} chars of article text available (minimum {s.min_input_chars}); LLM not called")
        user = build_user_prompt(cluster.cluster_id, docs, dates, tsrc)
        prompt, repairs = user, 0
        for attempt in range(s.llm_repair_attempts + 1):
            resp = await self._call(SYSTEM_PROMPT, prompt)
            print("\n[DEBUG GEMINI RESPONSE]")
            print("LENGTH:", len(resp.text))
            print("FULL RESPONSE:")
            print(repr(resp.text))
            print("[END DEBUG]\n")
            try:
                ext = ExtractionAdapter.validate_python(parse_json_object(resp.text))
                return RawExtraction(ext, docs, info, resp.model or self.client.model, repairs)
            except JSONParseError as exc:
                stage, code, err = "parse", "invalid_json", str(exc)
            except ValidationError as exc:
                stage, code, err = "validation", "schema_validation", _summarize_validation(exc)
            if attempt < s.llm_repair_attempts:
                repairs += 1
                self.usage.repairs += 1
                prompt = build_repair_prompt(user, resp.text, err)
                continue
            raise ExtractionFailure(stage, code, f"{err} (after {repairs} repair attempt(s))")
        raise AssertionError("unreachable")  # pragma: no cover

    async def _call(self, system: str, user: str) -> LLMResponse:
        s = self.s
        attempt = 0
        while True:
            attempt += 1
            self.usage.requests += 1
            try:
                resp = await self.client.complete(system, user, max_tokens=s.llm_max_output_tokens, temperature=0.0)
                self.usage.add_response(resp)
                return resp
            except LLMError as exc:
                if not exc.transient:
                    raise ExtractionFailure("llm", exc.code, exc.message or None) from None
                if attempt > s.llm_max_retries:
                    raise ExtractionFailure("llm", exc.code, f"transient error persisted after {attempt} attempts") from None
                if exc.retry_after is not None:
                    if exc.retry_after > s.llm_backoff_max:
                        raise ExtractionFailure("llm", exc.code, f"Retry-After {exc.retry_after:g}s exceeds limit") from None
                    delay = exc.retry_after
                else:
                    delay = min(s.llm_backoff_max, s.llm_backoff_base * 2 ** (attempt - 1)) * self._rng.uniform(0.5, 1.0)
                self.usage.retries += 1
                await self._sleep(delay)
