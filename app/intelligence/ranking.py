"""Transparent, deterministic ranking.

score = sum(weight_i * component_i) with weights normalized to sum to 1; every component is in [0, 1] and is
recorded with its weight, contribution and a plain-language detail, so "why is A above B" is answerable from the output.

Components
  recency       0.5 ** (age_hours / half_life) from the EARLIEST article date in the cluster (first report; a later
                republication must not make a story look fresher). No date => neutral `rank_missing_date_score`, flagged.
  relevance     LLM-judged fit: high 1.0, medium 0.6, low 0.2, none 0.
  signal        text quality: 0.6 * best text source (full article > feed content > summary) + 0.4 * min(1, chars sent / 1500)
  completeness  share of the category's schema fields that ended up populated
  verification  grounding verification_score (share of checked fields supported by the source text)
  coverage      (independent_sources - 1) / (cap - 1), capped at 1. Copies and same-publisher pieces are NOT independent.

Determinism: ties are broken by (has date, newer date first, cluster_id). `now` is an explicit input.
"""
from __future__ import annotations

from datetime import datetime
from urllib.parse import urlsplit

from app.config import Settings
from app.intelligence.schemas import CATEGORY_FIELDS, ExtractedStory, RankComponent, RankingBreakdown
from app.intelligence.textutil import is_syndicated_copy
from app.models.story import StoryCluster

RELEVANCE_VALUE = {"high": 1.0, "medium": 0.6, "low": 0.2, "none": 0.0}
TEXT_SIGNAL = {"full_article": 1.0, "feed_content": 0.9, "feed_summary": 0.4, "none": 0.0}
_SECOND_LEVEL = frozenset({"co", "com", "org", "net", "gov", "ac", "edu"})


def registrable_domain(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    labels = host.split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:]) if len(labels) >= 2 else host


def count_independent_sources(cluster: StoryCluster, s: Settings) -> tuple[int, list[list[str]], list[str]]:
    """Group articles that are not independent corroboration: same publisher/domain, or a copy of another's text."""
    arts = cluster.articles
    parent = list(range(len(arts)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    reasons: list[str] = []
    for i in range(len(arts)):
        for j in range(i + 1, len(arts)):
            why = None
            if arts[i].source_name == arts[j].source_name:
                why = f"same_source:{arts[i].source_name}"
            elif registrable_domain(arts[i].url) == registrable_domain(arts[j].url):
                why = f"same_domain:{registrable_domain(arts[i].url)}"
            elif arts[i].clean_text and arts[j].clean_text and is_syndicated_copy(arts[i].clean_text, arts[j].clean_text, s.syndication_similarity):
                why = f"syndicated_copy:{arts[i].source_name}~{arts[j].source_name}"
            if why and find(i) != find(j):
                parent[find(j)] = find(i)
                reasons.append(why)
    groups: dict[int, list[str]] = {}
    for i, a in enumerate(arts):
        groups.setdefault(find(i), []).append(a.article_id)
    return len(groups), sorted(groups.values()), reasons


def normalized_weights(s: Settings) -> dict[str, float]:
    raw = {"recency": s.rank_w_recency, "relevance": s.rank_w_relevance, "signal": s.rank_w_signal,
           "completeness": s.rank_w_completeness, "verification": s.rank_w_verification, "coverage": s.rank_w_coverage}
    total = sum(raw.values())
    if total <= 0:
        raise ValueError("ranking weights must not all be zero")
    return {k: v / total for k, v in raw.items()}


def _populated(v) -> bool:
    return v is not None and v != [] and v != ""


def score_story(story: ExtractedStory, cluster: StoryCluster, s: Settings, now: datetime) -> RankingBreakdown:
    w = normalized_weights(s)
    comps: list[tuple[str, float, str]] = []

    dated = [a.published_at for a in cluster.articles if a.published_at]
    if dated:
        first = min(dated)
        age_h = max(0.0, (now - first).total_seconds() / 3600)
        rec = 0.5 ** (age_h / s.rank_half_life_hours)
        rec_detail, basis = f"earliest article {first.isoformat()} is {age_h:.1f}h old (half-life {s.rank_half_life_hours:g}h)", "earliest_article_date"
    else:
        rec = s.rank_missing_date_score
        rec_detail, basis = f"no article has a publication date; neutral score {rec:g} used (date not guessed)", "missing"
    comps.append(("recency", rec, rec_detail))

    rel = RELEVANCE_VALUE[story.relevance]
    comps.append(("relevance", rel, f"LLM relevance '{story.relevance}'"))

    best_src = max((TEXT_SIGNAL[a.text_source] for a in cluster.articles), default=0.0)
    depth = min(1.0, story.input.chars_sent / 1500)
    comps.append(("signal", 0.6 * best_src + 0.4 * depth, f"best text source {best_src:g}, {story.input.chars_sent} chars sent (depth {depth:.2f})"))

    fields = CATEGORY_FIELDS[story.category]
    filled = [f for f in fields if _populated(story.data.get(f))]
    comps.append(("completeness", len(filled) / len(fields), f"{len(filled)}/{len(fields)} fields populated"))

    comps.append(("verification", story.grounding.verification_score,
                  f"grounding support level '{story.grounding.support_level}'" + (", needs review" if story.grounding.needs_review else "")))

    n_ind, groups, reasons = count_independent_sources(cluster, s)
    cov = min(1.0, (n_ind - 1) / (s.rank_coverage_cap - 1))
    comps.append(("coverage", cov, f"{n_ind} independent source(s) from {len(cluster.articles)} article(s) / {len(cluster.source_urls)} URL(s)"
                  + (f"; merged as non-independent: {reasons}" if reasons else "")))

    parts = [RankComponent(name=n, value=round(v, 4), weight=round(w[n], 4), contribution=round(v * w[n], 6), detail=d) for n, v, d in comps]
    return RankingBreakdown(score=round(sum(v * w[n] for n, v, _ in comps), 6), components=parts, reference_time=now,
                            date_basis=basis, independent_sources=n_ind, n_urls=len(cluster.source_urls))


def rank_stories(stories: list[ExtractedStory], clusters: dict[str, StoryCluster], s: Settings, now: datetime) -> list[ExtractedStory]:
    for st in stories:
        st.ranking = score_story(st, clusters[st.cluster_id], s, now)

    def key(st: ExtractedStory):
        dated = st.published_at is not None
        return (-st.ranking.score, 0 if dated else 1, -(st.published_at.timestamp()) if dated else 0.0, st.cluster_id)

    return sorted(stories, key=key)
