"""Configuration: runtime settings (env-overridable) and the source list (TOML)."""
from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator

ENV_PREFIX = "DIGEST_"


class SourceConfig(BaseModel):
    """One configured news source. Loaded from sources.toml, never hardcoded in code."""

    name: str
    type: Literal["rss", "html"]
    url: str
    enabled: bool = True
    max_items: int = Field(30, ge=1, le=500)
    # Fetch each article page for full text. If False, only feed-provided text is used.
    fetch_full_text: bool = True
    # --- html sources only ---
    link_selector: str = "article a[href], h1 a[href], h2 a[href], h3 a[href]"
    link_pattern: str | None = None  # regex an article URL must match
    same_domain_only: bool = True

    @field_validator("url")
    @classmethod
    def _http_url(cls, v: str) -> str:
        if not v.lower().startswith(("http://", "https://")):
            raise ValueError("source url must be http(s)")
        return v


class Settings(BaseModel):
    # --- HTTP / concurrency ---
    concurrency: int = Field(8, ge=1, le=64)  # global in-flight requests
    per_host_concurrency: int = Field(4, ge=1, le=32)  # politeness per host
    connect_timeout: float = 5.0
    read_timeout: float = 15.0
    max_retries: int = Field(2, ge=0, le=6)  # retries AFTER the first attempt
    backoff_base: float = 0.5
    backoff_max: float = 8.0
    max_retry_after: float = 30.0  # longer Retry-After => give up instead of stalling the run
    max_response_bytes: int = 3_000_000
    user_agent: str = "news-digest-bot/0.1 (+assessment project)"

    # --- extraction ---
    min_text_chars: int = 200  # below this an extraction is considered failed
    min_feed_fulltext_chars: int = 600  # feed <content> at least this long counts as full text
    boilerplate_min_docs: int = 3  # line repeated in >= N articles of one source is boilerplate

    # --- deduplication (scores are RapidFuzz 0-100) ---
    title_threshold: float = Field(85.0, ge=0, le=100)  # accept on title alone
    borderline_low: float = Field(75.0, ge=0, le=100)  # [low, threshold) needs lead-text confirmation
    lead_threshold: float = Field(70.0, ge=0, le=100)
    lead_chars: int = 400
    merge_min_score: float = Field(70.0, ge=0, le=100)  # complete-linkage guard for cluster merges
    entity_overlap_min: float = Field(0.6, ge=0, le=1)  # shared proper-noun tokens / smaller entity set
    min_structured_evidence: int = Field(3, ge=2)  # points needed for the structured-evidence match
    entity_rare_df_min: int = 3  # entity tokens in <= max(this, frac*N) articles count as name-like
    entity_rare_df_frac: float = 0.01
    time_window_hours: float = 72.0  # articles further apart than this are different stories
    max_posting_size: int = 50  # blocking: ignore tokens shared by more articles than this
    min_shared_tokens: int = 2  # blocking: candidate pair must share >= N distinctive tokens
    max_cluster_size: int = 50  # refuse merges that would exceed this

    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        data = {}
        for field in cls.model_fields:
            raw = os.environ.get(f"{ENV_PREFIX}{field.upper()}")
            if raw is not None and raw != "":
                data[field] = raw
        return cls(**data)  # pydantic coerces numeric strings


def load_sources(path: str | Path) -> list[SourceConfig]:
    """Load enabled sources from a TOML file with [[sources]] tables."""
    with open(path, "rb") as fh:
        raw = tomllib.load(fh)
    items = raw.get("sources", [])
    if not items:
        raise ValueError(f"no [[sources]] defined in {path}")
    sources = [SourceConfig(**item) for item in items]
    names = [s.name for s in sources]
    if len(names) != len(set(names)):
        raise ValueError("source names must be unique")
    return [s for s in sources if s.enabled]
