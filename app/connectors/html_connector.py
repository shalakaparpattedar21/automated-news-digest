"""HTML news/blog connector: scrape an index page for article links, then extract each article page."""
from __future__ import annotations

import asyncio
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from app.connectors.base import Connector, SourceStatus
from app.deduplication.url_normalizer import safe_normalize
from app.ingestion.fetcher import Fetcher
from app.ingestion.normalizer import RecordError, build_article, parse_date_string
from app.models.article import Article


class HTMLConnector(Connector):
    def _discover_links(self, html: bytes) -> list[tuple[str, str]]:
        """Return [(absolute_url, anchor_text)] in page order, deduped by normalized URL."""
        soup = BeautifulSoup(html, "lxml")
        pattern = re.compile(self.cfg.link_pattern) if self.cfg.link_pattern else None
        index_key = safe_normalize(self.cfg.url)
        index_host = urlsplit(self.cfg.url).hostname
        seen: set[str] = set()
        out: list[tuple[str, str]] = []
        for a in soup.select(self.cfg.link_selector):
            href = (a.get("href") or "").strip()
            if not href or href.startswith(("#", "mailto:", "javascript:", "tel:")):
                continue
            absolute = urljoin(self.cfg.url, href)
            key = safe_normalize(absolute)
            if key is None or key == index_key or key in seen:
                continue
            if self.cfg.same_domain_only and urlsplit(absolute).hostname != index_host:
                continue
            if pattern and not pattern.search(absolute):
                continue
            seen.add(key)
            out.append((absolute, a.get_text(" ", strip=True)))
        return out

    async def _collect(self, fetcher: Fetcher, status: SourceStatus) -> list[Article]:
        res = await fetcher.fetch(self.cfg.url)
        if not res.ok or not res.content:
            status.error = f"index_fetch_failed:{res.error}"
            return []
        links = await asyncio.to_thread(self._discover_links, res.content)
        status.ok = True
        links = links[: self.cfg.max_items]
        status.items_seen = len(links)
        built = await asyncio.gather(*(self._process(u, hint, fetcher, status) for u, hint in links))
        return [a for a in built if a is not None]

    async def _process(self, url: str, anchor_text: str, fetcher: Fetcher, status: SourceStatus) -> Article | None:
        ext = await self.fetch_extract(fetcher, url, status)  # failure already counted in status
        if ext is None:
            return None
        text = ext.text if len(ext.text) >= self.settings.min_text_chars else ""
        if not text:
            status.reject("empty_content")
        try:
            return build_article(
                title=ext.title or anchor_text, url=url, published_at=parse_date_string(ext.published_raw),
                source_name=self.cfg.name, clean_text=text, text_source="full_article",
            )
        except RecordError as exc:
            status.reject(exc.reason)
            return None
