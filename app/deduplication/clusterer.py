"""Staged story deduplication and guarded clustering.

Stages: (1) exact normalized-URL dedup -> (2) title normalization + features (once per article)
        -> (3) candidate blocking -> (4) pair scoring -> (5) union-find with a complete-linkage guard.

Why union-find needs a guard: plain single-linkage union-find chains A~B and B~C into {A,B,C} even when
A and C are unrelated (drift through intermediate headlines). Before merging two components we therefore
require EVERY cross pair to be a plausible match (an accepted match by any method, or a title score
>= merge_min_score; never vetoed; inside the time window). Cost is bounded by max_cluster_size. Edges are applied strongest-first for determinism.
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field

from app.config import Settings
from app.deduplication.similarity import (
    PairEvaluator, build_features, candidate_pairs_all, candidate_pairs_blocked,
)
from app.models.article import Article
from app.models.story import Link, StoryCluster


@dataclass
class DedupStats:
    articles_in: int = 0
    exact_duplicates_removed: int = 0
    unique_articles: int = 0
    candidate_pairs: int = 0  # pairs produced by blocking (or all pairs in naive mode)
    pairs_evaluated: int = 0
    fuzzy_comparisons: int = 0
    lead_comparisons: int = 0
    guard_pairs_evaluated: int = 0  # extra pair evaluations performed by the merge guard
    pairs_matched: int = 0
    pairs_vetoed: int = 0
    merges_blocked_by_guard: int = 0
    merges_blocked_by_size: int = 0
    clusters: int = 0
    multi_article_clusters: int = 0
    seconds_exact: float = 0.0
    seconds_features: float = 0.0
    seconds_blocking_and_scoring: float = 0.0
    seconds_clustering: float = 0.0

    def as_dict(self) -> dict:
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in self.__dict__.items()}


@dataclass
class ClusteringResult:
    clusters: list[StoryCluster]
    stats: DedupStats
    blocked_merges: list[dict] = field(default_factory=list)  # capped diagnostic list
    matched_pairs: set[tuple[str, str]] = field(default_factory=set)  # (article_id, article_id), for accuracy eval


def _quality_key(a: Article):
    """Lower sorts first: prefer full text, then longer text, then earlier date, then stable tie-breaks."""
    return (not a.has_full_text, -len(a.clean_text), a.published_at.timestamp() if a.published_at else float("inf"),
            a.source_name, a.url)


def exact_dedup(articles: list[Article]) -> tuple[list[Article], dict[str, list[Article]]]:
    """Keep the best record per normalized URL. Returns (unique sorted by URL, dropped duplicates by URL)."""
    groups: dict[str, list[Article]] = {}
    for a in articles:
        groups.setdefault(a.normalized_url, []).append(a)
    unique: list[Article] = []
    dropped: dict[str, list[Article]] = {}
    for url in sorted(groups):  # sorted => independent of input order
        members = sorted(groups[url], key=_quality_key)
        unique.append(members[0])
        if len(members) > 1:
            dropped[url] = members[1:]
    return unique, dropped


class _UnionFind:
    def __init__(self, n: int):
        self.parent = list(range(n))
        self.members: dict[int, list[int]] = {i: [i] for i in range(n)}

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> int:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return ra
        if ra > rb:
            ra, rb = rb, ra
        self.parent[rb] = ra
        self.members[ra].extend(self.members.pop(rb))
        return ra


def cluster_articles(articles: list[Article], cfg: Settings, *, blocking: bool = True) -> ClusteringResult:
    stats = DedupStats(articles_in=len(articles))

    t = time.perf_counter()
    unique, dropped = exact_dedup(articles)
    stats.exact_duplicates_removed = len(articles) - len(unique)
    stats.unique_articles = len(unique)
    stats.seconds_exact = time.perf_counter() - t

    t = time.perf_counter()
    feats = [build_features(a, cfg.lead_chars) for a in unique]  # each article normalized exactly once
    stats.seconds_features = time.perf_counter() - t

    t = time.perf_counter()
    ev = PairEvaluator(feats, cfg)
    pair_iter = candidate_pairs_blocked(feats, cfg) if blocking else candidate_pairs_all(feats, cfg)
    edges: list[tuple[float, int, int]] = []
    for i, j in pair_iter:
        stats.candidate_pairs += 1
        res = ev.evaluate(i, j)
        if res.matched:
            edges.append((res.score, i, j))
    scan_evaluated = ev.pairs_evaluated
    stats.seconds_blocking_and_scoring = time.perf_counter() - t

    t = time.perf_counter()
    uf = _UnionFind(len(unique))
    edges.sort(key=lambda e: (-e[0], e[1], e[2]))
    accepted: list[tuple[int, int]] = []
    blocked: list[dict] = []
    for score, i, j in edges:
        ri, rj = uf.find(i), uf.find(j)
        if ri == rj:
            accepted.append((i, j))  # extra evidence inside an existing cluster
            continue
        if len(uf.members[ri]) + len(uf.members[rj]) > cfg.max_cluster_size:
            stats.merges_blocked_by_size += 1
            continue
        ok, why = True, ""
        for a in uf.members[ri]:
            for b in uf.members[rj]:
                if (min(a, b), max(a, b)) == (i, j):
                    continue
                r = ev.evaluate(a, b, remember=True)
                if r.vetoed or not (r.matched or r.score >= cfg.merge_min_score):
                    ok, why = False, f"{unique[a].article_id}~{unique[b].article_id}: {r.reason} (score {r.score:.1f})"
                    break
            if not ok:
                break
        if ok:
            uf.union(i, j)
            accepted.append((i, j))
        else:
            stats.merges_blocked_by_guard += 1
            if len(blocked) < 50:
                blocked.append({"edge": [unique[i].article_id, unique[j].article_id], "score": round(score, 1), "blocked_because": why})
    stats.guard_pairs_evaluated = ev.pairs_evaluated - scan_evaluated
    stats.pairs_evaluated = ev.pairs_evaluated
    stats.fuzzy_comparisons = ev.fuzzy_comparisons
    stats.lead_comparisons = ev.lead_comparisons
    stats.pairs_matched = len(edges)
    stats.pairs_vetoed = ev.vetoed

    # --- build output (deterministic order: by cluster_id) ---
    links_by_root: dict[int, list[Link]] = {}
    for i, j in accepted:
        r = ev.evaluate(i, j)
        links_by_root.setdefault(uf.find(i), []).append(
            Link(article_a=unique[i].article_id, article_b=unique[j].article_id, score=round(r.score, 1), method=r.method or "", reason=r.reason)
        )
    clusters: list[StoryCluster] = []
    matched_pairs: set[tuple[str, str]] = set()
    for root, idxs in uf.members.items():
        members = sorted((unique[i] for i in idxs), key=_quality_key)
        best = members[0]
        dupes = [d for m in members for d in dropped.get(m.normalized_url, [])]
        urls = sorted({m.url for m in members} | {d.url for d in dupes})
        sources = sorted({m.source_name for m in members} | {d.source_name for d in dupes})
        links = sorted(links_by_root.get(root, []), key=lambda l: (-l.score, l.article_a, l.article_b))
        methods = sorted({l.method for l in links} | ({"exact_url"} if dupes else set()))
        cid = "c_" + hashlib.sha1("|".join(sorted(m.normalized_url for m in members)).encode()).hexdigest()[:10]
        if links:
            reason = "; ".join(l.reason for l in links[:3]) + (f"; +{len(links) - 3} more link(s)" if len(links) > 3 else "")
        elif dupes:
            reason = f"same normalized URL reported {len(dupes) + 1} times"
        else:
            reason = "no other article matched above thresholds"
        clusters.append(StoryCluster(
            cluster_id=cid, canonical_title=best.title, articles=members, source_urls=urls, source_names=sources,
            n_articles=len(members), n_exact_duplicates_merged=len(dupes),
            matching_method="+".join(methods) if methods else "singleton",
            similarity_score=min((l.score for l in links), default=None), links=links, reason=reason,
        ))
        ids = sorted(m.article_id for m in members)
        matched_pairs.update((ids[a], ids[b]) for a in range(len(ids)) for b in range(a + 1, len(ids)))
    clusters.sort(key=lambda c: c.cluster_id)
    stats.clusters = len(clusters)
    stats.multi_article_clusters = sum(c.n_articles > 1 or c.n_exact_duplicates_merged > 0 for c in clusters)
    stats.seconds_clustering = time.perf_counter() - t
    return ClusteringResult(clusters=clusters, stats=stats, blocked_merges=blocked, matched_pairs=matched_pairs)
