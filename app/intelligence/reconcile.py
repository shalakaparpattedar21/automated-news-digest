"""Duplicate and conflicting extracted records.

Day 1 clustering is title-based and conservative, so two clusters can still describe one event ("Acme closes $12M" in
one cluster, "Acme raises $12 million Series A" in another). After ranking, stories are compared in rank order:

  same category + same entity (company / person), then
    fundraising  different funding rounds        -> different events (both kept, nothing flagged)
                 same/unknown round, same amount -> duplicate: merged into the higher-ranked story
                 same/unknown round, different amounts -> CONFLICT: both kept, both flagged for review
    talent       different new roles             -> CONFLICT (both kept, flagged)
                 otherwise                       -> duplicate
    hiring / spotlight: one story per company     -> duplicate

A merged duplicate is not discarded: its cluster id and URLs are attached to the surviving story and it is listed
under `duplicates` in the output.
"""
from __future__ import annotations

import math

from app.intelligence.grounding import canonical_rounds, expand_roles, parse_amounts, strip_corp_suffix
from app.intelligence.schemas import ExtractedStory
from app.intelligence.textutil import normalize_text


def _entity(st: ExtractedStory) -> str | None:
    name = st.data.get("company") or st.data.get("person")
    return strip_corp_suffix(normalize_text(name)) if name else None


def _amount(st: ExtractedStory) -> float | None:
    p = parse_amounts(st.data.get("amount") or "")
    return p[0].value if p else None


def _compare(a: ExtractedStory, b: ExtractedStory) -> str:
    if a.category == "fundraising":
        ra, rb = canonical_rounds(normalize_text(a.data.get("round") or "")), canonical_rounds(normalize_text(b.data.get("round") or ""))
        if ra and rb and ra.isdisjoint(rb):
            return "different_event"
        aa, ab = _amount(a), _amount(b)
        if aa is not None and ab is not None and not math.isclose(aa, ab, rel_tol=1e-6):
            return "conflict"
        return "duplicate"
    if a.category == "talent_move":
        na, nb = a.data.get("new_role"), b.data.get("new_role")
        if na and nb and expand_roles(normalize_text(na)) != expand_roles(normalize_text(nb)):
            return "conflict"
    return "duplicate"


def _flag(st: ExtractedStory, other: str) -> None:
    reason = f"conflicting_record:{other}"
    if reason not in st.review_reasons:
        st.review_reasons = sorted(st.review_reasons + [reason])
    st.needs_review = True


def reconcile(ranked: list[ExtractedStory]) -> tuple[list[ExtractedStory], list[dict], int]:
    kept: list[ExtractedStory] = []
    duplicates: list[dict] = []
    conflicts = 0
    for st in ranked:  # highest rank first, so the survivor of a duplicate pair is always the better story
        ent = _entity(st)
        merged = False
        if ent:
            for k in kept:
                if k.category != st.category or _entity(k) != ent:
                    continue
                verdict = _compare(k, st)
                if verdict == "different_event":
                    continue
                if verdict == "conflict":
                    _flag(k, st.cluster_id)
                    _flag(st, k.cluster_id)
                    conflicts += 1
                    continue
                k.duplicate_cluster_ids.append(st.cluster_id)
                k.cluster_source_urls += [u for u in st.cluster_source_urls if u not in k.cluster_source_urls]
                k.source_urls += [u for u in st.source_urls if u not in k.source_urls]
                duplicates.append({"cluster_id": st.cluster_id, "source_title": st.source_title, "duplicate_of": k.cluster_id,
                                   "category": st.category, "reason": f"same {st.category} record for '{ent}'"})
                merged = True
                break
        if not merged:
            kept.append(st)
    return kept, duplicates, conflicts
