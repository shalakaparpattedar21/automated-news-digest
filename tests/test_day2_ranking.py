"""Day 2: deterministic ranking + reconciliation. Synthetic data only."""
from __future__ import annotations

import copy
from datetime import timedelta

import pytest

from app.config import Settings
from app.intelligence.extractor import build_input
from app.intelligence.grounding import ground_story
from app.intelligence.ranking import count_independent_sources, normalized_weights, rank_stories, score_story
from app.intelligence.reconcile import reconcile
from app.intelligence.schemas import ExtractedStory, ExtractionAdapter
from tests import synthetic_day2 as syn

S = Settings()
NOW = syn.NOW
CL = syn.build_clusters()


def story(key, relevance="high", cluster=None, **fields):
    cl = cluster or CL[key]
    docs, info, _, _ = build_input(cl, S)
    ext = ExtractionAdapter.validate_python({"relevance": relevance, "source_urls": [], **fields})
    g = ground_story(ext, cl, docs, info, S)
    return ExtractedStory(cluster_id=cl.cluster_id, category=ext.category, category_label=ext.category, headline=None,
                          source_title=cl.canonical_title, data=g.data, source_urls=g.source_urls,
                          cluster_source_urls=cl.source_urls, published_at=min((a.published_at for a in cl.articles if a.published_at), default=None),
                          relevance=ext.relevance, needs_review=g.report.needs_review, review_reasons=g.report.review_reasons,
                          grounding=g.report, input=info)


def comp(st, name):
    return next(c for c in st.ranking.components if c.name == name)


def test_weights_normalized_and_invalid_rejected():
    assert sum(normalized_weights(S).values()) == pytest.approx(1.0)
    with pytest.raises(Exception):
        normalized_weights(Settings(rank_w_recency=0, rank_w_relevance=0, rank_w_signal=0, rank_w_completeness=0, rank_w_verification=0, rank_w_coverage=0))


def test_breakdown_sums_to_score_and_is_recorded():
    st = story("orbit", category="company_spotlight", company="Orbit Freight", what_they_do="route-optimization software", why_it_matters="thin margins")
    rank_stories([st], {st.cluster_id: CL["orbit"]}, S, NOW)
    b = st.ranking
    assert {c.name for c in b.components} == {"recency", "relevance", "signal", "completeness", "verification", "coverage"}
    assert b.score == pytest.approx(sum(c.contribution for c in b.components), abs=1e-4)
    assert b.reference_time == NOW and b.date_basis == "earliest_article_date"


def test_recency_newer_story_scores_higher_with_same_other_inputs():
    new = story("orbit", category="company_spotlight", company="Orbit Freight")
    old_cl = copy.deepcopy(CL["orbit"])
    old_cl.articles[0].published_at = NOW - timedelta(days=10)
    old = story("orbit", cluster=old_cl, category="company_spotlight", company="Orbit Freight")
    rank_stories([new], {new.cluster_id: CL["orbit"]}, S, NOW)
    rank_stories([old], {old.cluster_id: old_cl}, S, NOW)
    assert comp(new, "recency").value > comp(old, "recency").value
    assert comp(old, "recency").value < 0.05


def test_missing_date_gets_neutral_score_and_is_not_invented():
    st = story("rivet", category="fundraising", company="Rivet AI")
    rank_stories([st], {st.cluster_id: CL["rivet"]}, S, NOW)
    assert st.published_at is None and st.ranking.date_basis == "missing"
    assert comp(st, "recency").value == S.rank_missing_date_score
    assert "not guessed" in comp(st, "recency").detail


def test_relevance_and_completeness_components():
    hi = story("orbit", relevance="high", category="company_spotlight", company="Orbit Freight", what_they_do="x", why_it_matters="y")
    lo = story("orbit", relevance="medium", category="company_spotlight", company="Orbit Freight")
    rank_stories([hi, lo], {hi.cluster_id: CL["orbit"]}, S, NOW)
    assert comp(hi, "relevance").value > comp(lo, "relevance").value
    assert comp(hi, "completeness").value == 1.0 and comp(lo, "completeness").value == pytest.approx(1 / 3, abs=1e-3)


def test_syndicated_copy_does_not_count_as_independent_source():
    n, groups, reasons = count_independent_sources(CL["meridian"], S)
    assert n == 2 and reasons  # 3 articles: alpha + verbatim gammawire copy => 1, plus beta news => 2
    n2, _, _ = count_independent_sources(CL["gamma"], S)
    assert n2 == 1


def test_same_domain_articles_not_independent():
    a1 = syn.art("A", "same.example.com", "x1", "T", syn.ORBIT, 5)
    a2 = syn.art("B", "www.same.example.com", "x2", "T2", syn.GAMMA, 5)
    assert count_independent_sources(syn.cluster("T", [a1, a2]), S)[0] == 1


def test_verification_dominates_hallucinated_vs_clean_story():
    bad = story("pixel", category="fundraising", company="Pixel Forge", round="Series A", amount="$18M", investors=["Sequoia Capital"])
    good = story("rivet", category="fundraising", company="Rivet AI", round="pre-seed", amount="$5M", investors=["Quartz Angels"])
    r = rank_stories([bad, good], {bad.cluster_id: CL["pixel"], good.cluster_id: CL["rivet"]}, S, NOW)
    assert r[0] is good and comp(bad, "verification").value < comp(good, "verification").value


def test_tie_break_is_deterministic_and_input_order_independent():
    def make(order):
        sts = []
        for i, cid in enumerate(order):
            cl = copy.deepcopy(CL["orbit"])
            cl.cluster_id = cid
            sts.append(story("orbit", cluster=cl, category="company_spotlight", company="Orbit Freight"))
        return rank_stories(sts, {s.cluster_id: s for s in []} or {cid: _cl(cid) for cid in order}, S, NOW)

    def _cl(cid):
        cl = copy.deepcopy(CL["orbit"])
        cl.cluster_id = cid
        return cl

    a = [s.cluster_id for s in make(["c_b", "c_a", "c_c"])]
    b = [s.cluster_id for s in make(["c_c", "c_b", "c_a"])]
    assert a == b == ["c_a", "c_b", "c_c"]


def test_dated_wins_tie_over_undated():
    dated = story("orbit", category="company_spotlight", company="Orbit Freight")
    cl = copy.deepcopy(CL["orbit"])
    cl.cluster_id = "c_a_undated"
    cl.articles[0].published_at = None
    und = story("orbit", cluster=cl, category="company_spotlight", company="Orbit Freight")
    s2 = Settings(rank_missing_date_score=1.0)  # force identical recency so the score ties exactly
    dated.published_at = NOW
    cl0 = copy.deepcopy(CL["orbit"]); cl0.articles[0].published_at = NOW
    r = rank_stories([und, dated], {und.cluster_id: cl, dated.cluster_id: cl0}, s2, NOW)
    assert r[0] is dated


def test_reconcile_duplicate_conflict_and_distinct_rounds():
    m = story("meridian", category="fundraising", company="Meridian Robotics", round="Series A", amount="$12M")
    d = story("meridian_dup", category="fundraising", company="Meridian Robotics", round="Series A", amount="$12M")
    z1 = story("zephyr1", category="fundraising", company="Zephyr Bio", round="Series A", amount="$20M")
    z2 = story("zephyr2", category="fundraising", company="Zephyr Bio", round="Series A", amount="$25M")
    seed = story("rivet", category="fundraising", company="Meridian Robotics", round="Seed", amount="$3M")
    ranked = rank_stories([m, d, z1, z2, seed], {s.cluster_id: c for s, c in zip([m, d, z1, z2, seed], [CL["meridian"], CL["meridian_dup"], CL["zephyr1"], CL["zephyr2"], CL["rivet"]])}, S, NOW)
    kept, dups, conflicts = reconcile(ranked)
    ids = {s.cluster_id for s in kept}
    assert len(dups) == 1 and conflicts >= 1
    assert m.cluster_id in ids and d.cluster_id not in ids and seed.cluster_id in ids  # different round = different event
    assert d.cluster_id in m.duplicate_cluster_ids
    assert z1.cluster_id in ids and z2.cluster_id in ids  # conflicts kept, flagged
    assert z1.needs_review and z2.needs_review and any("conflict" in r for r in z1.review_reasons)
