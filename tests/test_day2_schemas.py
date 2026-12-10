"""Day 2: LLM-facing Pydantic schemas (all four categories + off_topic). Synthetic data only."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.intelligence.schemas import CATEGORY_FIELDS, ExtractionAdapter

BASE = {"relevance": "high", "source_urls": ["https://a.example.com/x"]}


def parse(**kw):
    return ExtractionAdapter.validate_python({**BASE, **kw})


def test_fundraising_schema_all_fields():
    e = parse(category="fundraising", company="Acme Robotics", round="Series A", amount="$12M", investors=["Northwind", "Harbor"], summary="s")
    assert (e.company, e.round, e.amount, e.investors) == ("Acme Robotics", "Series A", "$12M", ["Northwind", "Harbor"])


def test_talent_schema():
    e = parse(category="talent_move", person="Priya Raman", previous_role="VP Engineering", new_role="CTO", summary="s")
    assert e.person == "Priya Raman" and e.new_role == "CTO"


def test_hiring_schema():
    e = parse(category="startup_hiring", company="Gamma", stage="seed", notable_roles=["backend engineer"], apply_or_source_url="https://a.example.com/x")
    assert e.notable_roles == ["backend engineer"]


def test_spotlight_schema():
    e = parse(category="company_spotlight", company="Orbit", what_they_do="routing", why_it_matters="margins")
    assert e.what_they_do == "routing"


def test_off_topic_needs_no_fields():
    assert parse(category="off_topic", relevance="none").category == "off_topic"


def test_category_field_lists_match_the_spec():
    assert CATEGORY_FIELDS["fundraising"] == ("company", "round", "amount", "investors", "summary")
    assert CATEGORY_FIELDS["talent_move"] == ("person", "previous_role", "new_role", "summary")
    assert CATEGORY_FIELDS["startup_hiring"] == ("company", "stage", "notable_roles", "apply_or_source_url")
    assert CATEGORY_FIELDS["company_spotlight"] == ("company", "what_they_do", "why_it_matters")


def test_missing_optional_fields_become_none_not_guesses():
    e = parse(category="fundraising", company="Acme")
    assert e.round is None and e.amount is None and e.investors == [] and e.summary is None


@pytest.mark.parametrize("junk", ["", "  ", "N/A", "n/a", "null", "None", "unknown", "Not specified", "undisclosed", "-"])
def test_null_like_strings_are_treated_as_missing(junk):
    e = parse(category="fundraising", company="Acme", amount=junk, round=junk)
    assert e.amount is None and e.round is None


def test_list_cleaning_dedupes_and_drops_empties():
    e = parse(category="fundraising", company="Acme", investors=["Northwind", "northwind", "", "N/A", " Harbor  Capital "])
    assert e.investors == ["Northwind", "Harbor Capital"]
    assert parse(category="fundraising", company="Acme", investors=None).investors == []
    assert parse(category="fundraising", company="Acme", investors="Northwind").investors == ["Northwind"]


@pytest.mark.parametrize("payload", [
    {"category": "fundraising"},                                   # required company missing
    {"category": "fundraising", "company": None},
    {"category": "fundraising", "company": "N/A"},                 # required field cannot be 'unknown'
    {"category": "talent_move"},                                   # person missing
    {"category": "startup_hiring", "company": ""},
    {"category": "company_spotlight"},
])
def test_required_identity_field_missing_is_a_validation_error(payload):
    with pytest.raises(ValidationError):
        parse(**payload)


def test_unknown_extra_keys_are_rejected():
    with pytest.raises(ValidationError) as exc:
        parse(category="fundraising", company="Acme", confidence=0.9)
    assert "Extra inputs" in str(exc.value)


def test_invalid_category_and_relevance_rejected():
    with pytest.raises(ValidationError):
        parse(category="politics")
    with pytest.raises(ValidationError):
        ExtractionAdapter.validate_python({"category": "off_topic", "relevance": "meh"})
    with pytest.raises(ValidationError):
        ExtractionAdapter.validate_python({"relevance": "high"})  # no category at all


def test_wrong_types_rejected_not_coerced():
    with pytest.raises(ValidationError):
        parse(category="fundraising", company=123)
    with pytest.raises(ValidationError):
        parse(category="fundraising", company="Acme", amount=12000000)  # amount must be the text as written
    with pytest.raises(ValidationError):
        parse(category="fundraising", company="Acme", investors=[1, 2])
    with pytest.raises(ValidationError):
        parse(category="fundraising", company="Acme", evidence=[{"field": "amount", "quote": ""}])


def test_evidence_items_validated():
    e = parse(category="fundraising", company="Acme", evidence=[{"field": "amount", "quote": "raised $12 million", "source_url": "https://a.example.com/x"}])
    assert e.evidence[0].field == "amount"
    with pytest.raises(ValidationError):
        parse(category="fundraising", company="Acme", evidence=[{"field": "amount", "quote": "x" * 801, "source_url": "u"}])
