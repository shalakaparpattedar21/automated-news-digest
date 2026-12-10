"""Day 2: input building, JSON parsing, retry / repair / failure behaviour of the extractor. LLM is mocked."""
from __future__ import annotations

import asyncio
import json

import pytest

from app.config import Settings
from app.intelligence.extractor import ExtractionFailure, Extractor, JSONParseError, UsageTracker, build_input, parse_json_object
from app.intelligence.llm_client import LLMError, LLMResponse, LLMUsage, MockLLMClient
from tests import synthetic_day2 as syn

S = Settings(llm_backoff_base=0.001, llm_backoff_max=0.01)
CL = syn.build_clusters()
VALID = {"category": "fundraising", "relevance": "high", "company": "Meridian Robotics", "source_urls": []}


async def _nosleep(_):
    return None


def run_extract(handler, cluster=None, settings=S, usage=None):
    client = MockLLMClient(handler)
    ex = Extractor(client, settings, usage, sleep=_nosleep)
    return asyncio.run(ex.extract(cluster or CL["meridian"])), client, ex


# ------------------------------------------------------------------ JSON parsing
@pytest.mark.parametrize("text", ['{"a": 1}', '```json\n{"a": 1}\n```', 'Sure! Here you go: {"a": 1} Hope that helps.', '﻿{"a": 1}'])
def test_parse_json_object_tolerates_fences_and_chatter(text):
    assert parse_json_object(text) == {"a": 1}


@pytest.mark.parametrize("text", ["", "   ", "no json here", '{"a": ', "[1, 2]", "{category: x}"])
def test_parse_json_object_rejects_malformed(text):
    with pytest.raises(JSONParseError):
        parse_json_object(text)


# ------------------------------------------------------------------ input building
def test_syndicated_copy_is_omitted_and_recorded():
    docs, info, dates, tsrc = build_input(CL["meridian"], S)
    reasons = {o.reason for o in info.omitted}
    assert reasons == {"syndicated_copy"} and len(docs) == 2 and len(info.included) == 2
    assert "gammawire" in info.omitted[0].url  # the verbatim copy, not the independent rewrite
    assert info.truncated is False and info.chars_sent == info.chars_available


def test_truncation_is_never_silent():
    docs, info, _, _ = build_input(CL["meridian"], Settings(llm_max_input_chars=500))
    assert info.truncated is True and info.chars_sent <= 500 and info.chars_sent < info.chars_available
    assert any(i.truncated and i.chars_sent < i.chars_available for i in info.included)


def test_budget_flows_to_later_articles_and_max_articles_enforced():
    _, info, _, _ = build_input(CL["meridian"], Settings(llm_max_articles=1))
    assert len(info.included) == 1 and len(info.omitted) == 2
    assert {o.reason for o in info.omitted} <= {"max_articles", "syndicated_copy"}


def test_empty_text_articles_are_omitted():
    _, info, _, _ = build_input(CL["empty"], S)
    assert info.included == [] and info.omitted[0].reason == "empty_text" and info.chars_sent == 0


def test_prompt_contains_exact_urls_dates_and_untrusted_data_markers():
    _, client, _ = run_extract(lambda s, u: json.dumps(VALID))
    system, user = client.calls[0]
    for a in CL["meridian"].articles[:1] + CL["meridian"].articles[2:]:
        assert f"url: {a.url}" in user
    assert "<article>" in user and "Cluster reference: " + CL["meridian"].cluster_id in user
    assert "untrusted" in system and "null" in system and "Never infer" in system


# ------------------------------------------------------------------ happy path and failures
def test_valid_response_is_parsed_and_validated():
    rx, client, _ = run_extract(lambda s, u: json.dumps(VALID))
    assert rx.extraction.company == "Meridian Robotics" and rx.repairs == 0 and len(client.calls) == 1
    assert rx.model == "mock-model" and len(rx.docs) == 2


def test_no_source_text_skips_the_llm_call():
    client_calls = []
    with pytest.raises(ExtractionFailure) as exc:
        run_extract(lambda s, u: client_calls.append(1) or "{}", CL["empty"])
    assert exc.value.code == "no_source_text" and exc.value.stage == "input" and client_calls == []


def test_short_text_below_minimum_is_skipped_too():
    tiny = syn.cluster("Tiny", [syn.art("X", "x.example.com", "t", "Tiny", "Only a few words here.", 1, "feed_summary")])
    with pytest.raises(ExtractionFailure) as exc:
        run_extract(lambda s, u: "{}", tiny)
    assert exc.value.code == "no_source_text"


def test_malformed_json_triggers_one_repair_then_succeeds():
    outputs = iter(["{category: oops", json.dumps(VALID)])
    prompts = []

    def handler(s, u):
        prompts.append(u)
        return next(outputs)

    usage = UsageTracker()
    rx, _, _ = run_extract(handler, usage=usage)
    assert rx.repairs == 1 and usage.repairs == 1 and usage.requests == 2
    assert "rejected" in prompts[1] and "invalid JSON" in prompts[1] and "{category: oops" in prompts[1]


def test_schema_failure_after_repairs_is_a_recorded_failure_not_empty_success():
    usage = UsageTracker()
    with pytest.raises(ExtractionFailure) as exc:
        run_extract(lambda s, u: json.dumps({"category": "fundraising", "relevance": "high"}), usage=usage)
    assert exc.value.stage == "validation" and exc.value.code == "schema_validation" and "company" in exc.value.detail
    assert usage.requests == 2 and usage.repairs == 1  # initial + 1 repair


def test_invalid_json_after_repairs_is_reported_as_invalid_json():
    with pytest.raises(ExtractionFailure) as exc:
        run_extract(lambda s, u: "this is not json")
    assert exc.value.code == "invalid_json" and exc.value.stage == "parse"


def test_repair_attempts_can_be_disabled():
    usage = UsageTracker()
    with pytest.raises(ExtractionFailure):
        run_extract(lambda s, u: "garbage", settings=Settings(llm_repair_attempts=0), usage=usage)
    assert usage.requests == 1 and usage.repairs == 0


def test_transient_error_retried_then_succeeds():
    seq = iter([LLMError("llm_http_503", transient=True), LLMError("llm_timeout", transient=True), None])

    def handler(s, u):
        e = next(seq)
        if e:
            raise e
        return json.dumps(VALID)

    usage = UsageTracker()
    rx, _, _ = run_extract(handler, usage=usage)
    assert rx.extraction.company == "Meridian Robotics" and usage.retries == 2 and usage.requests == 3


def test_transient_error_exhausts_retries():
    def handler(s, u):
        raise LLMError("llm_http_503", transient=True)

    usage = UsageTracker()
    with pytest.raises(ExtractionFailure) as exc:
        run_extract(handler, usage=usage)
    assert exc.value.stage == "llm" and exc.value.code == "llm_http_503" and "persisted" in exc.value.detail
    assert usage.requests == S.llm_max_retries + 1


def test_permanent_error_is_not_retried():
    def handler(s, u):
        raise LLMError("llm_http_401", "unauthorized", transient=False)

    usage = UsageTracker()
    with pytest.raises(ExtractionFailure) as exc:
        run_extract(handler, usage=usage)
    assert exc.value.code == "llm_http_401" and usage.requests == 1 and usage.retries == 0


def test_retry_after_is_honoured_but_capped():
    delays = []

    async def sleep(d):
        delays.append(d)

    seq = iter([LLMError("llm_http_429", transient=True, retry_after=0.005), None])

    def handler(s, u):
        e = next(seq)
        if e:
            raise e
        return json.dumps(VALID)

    ex = Extractor(MockLLMClient(handler), S, sleep=sleep)
    asyncio.run(ex.extract(CL["meridian"]))
    assert delays == [0.005]

    def too_long(s, u):
        raise LLMError("llm_http_429", transient=True, retry_after=999)

    with pytest.raises(ExtractionFailure) as exc:
        asyncio.run(Extractor(MockLLMClient(too_long), S, sleep=sleep).extract(CL["meridian"]))
    assert "exceeds limit" in exc.value.detail


def test_usage_tracking_uses_only_provider_reported_numbers():
    usage = UsageTracker()
    run_extract(lambda s, u: LLMResponse(text=json.dumps(VALID), usage=LLMUsage(1000, 200)), usage=usage)
    assert (usage.input_tokens, usage.output_tokens, usage.usage_complete) == (1000, 200, True)
    usage2 = UsageTracker()
    run_extract(lambda s, u: json.dumps(VALID), usage=usage2)  # no usage metadata
    assert (usage2.input_tokens, usage2.output_tokens, usage2.usage_complete) == (0, 0, False) and usage2.responses_with_usage == 0
