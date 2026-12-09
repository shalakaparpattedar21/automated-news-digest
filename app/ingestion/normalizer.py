"""Turn raw connector output into validated Article records (or a reasoned rejection)."""
from __future__ import annotations

import hashlib
import html as html_lib
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin

from app.deduplication.url_normalizer import InvalidURLError, normalize_url
from app.models.article import Article, TextSource

_TAGS = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


class RecordError(ValueError):
    """Raised when an item cannot become a valid Article. `.reason` is a stable counter key."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def clean_title(raw: str | None) -> str:
    if not raw:
        return ""
    return _WS.sub(" ", html_lib.unescape(_TAGS.sub(" ", raw))).strip()


def ensure_utc(dt: datetime | None, now: datetime | None = None) -> datetime | None:
    """tz-aware UTC; naive datetimes are assumed UTC; dates >1 day in the future are rejected as bogus."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc)
    now = now or datetime.now(timezone.utc)
    if dt > now + timedelta(days=1):
        return None
    return dt


def parse_date_string(raw: str | None) -> datetime | None:
    if not raw:
        return None
    raw = raw.strip()
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None


def build_article(
    *,
    title: str | None,
    url: str | None,
    published_at: datetime | None,
    source_name: str,
    clean_text: str,
    text_source: TextSource,
    base_url: str | None = None,
) -> Article:
    if not url or not url.strip():
        raise RecordError("missing_url")
    url = url.strip()
    if base_url:
        url = urljoin(base_url, url)
    try:
        normalized = normalize_url(url)
    except InvalidURLError:
        raise RecordError("invalid_url") from None
    title = clean_title(title)
    if not title:
        raise RecordError("missing_title")
    if not clean_text:
        text_source = "none"
    return Article(
        article_id=hashlib.sha1(normalized.encode()).hexdigest()[:12],
        title=title,
        url=url.split("#", 1)[0],
        normalized_url=normalized,
        published_at=ensure_utc(published_at),
        source_name=source_name,
        clean_text=clean_text,
        text_source=text_source,
    )
