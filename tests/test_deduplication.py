from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from app.config import Settings
from app.deduplication.clusterer import cluster_articles, exact_dedup
from app.ingestion.normalizer import build_article

BASE = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)  # safely in the past (future dates are discarded)
LEAD_A = ("Acme Robotics, a San Francisco startup building warehouse automation software, said on Tuesday that it has "
          "raised $12 million in a Series A round led by Northwind Ventures.")
LEAD_B = ("Warehouse automation startup Acme Robotics closed a $12 million Series A round led by Northwind Ventures, "
          "the company said on Tuesday.")


def art(n, title, source="Alpha", hours=0.0, text="", url=None, dated=True):
    return build_article(
        title=title, url=url or f"https://{source.lower()}.example.com/p/{n}",
        published_at=(BASE + timedelta(hours=hours)) if dated else None,
        source_name=source, clean_text=text, text_source="full_article" if text else "none",
    )


def titles(result):
    return sorted(sorted(a.title for a in c.articles) for c in result.clusters)


# ------------------------------------------------------------------ exact URL stage
def test_exact_url_dedup_with_tracking_www_http_variants():
    arts = [
        art(1, "Acme raises $12M Series A", url="https://alpha.example.com/p/1?utm_source=rss&fbclid=x"),
        art(2, "Acme raises $12M Series A", url="http://www.alpha.example.com/p/1/", text="Longer body text " * 20),
        art(3, "Unrelated story about weather patterns", url="https://alpha.example.com/p/3"),
    ]
    unique, dropped = exact_dedup(arts)
    assert len(unique) == 2 and sum(len(v) for v in dropped.values()) == 1
    kept = next(a for a in unique if a.normalized_url.endswith("/p/1"))
    assert kept.has_full_text  # the richer record wins

    res = cluster_articles(arts, Settings())
    assert res.stats.exact_duplicates_removed == 1
    merged = next(c for c in res.clusters if c.n_exact_duplicates_merged)
    assert merged.matching_method == "exact_url" and len(merged.source_urls) == 2


# ------------------------------------------------------------------ similarity stage
def test_reworded_headlines_from_two_sources_cluster_with_explanation():
    arts = [
        art(1, "Acme Robotics raises $12M in Series A funding", "Alpha", 0),
        art(2, "Acme Robotics raises $12 million Series A", "Beta", 3),
        art(3, "Zenith Biotech opens new lab in Boston", "Gamma", 2),
    ]
    res = cluster_articles(arts, Settings())
    assert len(res.clusters) == 2
    c = next(c for c in res.clusters if c.n_articles == 2)
    assert c.matching_method == "title_fuzzy" and c.similarity_score >= 85
    assert set(c.source_names) == {"Alpha", "Beta"} and len(c.source_urls) == 2
    assert c.cluster_id.startswith("c_") and c.canonical_title and "similarity" in c.reason
    assert len(c.links) == 1 and c.links[0].method == "title_fuzzy"


def test_borderline_title_confirmed_by_lead_text():
    a = art(1, "Acme Robotics raises $12M Series A led by Northwind Ventures", "Alpha", 0, LEAD_A)
    b = art(2, "Northwind Ventures leads $12M Series A round in Acme Robotics", "Beta", 2, LEAD_B)
    res = cluster_articles([a, b], Settings())
    assert len(res.clusters) == 1 and res.clusters[0].matching_method == "title_fuzzy+lead"
    # without lead text the same pair still merges, but via independent structured evidence (names+amount+round+event)
    res = cluster_articles([art(1, a.title, "Alpha", 0), art(2, b.title, "Beta", 2)], Settings())
    assert len(res.clusters) == 1 and res.clusters[0].matching_method == "structured_evidence"
    assert "amount=" in res.clusters[0].reason and "round=" in res.clusters[0].reason


def test_company_overlap_alone_is_not_structured_evidence():
    """Same company + same event word but no shared amount/round and different wording: must stay separate."""
    arts = [art(1, "Acme Robotics raises capital to expand warehouse pilots", "Alpha"),
            art(2, "Why investors keep backing Acme Robotics this winter", "Beta")]
    res = cluster_articles(arts, Settings())
    assert len(res.clusters) == 2


def test_same_company_different_funding_amount_not_merged():
    res = cluster_articles([art(1, "Acme Robotics raises $10M seed round", "Alpha"), art(2, "Acme Robotics raises $50M seed round", "Beta")], Settings())
    assert len(res.clusters) == 2 and res.stats.pairs_vetoed == 1


def test_same_company_different_round_not_merged():
    res = cluster_articles([art(1, "Acme Robotics raises Series A funding", "Alpha"), art(2, "Acme Robotics raises Series B funding", "Beta")], Settings())
    assert len(res.clusters) == 2


def test_same_company_different_event_not_merged():
    res = cluster_articles([art(1, "Acme Robotics raises $12M Series A", "Alpha"), art(2, "Acme Robotics hires former Google VP as CTO", "Beta")], Settings())
    assert len(res.clusters) == 2


def test_different_companies_same_headline_template_not_merged():
    arts = [art(1, "Acme Robotics hires new chief technology officer", "Alpha"), art(2, "Zenith Biotech hires new chief technology officer", "Beta"),
            art(3, "Acme raises $12M Series A", "Gamma"), art(4, "Zenith raises $12M Series A", "Delta")]
    assert len(cluster_articles(arts, Settings()).clusters) == 4


def test_time_window_separates_recurring_headlines_but_missing_dates_are_allowed():
    far = cluster_articles([art(1, "Acme Robotics raises $12M Series A", "Alpha", 0), art(2, "Acme Robotics raises $12M Series A", "Beta", 24 * 10)], Settings())
    assert len(far.clusters) == 2
    nodate = cluster_articles([art(1, "Acme Robotics raises $12M Series A", "Alpha", 0), art(2, "Acme Robotics raises $12M Series A", "Beta", dated=False)], Settings())
    assert len(nodate.clusters) == 1  # unknown date: do not discard evidence, title evidence decides


def test_short_titles_never_fuzzy_matched():
    res = cluster_articles([art(1, "Weekly roundup", "Alpha"), art(2, "Weekly roundup", "Beta")], Settings())
    assert len(res.clusters) == 2


# ------------------------------------------------------------------ clustering edge cases
def test_transitive_chain_is_blocked_by_guard():
    """A~B (60h apart) and B~C (60h apart) but A and C are 120h apart: single-linkage would merge all three."""
    t = "Acme Robotics raises $12M Series A"
    arts = [art(1, t, "Alpha", 0), art(2, t, "Beta", 60), art(3, t, "Gamma", 120)]
    res = cluster_articles(arts, Settings())
    assert sorted(c.n_articles for c in res.clusters) == [1, 2]
    assert res.stats.merges_blocked_by_guard == 1 and res.blocked_merges
    assert "outside_time_window" in res.blocked_merges[0]["blocked_because"]


def test_max_cluster_size_respected():
    arts = [art(i, "Acme Robotics raises $12M Series A", f"S{i}", i) for i in range(6)]
    res = cluster_articles(arts, Settings(max_cluster_size=3))
    assert max(c.n_articles for c in res.clusters) <= 3 and res.stats.merges_blocked_by_size >= 1


def test_empty_and_single_input():
    assert cluster_articles([], Settings()).clusters == []
    one = cluster_articles([art(1, "Acme Robotics raises $12M Series A")], Settings())
    assert len(one.clusters) == 1 and one.clusters[0].matching_method == "singleton" and one.clusters[0].similarity_score is None


def test_deterministic_regardless_of_input_order():
    arts = [art(1, "Acme Robotics raises $12M in Series A funding", "Alpha", 0), art(2, "Acme Robotics raises $12 million Series A", "Beta", 3),
            art(3, "Zenith Biotech opens new lab in Boston", "Gamma", 2), art(4, "Zenith Biotech opens a new lab in Boston", "Delta", 5),
            art(5, "Acme Robotics hires former Google VP as CTO", "Alpha", 9)]
    ref = cluster_articles(arts, Settings())
    for seed in range(5):
        shuffled = arts[:]
        random.Random(seed).shuffle(shuffled)
        out = cluster_articles(shuffled, Settings())
        assert [c.cluster_id for c in out.clusters] == [c.cluster_id for c in ref.clusters]
        assert [c.canonical_title for c in out.clusters] == [c.canonical_title for c in ref.clusters]


def test_blocking_matches_naive_baseline_on_mixed_set():
    """Blocking must not lose matches on a realistic mix (accuracy parity with all-pairs)."""
    rng = random.Random(7)
    companies = ["Acme Robotics", "Zenith Biotech", "Northwind Labs", "Orbit Freight", "Pixel Forge", "Quartz Health", "Rivet AI", "Sable Energy"]
    arts, n = [], 0
    for c in companies:
        for tmpl in ("{c} raises $%dM Series A", "{c} raises $%d million Series A", "{c} hires new chief technology officer"):
            n += 1
            title = tmpl.format(c=c) % ((5 + len(c)) if "%d" in tmpl else ())
            arts.append(art(n, title, f"Src{n % 4}", rng.randint(0, 40)))
    blocked = cluster_articles(arts, Settings(), blocking=True)
    naive = cluster_articles(arts, Settings(), blocking=False)
    assert blocked.matched_pairs == naive.matched_pairs
    assert blocked.stats.pairs_evaluated < naive.stats.pairs_evaluated


def test_blocking_counts_common_tokens_toward_shared_requirement():
    """Regression (found by the benchmark): a common token like 'Robotics' exceeds the posting cap at scale.
    It must not be a candidate generator, but must still count as a shared token, or recall collapses."""
    cfg = Settings(max_posting_size=5)
    filler = [art(100 + i, f"Zorb{i} Robotics unveils gadget number {i}", f"S{i}", i) for i in range(12)]  # make 'robotics' common
    pair = [art(1, "Acme Robotics raises $12M Series A", "Alpha", 0), art(2, "Acme Robotics raises $12 million Series A", "Beta", 1)]
    blocked = cluster_articles(filler + pair, cfg, blocking=True)
    naive = cluster_articles(filler + pair, cfg, blocking=False)
    assert blocked.matched_pairs == naive.matched_pairs and len(blocked.matched_pairs) == 1
