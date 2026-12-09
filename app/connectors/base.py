"""Connector interface. Every source type returns the same ConnectorResult of normalized Articles."""
from __future__ import annotations

import asyncio
import logging
import time
from abc import ABC, abstractmethod

from pydantic import BaseModel, Field

from app.config import Settings, SourceConfig
from app.extraction.text_cleaner import Extraction, extract_article
from app.ingestion.fetcher import Fetcher
from app.models.article import Article

log = logging.getLogger("connector")


class SourceStatus(BaseModel):
    name: str
    type: str
    url: str
    ok: bool = False
    error: str | None = None
    duration_s: float = 0.0
    items_seen: int = 0
    articles_kept: int = 0
    articles_full_text: int = 0  # full article page or full feed content
    article_fetch_failures: int = 0
    rejected: dict[str, int] = Field(default_factory=dict)  # reason -> count

    def reject(self, reason: str) -> None:
        self.rejected[reason] = self.rejected.get(reason, 0) + 1


class ConnectorResult(BaseModel):
    articles: list[Article]
    status: SourceStatus


class Connector(ABC):
    def __init__(self, cfg: SourceConfig, settings: Settings):
        self.cfg = cfg
        self.settings = settings

    async def collect(self, fetcher: Fetcher) -> ConnectorResult:
        """Isolation wrapper: a connector can fail, but it can never raise into the pipeline."""
        status = SourceStatus(name=self.cfg.name, type=self.cfg.type, url=self.cfg.url)
        t0 = time.perf_counter()
        articles: list[Article] = []
        try:
            articles = await self._collect(fetcher, status)
        except Exception as exc:  # last-resort guard; real errors are handled inside connectors
            status.ok = False
            status.error = f"unexpected_{type(exc).__name__}"
            log.exception("connector crashed", extra={"event": "connector_crash", "source": self.cfg.name})
        status.duration_s = round(time.perf_counter() - t0, 3)
        status.articles_kept = len(articles)
        status.articles_full_text = sum(a.has_full_text for a in articles)
        return ConnectorResult(articles=articles, status=status)

    @abstractmethod
    async def _collect(self, fetcher: Fetcher, status: SourceStatus) -> list[Article]: ...

    async def fetch_extract(self, fetcher: Fetcher, url: str, status: SourceStatus) -> Extraction | None:
        """Fetch an article page and extract it in a worker thread (CPU-bound parsing off the event loop)."""
        res = await fetcher.fetch(url)
        if not res.ok or not res.content:
            status.article_fetch_failures += 1
            return None
        return await asyncio.to_thread(extract_article, res.content, url, self.settings.min_text_chars)
