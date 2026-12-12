"""Live end-to-end generation: real sources -> Day 1 ingestion -> real LLM (Day 2) -> grounded edition (Day 3).

Reuses run_ingestion, run_intelligence, result_to_json and generate_from_day2; nothing is re-implemented here.
There is NO fallback: if the LLM is not configured or fails, the run reports that honestly and publishes nothing fake.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx

from app.config import Settings, load_sources
from app.intelligence.llm_client import LLMClient, LLMConfig, LLMConfigError, build_llm_client
from app.intelligence.pipeline import result_to_json, run_intelligence
from app.pipeline import IngestionResult, run_ingestion
from app.publishing.service import Generated, PublishError, generate_from_day2
from app.publishing.store import EditionStore

log = logging.getLogger("live")

# Hosts that must never appear in a live edition (synthetic fixtures + RFC 2606 reserved names).
_FIXTURE_HOSTS = {"alpha-tech.example.com", "beta-news.example.org", "deltadaily.example.com"}
_RESERVED = ("example.com", "example.org", "example.net")


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def is_fixture_host(host: str) -> bool:
    return host in _FIXTURE_HOSTS or any(host == r or host.endswith("." + r) for r in _RESERVED) or host.endswith(".example")


STAGES = {
    "ingesting": "Fetching sources, extracting article text, deduplicating stories",
    "extracting": "Running LLM extraction, grounding and ranking",
    "publishing": "Building and saving the edition",
}


class RunStatus:
    """Thread-safe record of the CURRENT/last generation. Only stages that really happen are ever reported."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._d: dict = {"state": "idle"}

    def start(self, mode: str) -> None:
        with self._lock:
            self._d = {"state": "running", "mode": mode, "stage": None, "stage_label": None, "started_at": datetime.now(timezone.utc).isoformat(),
                       "finished_at": None, "clusters_total": None, "provider": None, "model": None, "error": None, "_t0": time.monotonic()}

    def update(self, **kw) -> None:
        with self._lock:
            if self._d.get("state") != "running":
                return
            if "stage" in kw:
                kw["stage_label"] = STAGES.get(kw["stage"])
            self._d.update(kw)

    def finish(self, error: tuple[str, str] | None = None) -> None:
        with self._lock:
            if self._d.get("state") != "running":
                return
            self._d.update(state="failed" if error else "succeeded", finished_at=datetime.now(timezone.utc).isoformat(),
                           error={"code": error[0], "message": error[1]} if error else None, stage=None, stage_label=None)

    def snapshot(self) -> dict:
        with self._lock:
            d = dict(self._d)
        t0 = d.pop("_t0", None)
        if d.get("state") == "running" and t0 is not None:
            d["elapsed_s"] = round(time.monotonic() - t0, 1)
        return d


def _usable_chars(cluster) -> int:
    return sum(len(a.clean_text or "") for a in cluster.articles)


def select_clusters(clusters: list, settings: Settings) -> tuple[list, int, int]:
    """Eligible = enough article text to extract from. Newest first, capped. Returns (selected, no_text_count, deferred_count)."""
    eligible = [c for c in clusters if _usable_chars(c) >= settings.min_input_chars]
    newest = lambda c: max((a.published_at.timestamp() for a in c.articles if a.published_at), default=0.0)  # noqa: E731
    eligible.sort(key=newest, reverse=True)
    selected = eligible[: max(1, settings.live_max_clusters)]
    return selected, len(clusters) - len(eligible), len(eligible) - len(selected)


def ingestion_block(res: IngestionResult, *, without_text: int, deferred: int, sent: int) -> dict:
    c = res.stats.counters
    keep = ("name", "ok", "error", "articles_kept", "articles_full_text", "article_fetch_failures", "duration_s")
    return {
        "run_id": res.run_id, "sources_total": c.get("sources_total", 0), "sources_succeeded": c.get("sources_succeeded", 0),
        "sources_failed": c.get("sources_failed", 0), "articles_fetched": c.get("articles_fetched", 0),
        "articles_full_text": c.get("articles_full_text", 0), "articles_feed_text_only": c.get("articles_feed_text_only", 0),
        "articles_without_text": c.get("articles_without_text", 0), "story_clusters": len(res.clusters),
        "clusters_without_usable_text": without_text, "clusters_deferred_by_cap": deferred, "clusters_sent_to_llm": sent,
        "sources": [{k: s.get(k) for k in keep} for s in res.stats.sources],
    }


def check_source_integrity(day2: dict, clusters: list) -> None:
    """Every published URL must come from an article that was really fetched in THIS run, and never from a fixture host."""
    fetched = {a.url for c in clusters for a in c.articles}
    for st in day2.get("stories", []):
        for u in list(st.get("source_urls", [])) + list(st.get("cluster_source_urls", [])):
            if u not in fetched or is_fixture_host(_host(u)):
                log.error("source_integrity_violation", extra={"event": "source_integrity_violation", "cluster_id": st.get("cluster_id")})
                raise PublishError(500, "source_integrity_violation",
                                   "a story referenced a URL that was not fetched in this run; nothing was published")


def _llm_failure_error(day2: dict) -> PublishError | None:
    """When EVERY extraction failed for the same provider-level reason, say so plainly instead of a generic 'no stories'."""
    fails = day2.get("failures", [])
    if day2.get("stories") or not fails:
        return None
    codes = {f.get("code") for f in fails}
    if codes == {"llm_auth_failed"}:
        return PublishError(502, "llm_auth_failed", "Gemini rejected the API key or the key lacks access. Check GEMINI_API_KEY on the server.")
    if codes <= {"llm_http_429", "llm_http_503", "llm_timeout", "llm_network_error", "llm_http_500", "llm_http_502", "llm_http_504"}:
        return PublishError(502, "llm_unavailable", "The LLM provider was rate-limited or unavailable for every request. Retry later.")
    return None


async def run_live(settings: Settings, store: EditionStore | None, status: RunStatus | None = None, *,
                   http_transport: httpx.AsyncBaseTransport | None = None, llm_transport: httpx.AsyncBaseTransport | None = None,
                   llm_client: LLMClient | None = None, llm_config: LLMConfig | None = None, now: datetime | None = None) -> Generated:
    status = status or RunStatus()
    # 1. Credentials first: never fetch (or publish) anything we cannot extract from.
    if llm_client is None:
        try:
            llm_config = llm_config or LLMConfig.from_env()
        except LLMConfigError as exc:
            raise PublishError(503, "llm_not_configured",
                               f"Live mode needs Gemini credentials on the server ({exc}). Add GEMINI_API_KEY and GEMINI_MODEL to .env and restart "
                               "the API, or choose Fixture mode for the synthetic demo.") from None
        llm_client = build_llm_client(llm_config, settings.llm_timeout, llm_transport)
    status.update(provider=llm_client.provider, model=llm_client.model)
    try:
        sources = load_sources(settings.sources_path)
    except (OSError, ValueError) as exc:
        raise PublishError(500, "sources_misconfigured", f"could not load {settings.sources_path} ({type(exc).__name__})") from None

    # 2. Real ingestion (one fetch per source per run).
    status.update(stage="ingesting")
    ing = await run_ingestion(sources, settings, transport=http_transport)
    c = ing.stats.counters
    if c.get("sources_succeeded", 0) == 0:
        errs = "; ".join(f"{s['name']}: {s.get('error') or 'failed'}" for s in ing.stats.sources)
        raise PublishError(502, "no_sources_available", f"Every news source failed to load ({errs}). Check the server's network access.")
    if not ing.clusters:
        raise PublishError(502, "no_articles", "Sources responded but returned no articles; nothing to publish.")
    selected, without_text, deferred = select_clusters(ing.clusters, settings)
    if not selected:
        raise PublishError(502, "no_usable_text", "Articles were fetched but none had enough text to extract from; nothing published.")
    info = ingestion_block(ing, without_text=without_text, deferred=deferred, sent=len(selected))

    # 3. Real LLM extraction -> grounding -> ranking (Day 2, unchanged).
    status.update(stage="extracting", clusters_total=len(selected))
    try:
        async with llm_client:
            res = await run_intelligence(selected, settings, llm_client, now=now, ingestion_run_id=ing.run_id, llm_config=llm_config)
    except ValueError as exc:
        raise PublishError(500, "pipeline_misconfigured", str(exc)) from None
    day2 = result_to_json(res)
    if (err := _llm_failure_error(day2)) is not None:
        raise err
    check_source_integrity(day2, selected)

    # 4. Build + persist (Day 3, unchanged).
    status.update(stage="publishing")
    day2["mode"], day2["ingestion"] = "live", info
    try:
        return generate_from_day2(day2, store)
    except PublishError as exc:
        if exc.code == "no_publishable_stories":
            raise PublishError(502, "pipeline_failed", exc.message) from None
        raise
