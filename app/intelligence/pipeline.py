"""Day 2 pipeline: StoryCluster -> LLM extraction -> Pydantic validation -> grounding -> relevance filter -> ranking.

Each cluster is processed independently (bounded by `llm_concurrency`); a failure in one cluster is recorded and the
rest continue. Nothing is turned into an empty success: every cluster ends up in exactly one of
`stories`, `filtered_out`, `skipped`, `failures` (or is merged into another story and listed in `duplicates`).
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Awaitable, Callable

from pydantic import ValidationError

from app.config import Settings
from app.intelligence.extractor import ExtractionFailure, Extractor, UsageTracker
from app.intelligence.grounding import ground_story
from app.intelligence.llm_client import LLMClient, LLMConfig, estimate_cost_usd
from app.intelligence.ranking import normalized_weights, rank_stories
from app.intelligence.reconcile import reconcile
from app.intelligence.schemas import CATEGORY_LABELS, RELEVANCE_RANK, ExtractedStory, StageFailure
from app.models.story import StoryCluster
from app.monitoring.metrics import RunStats

log = logging.getLogger("intelligence")


@dataclass
class IntelligenceResult:
    run_id: str
    ingestion_run_id: str | None
    reference_time: datetime
    stories: list[ExtractedStory]
    filtered_out: list[dict]
    failures: list[StageFailure]
    skipped: list[StageFailure]
    duplicates: list[dict]
    stats: RunStats
    usage: UsageTracker = field(default_factory=UsageTracker)


async def run_intelligence(
    clusters: list[StoryCluster | dict],
    settings: Settings,
    client: LLMClient,
    *,
    now: datetime | None = None,
    run_id: str | None = None,
    ingestion_run_id: str | None = None,
    llm_config: LLMConfig | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> IntelligenceResult:
    now = (now or datetime.now(timezone.utc))
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    normalized_weights(settings)  # fail fast on invalid weights, before any LLM spend
    stats = RunStats(run_id)
    usage = UsageTracker()
    extractor = Extractor(client, settings, usage, sleep=sleep)
    sem = asyncio.Semaphore(settings.llm_concurrency)
    log.info("day2_start", extra={"event": "day2_start", "run_id": stats.run_id, "clusters": len(clusters), "provider": client.provider})
    stats.inc("clusters_total", len(clusters))

    async def process(raw: StoryCluster | dict):
        try:
            cluster = raw if isinstance(raw, StoryCluster) else StoryCluster.model_validate(raw)
        except ValidationError as exc:
            cid = raw.get("cluster_id", "unknown") if isinstance(raw, dict) else "unknown"
            return "failed", None, StageFailure(cluster_id=str(cid), stage="input", code="invalid_cluster", detail=f"{len(exc.errors())} validation error(s)")
        try:
            async with sem:
                rx = await extractor.extract(cluster)
        except ExtractionFailure as exc:
            f = StageFailure(cluster_id=cluster.cluster_id, canonical_title=cluster.canonical_title, stage=exc.stage, code=exc.code, detail=exc.detail)
            return ("skipped" if exc.code == "no_source_text" else "failed"), cluster, f
        except Exception as exc:  # isolate: one cluster must never stop the run; the type is recorded, no stack trace
            return "failed", cluster, StageFailure(cluster_id=cluster.cluster_id, canonical_title=cluster.canonical_title,
                                                   stage="unexpected", code=f"unexpected_{type(exc).__name__}")
        ext = rx.extraction
        if ext.category == "off_topic":
            return "filtered", cluster, {"cluster_id": cluster.cluster_id, "source_title": cluster.canonical_title, "category": "off_topic",
                                         "relevance": ext.relevance, "reason": "off_topic", "relevance_reason": ext.relevance_reason}
        g = ground_story(ext, cluster, rx.docs, rx.input_info, settings)
        dated = [a.published_at for a in cluster.articles if a.published_at]
        story = ExtractedStory(
            cluster_id=cluster.cluster_id, category=ext.category, category_label=CATEGORY_LABELS[ext.category],
            headline=ext.headline, source_title=cluster.canonical_title, data=g.data, source_urls=g.source_urls,
            cluster_source_urls=list(cluster.source_urls), published_at=min(dated) if dated else None,
            relevance=ext.relevance, relevance_reason=ext.relevance_reason, uncertain_claims=list(ext.uncertain_claims),
            needs_review=g.report.needs_review, review_reasons=g.report.review_reasons, grounding=g.report,
            input=rx.input_info, llm_model=rx.model)
        if RELEVANCE_RANK[ext.relevance] < RELEVANCE_RANK[settings.min_relevance]:
            return "filtered", cluster, {"cluster_id": cluster.cluster_id, "source_title": cluster.canonical_title, "category": ext.category,
                                         "relevance": ext.relevance, "reason": f"below_min_relevance({settings.min_relevance})",
                                         "relevance_reason": ext.relevance_reason}
        return "story", cluster, story

    with stats.stage("extract_and_ground"):
        outcomes = await asyncio.gather(*(process(c) for c in clusters))

    stories: list[ExtractedStory] = []
    filtered: list[dict] = []
    failures: list[StageFailure] = []
    skipped: list[StageFailure] = []
    by_id: dict[str, StoryCluster] = {}
    for kind, cluster, payload in outcomes:
        if cluster is not None:
            by_id[cluster.cluster_id] = cluster
        if kind == "story":
            stories.append(payload)
        elif kind == "filtered":
            filtered.append(payload)
        elif kind == "skipped":
            skipped.append(payload)
        else:
            failures.append(payload)
            stats.inc(f"failure_{payload.code}")
        cid = payload.cluster_id if hasattr(payload, "cluster_id") else payload["cluster_id"]
        log.log(logging.WARNING if kind == "failed" else logging.INFO, "cluster_done", extra={
            "event": "cluster_done", "run_id": stats.run_id, "cluster_id": cid, "outcome": kind,
            "code": getattr(payload, "code", None)})

    with stats.stage("rank_and_reconcile"):
        ranked = rank_stories(stories, by_id, settings, now)
        final, duplicates, conflicts = reconcile(ranked)
        for i, st in enumerate(final, 1):
            st.rank = i

    c = stats.inc
    c("clusters_extracted", len(stories) + len(filtered))
    c("clusters_failed", len(failures))
    c("clusters_skipped", len(skipped))
    c("stories_filtered_out", len(filtered))
    c("stories_ranked", len(final))
    c("stories_needs_review", sum(s.needs_review for s in final))
    c("duplicates_merged", len(duplicates))
    c("conflicts_flagged", conflicts)
    c("inputs_truncated", sum(s.input.truncated for s in stories))
    for s in final:
        c(f"stories_{s.category}")
    stats.sections["llm"] = {
        "provider": client.provider, "model": client.model,
        "requests": usage.requests, "retries": usage.retries, "repair_attempts": usage.repairs,
        "responses": usage.responses, "responses_with_usage": usage.responses_with_usage,
        "input_tokens": usage.input_tokens if usage.responses_with_usage else None,
        "output_tokens": usage.output_tokens if usage.responses_with_usage else None,
        "usage_complete": usage.usage_complete,
        "estimated_cost_usd": estimate_cost_usd(usage.input_tokens, usage.output_tokens, llm_config) if usage.usage_complete else None,
        "note": ("token counts are provider-reported; cost needs LLM_PRICE_* and complete usage metadata" if usage.responses_with_usage
                 else "provider returned no usage metadata; token counts and cost are unavailable"),
    }
    stats.finish()
    log.info("day2_done", extra={"event": "day2_done", "run_id": stats.run_id, "ranked": len(final), "failed": len(failures),
                                 "skipped": len(skipped), "filtered": len(filtered), "total_s": stats.total_seconds})
    return IntelligenceResult(stats.run_id, ingestion_run_id, now, final, filtered, failures, skipped, duplicates, stats, usage)


def result_to_json(res: IntelligenceResult) -> dict:
    return {
        "schema_version": "day2.v1",
        "scope_note": "Grounding reports source-text support only. 'supported' does not mean independently verified as true.",
        "run": {**res.stats.as_dict(), "ingestion_run_id": res.ingestion_run_id, "ranking_reference_time": res.reference_time.isoformat()},
        "stories": [s.model_dump(mode="json") for s in res.stories],
        "filtered_out": res.filtered_out,
        "duplicates": res.duplicates,
        "skipped": [f.model_dump(mode="json") for f in res.skipped],
        "failures": [f.model_dump(mode="json") for f in res.failures],
    }
