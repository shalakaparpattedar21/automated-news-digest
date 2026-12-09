from __future__ import annotations

from pydantic import BaseModel

from app.models.article import Article


class Link(BaseModel):
    """Evidence that two articles describe the same story."""

    article_a: str  # article_id
    article_b: str
    score: float  # 0-100
    method: str  # exact_url | title_exact | title_fuzzy | title_fuzzy+lead
    reason: str


class StoryCluster(BaseModel):
    """Group of articles covering one underlying event. Day 2 consumes this directly."""

    cluster_id: str  # deterministic hash of member URLs
    canonical_title: str
    articles: list[Article]
    source_urls: list[str]  # every URL that reported the story (incl. exact duplicates)
    source_names: list[str]  # distinct publishers (NOT proof of independence - see Day 2 ranking)
    n_articles: int  # supporting articles after exact-URL dedup
    n_exact_duplicates_merged: int = 0
    matching_method: str  # singleton | exact_url | title_fuzzy ... (joined with '+')
    similarity_score: float | None  # weakest accepted link in the cluster; None for singletons
    links: list[Link] = []
    reason: str
