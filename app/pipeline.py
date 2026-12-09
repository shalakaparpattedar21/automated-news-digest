"""Day-1 ingestion pipeline: sources -> articles -> clean text -> dedup -> story clusters."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

import httpx

from app.config import Settings, SourceConfig
from app.connectors import ConnectorResult, SourceStatus, make_connector
from app.deduplication.clusterer import ClusteringResult, cluster_articles
from app.extraction.text_cleaner import find_repeated_lines, remove_lines
from app.ingestion.fetcher import Fetcher
from app.models.article import Article
from app.models.story import StoryCluster
from app.monitoring.metrics import RunStats

log = logging.getLogger("pipeline")


@dataclass
class IngestionResult:
    run_id: str
    articles: list[Article]  # after boilerplate cleanup, BEFORE dedup
    clusters: list[StoryCluster]  # consumed directly by Day-2 extraction
    stats: RunStats
    blocked_merges: list[dict]


def strip_cross_article_boilerplate(articles: list[Article], min_docs: int) -> int:
    """Remove lines repeated across >= min_docs articles of the same source. Returns lines removed."""
    by_source: dict[str, list[Article]] = {}
    for a in articles:
        if a.clean_text:
            by_source.setdefault(a.source_name, []).append(a)
    removed = 0
    for group in by_source.values():
        if len(group) < max(min_docs, 4):  # too few documents to infer boilerplate safely
            continue
        repeated = find_repeated_lines([a.clean_text for a in group], min_docs)
        if not repeated:
            continue
        removed += len(repeated)
        for a in group:
            a.clean_text = remove_lines(a.clean_text, repeated)
            if not a.clean_text:
                a.text_source = "none"
    return removed


async def run_ingestion(
    sources: list[SourceConfig],
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
    run_id: str | None = None,
) -> IngestionResult:
    stats = RunStats(run_id)
    log.info("run_start", extra={"event": "run_start", "run_id": stats.run_id, "sources": len(sources),
                                 "concurrency": settings.concurrency})
    stats.inc("sources_total", len(sources))

    with stats.stage("fetch_and_extract"):
        async with Fetcher(settings, transport=transport) as fetcher:
            results: list[ConnectorResult] = await asyncio.gather(*(make_connector(s, settings).collect(fetcher) for s in sources))
        stats.http = dict(fetcher.stats)

    articles: list[Article] = []
    for r in results:
        st: SourceStatus = r.status
        stats.sources.append(st.model_dump())
        stats.inc("sources_succeeded" if st.ok else "sources_failed")
        stats.inc("articles_fetched", st.articles_kept)
        stats.inc("articles_full_text", st.articles_full_text)
        stats.inc("article_fetch_failures", st.article_fetch_failures)
        for reason, n in st.rejected.items():
            stats.inc(f"rejected_{reason}", n)
        articles.extend(r.articles)
        log.log(logging.INFO if st.ok else logging.WARNING, "source_done", extra={
            "event": "source_done", "run_id": stats.run_id, "source": st.name, "ok": st.ok, "error": st.error,
            "articles": st.articles_kept, "full_text": st.articles_full_text, "duration_s": st.duration_s})
    stats.inc("articles_feed_text_only", sum(a.text_source == "feed_summary" for a in articles))
    stats.inc("articles_without_text", sum(a.text_source == "none" for a in articles))
    stats.inc("articles_without_date", sum(a.published_at is None for a in articles))

    with stats.stage("boilerplate_cleanup"):
        stats.inc("boilerplate_lines_removed", strip_cross_article_boilerplate(articles, settings.boilerplate_min_docs))

    with stats.stage("deduplicate"):
        clustering: ClusteringResult = cluster_articles(articles, settings)
    d = clustering.stats
    stats.dedup = d.as_dict()
    stats.inc("exact_duplicates_removed", d.exact_duplicates_removed)
    stats.inc("similarity_comparisons", d.fuzzy_comparisons)
    stats.inc("story_clusters", d.clusters)
    stats.inc("multi_article_clusters", d.multi_article_clusters)

    stats.finish()
    log.info("run_done", extra={"event": "run_done", "run_id": stats.run_id, "total_s": stats.total_seconds,
                                "articles": len(articles), "clusters": d.clusters,
                                "sources_failed": stats.counters.get("sources_failed", 0)})
    return IngestionResult(stats.run_id, articles, clustering.clusters, stats, clustering.blocked_merges)
