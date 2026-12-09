"""RSS 2.0 / Atom connector (feedparser handles both)."""
from __future__ import annotations

import asyncio
import calendar
from datetime import datetime, timezone

import feedparser

from app.connectors.base import Connector, SourceStatus
from app.deduplication.url_normalizer import safe_normalize
from app.extraction.text_cleaner import strip_html
from app.ingestion.fetcher import Fetcher
from app.ingestion.normalizer import RecordError, build_article, parse_date_string
from app.models.article import Article


def _entry_date(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        t = entry.get(key)
        if t:
            try:
                return datetime.fromtimestamp(calendar.timegm(t), tz=timezone.utc)  # feedparser gives UTC
            except (OverflowError, ValueError, OSError):
                continue
    for key in ("published", "updated"):
        d = parse_date_string(entry.get(key))
        if d:
            return d
    return None


def _entry_link(entry) -> str:
    link = (entry.get("link") or "").strip()
    if link:
        return link
    ident = str(entry.get("id") or "")
    return ident if ident.startswith(("http://", "https://")) else ""


class RSSConnector(Connector):
    async def _collect(self, fetcher: Fetcher, status: SourceStatus) -> list[Article]:
        res = await fetcher.fetch(self.cfg.url)
        if not res.ok or not res.content:
            status.error = f"feed_fetch_failed:{res.error}"
            return []
        parsed = await asyncio.to_thread(feedparser.parse, res.content)
        entries = list(parsed.entries)
        if not entries and (parsed.bozo or not parsed.version):
            reason = type(parsed.get("bozo_exception")).__name__ if parsed.get("bozo_exception") else "no_feed_version"
            status.error = f"malformed_feed:{reason}"
            return []
        status.ok = True  # feed fetched and parsed (an empty feed is still a healthy source)
        entries = entries[: self.cfg.max_items]
        status.items_seen = len(entries)
        built = await asyncio.gather(*(self._process(e, fetcher, status) for e in entries))
        return [a for a in built if a is not None]

    async def _process(self, entry, fetcher: Fetcher, status: SourceStatus) -> Article | None:
        s = self.settings
        link = _entry_link(entry)
        if not link or safe_normalize(link) is None:  # don't spend a request on an unusable URL
            status.reject("missing_url" if not link else "invalid_url")
            return None

        title = entry.get("title")
        published = _entry_date(entry)
        content_html = entry["content"][0].get("value", "") if entry.get("content") else ""
        feed_content = strip_html(content_html)
        feed_summary = strip_html(entry.get("summary"))

        # RSS <description> is a teaser, not the article: only long <content:encoded>/Atom content counts as full text.
        if len(feed_content) >= s.min_feed_fulltext_chars:
            text, source = feed_content, "feed_content"
        else:
            text = feed_content if len(feed_content) > len(feed_summary) else feed_summary
            source = "feed_summary" if text else "none"

        if self.cfg.fetch_full_text and source != "feed_content":
            ext = await self.fetch_extract(fetcher, link, status)
            if ext and len(ext.text) >= s.min_text_chars:
                text, source = ext.text, "full_article"
                if published is None:
                    published = parse_date_string(ext.published_raw)
                title = title or ext.title

        try:
            return build_article(
                title=title, url=link, published_at=published, source_name=self.cfg.name,
                clean_text=text, text_source=source, base_url=self.cfg.url,
            )
        except RecordError as exc:
            status.reject(exc.reason)
            return None
