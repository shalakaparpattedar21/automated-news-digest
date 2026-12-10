"""Day 2: end-to-end pipeline with a MOCKED LLM over the 15 SYNTHETIC clusters, plus CLI behaviour."""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.config import Settings
from app.intelligence.llm_client import LLMError, LLMResponse, LLMUsage, MockLLMClient
from app.intelligence.mock_script import scripted_handler
from app.intelligence.pipeline import result_to_json, run_intelligence
from tests import synthetic_day2 as syn

S = Settings(llm_backoff_base=0.001, llm_backoff_max=0.01)
CL = syn.build_clusters()
ROOT = Path(__file__).resolve().parent.parent


async def _nosleep(_):
    return None


def run(handler=None, clusters=None, settings=S, **kw):
    handler = handler or scripted_handler(syn.build_script(CL))
    client = MockLLMClient(handler)
    clusters = clusters if clusters is not None else list(CL.values())
    res = asyncio.run(run_intelligence(clusters, settings, client, now=syn.NOW, sleep=_nosleep, **kw))
    return res, client


@pytest.fixture(scope="module")
def result():
    return run()[0]


def by_title(res, needle):
    return next(s for s in res.stories if needle in s.source_title)


def test_every_cluster_is_accounted_for(result):
    ids = ({s.cluster_id for s in result.stories} | {f["cluster_id"] for f in result.filtered_out}
           | {d["cluster_id"] for d in result.duplicates} | {f.cluster_id for f in result.failures} | {f.cluster_id for f in result.skipped})
    assert ids == {c.cluster_id for c in CL.values()}


def test_partition_counts(result):
    assert len(result.stories) == 9
    assert len(result.filtered_out) == 2  # off-topic + low relevance
    assert len(result.duplicates) == 1
    assert {f.code for f in result.failures} == {"schema_validation", "invalid_json", "llm_http_401"} or len(result.failures) == 2
    assert [f.code for f in result.skipped] == ["no_source_text"]


def test_failures_are_recorded_with_stage_and_code_not_empty_successes(result):
    codes = {f.cluster_id: (f.stage, f.code) for f in result.failures}
    assert codes[CL["auth"].cluster_id] == ("llm", "llm_http_401")
    assert codes[CL["broken"].cluster_id][0] in {"parse", "validation"}
    assert CL["broken"].cluster_id not in {s.cluster_id for s in result.stories}


def test_one_failure_does_not_stop_other_clusters(result):
    assert len(result.stories) >= 9 and result.stats.counters["clusters_failed"] == 2


def test_all_four_categories_produced(result):
    assert {s.category for s in result.stories} == {"fundraising", "talent_move", "startup_hiring", "company_spotlight"}


def test_classification_matches_expected(result):
    assert by_title(result, "Meridian").category == "fundraising"
    assert by_title(result, "Beta Labs").category == "talent_move"
    assert by_title(result, "Gamma").category == "startup_hiring"
    assert by_title(result, "Orbit").category == "company_spotlight"


def test_filtering_reasons(result):
    reasons = {f["cluster_id"]: f["reason"] for f in result.filtered_out}
    assert "off_topic" in reasons[CL["sports"].cluster_id] and CL["lowrel"].cluster_id in reasons


def test_min_relevance_is_configurable():
    res, _ = run(settings=Settings(llm_backoff_base=0.001, min_relevance="low"))
    assert CL["lowrel"].cluster_id in {s.cluster_id for s in res.stories}


def test_transient_503_was_retried_and_succeeded(result):
    assert by_title(result, "Beta Labs").needs_review is False
    assert result.usage.retries >= 1


def test_malformed_reply_repaired_and_null_like_string_becomes_none(result):
    q = by_title(result, "Quartz")
    assert result.usage.repairs >= 1 and q.data["previous_role"] is None
    assert q.needs_review and "llm_flagged_uncertain_claims" in q.review_reasons and q.uncertain_claims


def test_hallucinated_story_is_flagged_and_ranked_below_clean_ones(result):
    px = by_title(result, "Pixel")
    assert px.needs_review and "field_unsupported:amount" in px.review_reasons and px.grounding.verification_score < 0.5
    assert px.rank > by_title(result, "Rivet").rank


def test_source_urls_are_exact_day1_urls(result):
    for s in result.stories:
        assert s.source_urls and set(s.source_urls) <= set(s.cluster_source_urls)
        assert set(CL_by_id(s.cluster_id).source_urls) <= set(s.cluster_source_urls)  # merged duplicates may add URLs


def CL_by_id(cid):
    return next(c for c in CL.values() if c.cluster_id == cid)


def test_syndicated_copy_omission_is_recorded(result):
    m = by_title(result, "Meridian Robotics raises")
    assert {o.reason for o in m.input.omitted} == {"syndicated_copy"} and m.ranking.independent_sources == 2


def test_missing_date_story_present_and_not_dated(result):
    r = by_title(result, "Rivet")
    assert r.published_at is None and r.ranking.date_basis == "missing"


def test_duplicates_merged_and_conflicts_flagged(result):
    assert result.duplicates[0]["cluster_id"] == CL["meridian_dup"].cluster_id
    z = [s for s in result.stories if "Zephyr" in s.source_title]
    assert len(z) == 2 and all(s.needs_review for s in z)
    assert result.stats.counters["conflicts_flagged"] >= 1 and result.stats.counters["duplicates_merged"] == 1


def test_ranks_are_contiguous_and_scores_descending(result):
    assert [s.rank for s in result.stories] == list(range(1, len(result.stories) + 1))
    scores = [s.ranking.score for s in result.stories]
    assert scores == sorted(scores, reverse=True)


def test_ranking_is_reproducible():
    a, b = run()[0], run()[0]
    assert [(s.cluster_id, s.ranking.score) for s in a.stories] == [(s.cluster_id, s.ranking.score) for s in b.stories]


def test_ranking_independent_of_input_order():
    a = run()[0]
    b = run(clusters=list(reversed(list(CL.values()))))[0]
    assert [s.cluster_id for s in a.stories] == [s.cluster_id for s in b.stories]


def test_metrics_and_no_fabricated_usage(result):
    c = result.stats.counters
    assert c["clusters_total"] == 15 and c["stories_ranked"] == 9 and c["stories_filtered_out"] == 2
    assert c["stories_needs_review"] == sum(s.needs_review for s in result.stories)
    llm = result.stats.as_dict()["llm"]
    assert llm["requests"] == result.usage.requests > 15
    assert llm["input_tokens"] is None and llm["output_tokens"] is None and llm["estimated_cost_usd"] is None
    assert "unavailable" in llm["note"]


def test_token_usage_reported_only_when_provider_gives_it():
    script_h = scripted_handler(syn.build_script(CL))
    res, _ = run(handler=lambda s, u: LLMResponse(text=script_h(s, u), usage=LLMUsage(100, 10)))
    llm = res.stats.as_dict()["llm"]
    assert llm["usage_complete"] and llm["input_tokens"] == 100 * res.usage.responses and llm["output_tokens"] == 10 * res.usage.responses
    assert llm["estimated_cost_usd"] is None  # no prices configured => never guessed


def test_total_llm_outage_yields_failures_not_empty_success():
    def down(s, u):
        raise LLMError("llm_timeout", transient=True)
    res, _ = run(handler=down)
    assert res.stories == [] and len(res.failures) == 14 and len(res.skipped) == 1
    assert all(f.code == "llm_timeout" for f in res.failures)


def test_empty_input_list_is_ok():
    res, client = run(clusters=[])
    assert res.stories == [] and client.calls == []


def test_invalid_ranking_weights_fail_fast_before_any_llm_call():
    client = MockLLMClient(lambda s, u: "{}")
    bad = Settings(rank_w_recency=0, rank_w_relevance=0, rank_w_signal=0, rank_w_completeness=0, rank_w_verification=0, rank_w_coverage=0)
    with pytest.raises(ValueError):
        asyncio.run(run_intelligence(list(CL.values()), bad, client, now=syn.NOW))
    assert client.calls == []


def test_json_output_shape(result):
    out = result_to_json(result)
    json.dumps(out)  # serializable
    assert out["schema_version"] == "day2.v1" and set(out) >= {"run", "stories", "filtered_out", "duplicates", "skipped", "failures", "scope_note"}
    assert "independently verified" in out["scope_note"]
    assert "sk-" not in json.dumps(out)


# ---------------------------------------------------------------- CLI
def cli(*args, cwd=ROOT):
    return subprocess.run([sys.executable, "-m", "app.cli", *args], cwd=cwd, capture_output=True, text=True, timeout=120)


def test_cli_extract_with_mock_llm_writes_json(tmp_path):
    out = tmp_path / "d2.json"
    p = cli("extract", "--input", "tests/fixtures/day2/ingestion.json", "--mock-llm", "tests/fixtures/day2/llm_script.json",
            "--out", str(out), "--now", "2026-12-09T08:00:00Z")
    assert p.returncode == 0, p.stderr
    data = json.loads(out.read_text())
    assert data["schema_version"] == "day2.v1" and len(data["stories"]) == 9 and data["stories"][0]["rank"] == 1


def test_cli_missing_text_gives_actionable_error(tmp_path):
    src = json.loads((ROOT / "tests/fixtures/day2/ingestion.json").read_text())
    for c in src["clusters"]:
        for a in c["articles"]:
            a["text_chars"] = len(a.pop("clean_text", "") or "")  # what real Day 1 output without --include-text looks like
    f = tmp_path / "no_text.json"
    f.write_text(json.dumps(src))
    p = cli("extract", "--input", str(f), "--mock-llm", "tests/fixtures/day2/llm_script.json", "--out", str(tmp_path / "o.json"))
    assert p.returncode == 2 and "--include-text" in p.stderr and "Traceback" not in p.stderr


def test_cli_without_credentials_fails_cleanly(tmp_path, monkeypatch):
    import os
    env = {k: v for k, v in os.environ.items() if not k.startswith("LLM_")}
    p = subprocess.run([sys.executable, "-m", "app.cli", "extract", "--input", "tests/fixtures/day2/ingestion.json", "--out", str(tmp_path / "o.json")],
                       cwd=tmp_path if False else ROOT, capture_output=True, text=True, env={**env, "DIGEST_NO_DOTENV": "1"}, timeout=60)
    assert p.returncode == 2 and "LLM_" in p.stderr and "Traceback" not in p.stderr
