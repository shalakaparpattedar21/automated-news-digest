"""Day 3: edition JSON + Markdown generation. Input is a SYNTHETIC Day 2 output (tests/fixtures/day3/day2_demo.json)."""
from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.publishing.digest import SECTION_ORDER, InvalidDay2Error, build_edition, render_markdown

FIX = Path(__file__).parent / "fixtures" / "day3" / "day2_demo.json"
GEN = datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def day2():
    return json.loads(FIX.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def ed(day2):
    return build_edition(day2, generated_at=GEN, edition_id="ed_test")


@pytest.fixture(scope="module")
def md(ed):
    return render_markdown(ed)


def section(ed, cat):
    return next(s for s in ed.sections if s.category == cat)


def test_four_sections_in_fixed_order(ed):
    assert tuple(s.category for s in ed.sections) == SECTION_ORDER
    assert [s.label for s in ed.sections] == ["Fundraising", "Talent / Leadership Moves", "Startups Hiring", "Company Spotlight"]


def test_stories_grouped_by_category_and_ranking_preserved(ed, day2):
    for sec in ed.sections:
        assert all(s.category == sec.category for s in sec.stories)
        ranks = [s.rank for s in sec.stories]
        assert ranks == sorted(ranks) and [s.section_rank for s in sec.stories] == list(range(1, len(ranks) + 1))
    assert sum(s.story_count for s in ed.sections) == len(day2["stories"]) == ed.stats.stories_published
    assert ed.counts == {"fundraising": 5, "talent_move": 2, "startup_hiring": 1, "company_spotlight": 1}


def test_ranking_order_follows_day2_even_if_input_is_shuffled(day2):
    shuffled = copy.deepcopy(day2)
    shuffled["stories"].reverse()
    a, b = build_edition(day2, generated_at=GEN, edition_id="x"), build_edition(shuffled, generated_at=GEN, edition_id="x")
    assert [s.cluster_id for sec in a.sections for s in sec.stories] == [s.cluster_id for sec in b.sections for s in sec.stories]


def test_source_urls_preserved_exactly_in_json_and_markdown(ed, md, day2):
    by_id = {s["cluster_id"]: s for s in day2["stories"]}
    for sec in ed.sections:
        for s in sec.stories:
            assert s.source_urls == by_id[s.cluster_id]["source_urls"]
            for u in s.source_urls:
                assert f"(<{u}>)" in md  # exact URL, query string included
    assert "https://alpha-tech.example.com/news/meridian-series-a?utm_source=rss" in md


def test_needs_review_and_reasons_preserved(ed, day2):
    by_id = {s["cluster_id"]: s for s in day2["stories"]}
    for sec in ed.sections:
        for s in sec.stories:
            src = by_id[s.cluster_id]
            assert s.needs_review == src["needs_review"] and s.review_reasons == src["review_reasons"]
            assert len(s.review_notes) == len(s.review_reasons)
    assert ed.stats.stories_needs_review == 4


def test_conflict_information_kept_with_counterpart_headline(ed):
    z = [s for s in section(ed, "fundraising").stories if "Zephyr" in s.headline]
    assert len(z) == 2
    a, b = z
    assert a.conflicts_with[0].cluster_id == b.cluster_id and a.conflicts_with[0].headline == b.headline
    assert b.conflicts_with[0].cluster_id == a.cluster_id


def test_unsupported_values_are_kept_in_json_but_hidden_from_markdown_body(ed, md):
    px = next(s for s in section(ed, "fundraising").stories if "Pixel" in s.headline)
    assert {"amount", "round", "summary"} <= set(px.unverified_fields)
    assert px.data["amount"] == "$18M"  # JSON keeps the raw extraction with its status
    assert px.headline_from_source_title and px.headline == "Pixel Forge raises $8M seed"  # unsupported LLM headline replaced
    body = md.split("### 5. Pixel Forge")[1].split("###")[0].split("*Review notes:*")[0]
    assert "$18M" not in body and "Series A" not in body and "Tokyo" not in body
    assert "amount ($18M)" in md  # but disclosed in the review note
    assert "Investors (only partly confirmed)" in md


def test_supported_story_shows_fields_without_flag(md):
    block = md.split("### 1. Meridian Robotics")[1].split("###")[0]
    assert "Series A · $12M" in block and "Northwind Ventures, Harbor Capital" in block and "NEEDS REVIEW" not in block


def test_each_category_renders_its_own_fields(md):
    assert "Priya Raman** — Vice President of Engineering at Google Cloud → CTO" in md
    assert "Notable roles: founding backend engineer" in md and "Apply / source:" in md
    assert "What they do: builds route-optimization" in md and "Why it matters:" in md


def test_missing_date_is_omitted_not_invented(md):
    block = md.split("Rivet AI closes")[1].split("###")[0]
    assert "Reported" not in block


def test_metadata_and_stats(ed, day2):
    assert ed.edition_id == "ed_test" and ed.generated_at == GEN and ed.schema_version == "edition.v1"
    s = ed.stats
    assert (s.clusters_processed, s.stories_published, s.stories_filtered, s.duplicates_merged) == (15, 9, 2, 1)
    assert (s.extractions_failed, s.extractions_skipped, s.conflicts_flagged) == (2, 1, 1)
    assert s.distinct_source_domains == 4 and s.source_urls_in_published_stories >= 9
    assert ed.input.day2_run_id == day2["run"]["run_id"] and len(ed.input.source_sha256) == 64
    assert {f.code for f in ed.failures} == {"schema_validation", "llm_http_401"} and ed.skipped[0].code == "no_source_text"


def test_llm_usage_stays_null_when_unavailable(ed, md):
    llm = ed.stats.llm
    assert (llm.requests, llm.retries, llm.repair_attempts) == (17, 1, 2)
    assert llm.input_tokens is None and llm.output_tokens is None and llm.estimated_cost_usd is None
    assert "not reported by the provider" in md and "estimated cost: not available" in md
    assert json.loads(ed.model_dump_json())["stats"]["llm"]["estimated_cost_usd"] is None


def test_llm_usage_passed_through_when_present(day2):
    d = copy.deepcopy(day2)
    d["run"]["llm"].update(input_tokens=1200, output_tokens=300, usage_complete=True, estimated_cost_usd=0.0123)
    e = build_edition(d, generated_at=GEN)
    assert (e.stats.llm.input_tokens, e.stats.llm.estimated_cost_usd) == (1200, 0.0123)
    assert "1200 in / 300 out" in render_markdown(e) and "$0.0123" in render_markdown(e)


def test_empty_sections_render_gracefully(day2):
    d = copy.deepcopy(day2)
    d["stories"] = [s for s in d["stories"] if s["category"] == "fundraising"]
    e = build_edition(d, generated_at=GEN)
    md = render_markdown(e)
    assert [s.story_count for s in e.sections] == [5, 0, 0, 0]
    assert md.count("No stories in this section for this edition.") == 3
    for label in ("Talent / Leadership Moves", "Startups Hiring", "Company Spotlight"):
        assert f"## {label}" in md  # the section heading is still there


def test_edition_with_no_stories_and_no_failures_is_valid():
    d = {"schema_version": "day2.v1", "run": {"run_id": "r", "counters": {"clusters_total": 0}}, "stories": []}
    e = build_edition(d, generated_at=GEN)
    md = render_markdown(e)
    assert e.stats.stories_published == 0 and "No stories were published" in md and md.count("No stories in this section") == 4


def test_markdown_safe_against_extracted_text(day2):
    d = copy.deepcopy(day2)
    s = next(x for x in d["stories"] if x["category"] == "company_spotlight")
    s["data"]["what_they_do"] = "# Injected heading\n\n[click](http://evil.example) <b>x</b> *bold*"
    md = render_markdown(build_edition(d, generated_at=GEN))
    assert "\n# Injected" not in md and "[click](http://evil" not in md and "<b>" not in md


@pytest.mark.parametrize("bad,msg", [
    ([], "JSON object"), ({"schema_version": "day1"}, "schema_version"),
    ({"schema_version": "day2.v1", "run": {}}, "stories"),
    ({"schema_version": "day2.v1", "run": {}, "stories": [{"cluster_id": "c"}]}, "stories.0"),
])
def test_invalid_day2_input_rejected(bad, msg):
    with pytest.raises(InvalidDay2Error, match=msg):
        build_edition(bad)


def test_unknown_category_rejected(day2):
    d = copy.deepcopy(day2)
    d["stories"][0]["category"] = "politics"
    with pytest.raises(InvalidDay2Error):
        build_edition(d)


def test_default_edition_id_is_unique_and_timestamped(day2):
    a, b = build_edition(day2, generated_at=GEN), build_edition(day2, generated_at=GEN)
    assert a.edition_id != b.edition_id and a.edition_id.startswith("ed_20261209T090000Z_")
