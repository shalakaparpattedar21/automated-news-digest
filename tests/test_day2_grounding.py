"""Day 2: grounding layer (pure Python, no LLM). Synthetic data only."""
from __future__ import annotations

from app.config import Settings
from app.intelligence.extractor import build_input
from app.intelligence.grounding import (
    SourceIndex, canonical_rounds, check_amount, check_name, check_role, check_round, expand_roles, ground_story, parse_amounts,
    resolve_url,
)
from app.intelligence.schemas import ExtractionAdapter
from app.intelligence.textutil import normalize_text
from tests import synthetic_day2 as syn

S = Settings()
CL = syn.build_clusters()


def ground(key, **fields):
    cl = CL[key]
    docs, info, _, _ = build_input(cl, S)
    base = {"relevance": "high", "source_urls": [cl.articles[0].url]}
    ext = ExtractionAdapter.validate_python({**base, **fields})
    return ground_story(ext, cl, docs, info, S), cl


def status(res, field):
    return next(c.status for c in res.report.checks if c.field == field)


def test_parse_amounts():
    a = parse_amounts("raised $12 million, then $1.5B and USD 300k; 2024 and 60 people ignored")
    assert sorted(x.value for x in a) == [300_000, 12_000_000, 1_500_000_000]


def test_rounds_and_role_aliases():
    assert "series a" in canonical_rounds(normalize_text("a Series A round"))
    assert "chief technology officer" in expand_roles(normalize_text("CTO"))


def test_supported_fundraising_story():
    res, _ = ground("meridian", category="fundraising", company="Meridian Robotics", round="Series A", amount="$12M",
                    investors=["Northwind Ventures", "Harbor Capital"])
    assert [status(res, f) for f in ("company", "round", "amount", "investors")] == ["supported"] * 4
    assert res.report.needs_review is False
    amt = next(c for c in res.report.checks if c.field == "amount")
    assert any("12 million" in e.snippet for e in amt.evidence)  # evidence copied from source text, not LLM words


def test_hallucinated_amount_round_and_investor_are_caught_per_field():
    res, _ = ground("pixel", category="fundraising", company="Pixel Forge", round="Series A", amount="$18M",
                    investors=["Harbor Capital", "Sequoia Capital"], summary="Raised $18M Series A in Berlin")
    assert status(res, "company") == "supported"
    assert status(res, "amount") == "unsupported" and status(res, "round") == "unsupported"
    assert status(res, "investors") in {"partial", "unsupported"} and status(res, "investors") != "supported"
    assert res.report.needs_review is True
    assert "field_unsupported:amount" in res.report.review_reasons and "field_unsupported:round" in res.report.review_reasons


def test_hallucinated_company_name_flags_identity():
    res, _ = ground("pixel", category="fundraising", company="Voxel Works", amount="$8M")
    assert status(res, "company") == "unsupported" and res.report.needs_review


def test_fabricated_quote_not_found():
    res, _ = ground("pixel", category="fundraising", company="Pixel Forge", amount="$8M",
                    evidence=[{"field": "amount", "quote": "closed an $18 million Series A", "source_url": CL["pixel"].articles[0].url}])
    assert any(r.startswith("evidence_quote_not_found") for r in res.report.review_reasons)


def test_missing_values_are_missing_not_unsupported():
    res, _ = ground("rivet", category="fundraising", company="Rivet AI", round="pre-seed", amount="$5M")
    assert status(res, "investors") == "missing" and status(res, "round") == "supported"


def test_talent_alias_cto_supported():
    res, _ = ground("beta", category="talent_move", person="Priya Raman", previous_role="VP Engineering", new_role="CTO")
    assert status(res, "new_role") == "supported" and status(res, "person") == "supported"


def test_talent_wrong_role_not_supported():
    res, _ = ground("beta", category="talent_move", person="Priya Raman", new_role="Chief Financial Officer")
    assert status(res, "new_role") != "supported"


def test_exact_url_preserved_and_invented_url_dropped():
    cl = CL["gamma"]
    good = cl.articles[0].url
    res, _ = ground("gamma", category="startup_hiring", company="Gamma Systems", stage="seed", apply_or_source_url=good)
    assert res.data["apply_or_source_url"] == good and res.source_urls == [good]
    res2, _ = ground("gamma", category="startup_hiring", company="Gamma Systems", apply_or_source_url="https://gamma.example.com/careers")
    assert res2.data.get("apply_or_source_url") is None
    assert res2.report.needs_review


def test_url_remapped_via_normalized_form_and_recorded():
    cl = CL["meridian"]
    tracked = cl.articles[0].url
    variant, note = resolve_url(tracked.split("?")[0] + "?utm_campaign=x", cl)
    assert variant == tracked and note  # remapped to the exact Day 1 URL; remap is recorded
    assert resolve_url("https://nowhere.example.com/x", cl)[0] is None


def test_no_valid_source_url_forces_review():
    cl = CL["orbit"]
    docs, info, _, _ = build_input(cl, S)
    ext = ExtractionAdapter.validate_python({"category": "company_spotlight", "relevance": "high", "company": "Orbit Freight",
                                             "source_urls": ["https://invented.example.com/a"]})
    res = ground_story(ext, cl, docs, info, S)
    assert "no_valid_source_url" in res.report.review_reasons and res.report.needs_review


def test_spotlight_freetext_requires_numbers_in_source():
    res, _ = ground("orbit", category="company_spotlight", company="Orbit Freight",
                    what_they_do="route-optimization software for trucking fleets", why_it_matters="cut deadhead miles by 40 percent")
    assert status(res, "what_they_do") != "unsupported"
    assert status(res, "why_it_matters") in {"unsupported", "partial"}  # '40' is not in the text


def test_truncation_adds_review_reason():
    cl = CL["meridian"]
    docs, info, _, _ = build_input(cl, Settings(llm_max_input_chars=500))
    ext = ExtractionAdapter.validate_python({"category": "fundraising", "relevance": "high", "company": "Meridian Robotics", "amount": "$99M", "source_urls": []})
    # truncation only matters when a claim could not be confirmed (it may sit in the omitted text)
    assert "input_truncated" in ground_story(ext, cl, docs, info, S).report.review_reasons


def test_scope_states_text_support_only():
    res, _ = ground("meridian", category="fundraising", company="Meridian Robotics")
    assert "verified" in res.report.scope.lower() or "source" in res.report.scope.lower()
