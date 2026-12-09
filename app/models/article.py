from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

# Provenance of clean_text. An RSS <description> is NOT full article text, so we record which it is.
TextSource = Literal["full_article", "feed_content", "feed_summary", "none"]


class Article(BaseModel):
    """Normalized article record produced by every connector."""

    article_id: str  # sha1(normalized_url)[:12]
    title: str
    url: str  # absolute URL as published (used for links)
    normalized_url: str  # identity key (tracking params stripped etc.)
    published_at: datetime | None  # tz-aware UTC, or None when the source gave no usable date
    source_name: str
    clean_text: str = ""
    text_source: TextSource = "none"

    @property
    def has_full_text(self) -> bool:
        return self.text_source in ("full_article", "feed_content")
