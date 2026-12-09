from __future__ import annotations

import asyncio

import httpx

from app.config import Settings, SourceConfig
from app.connectors import make_connector
from app.ingestion.fetcher import Fetcher
from tests.conftest import fixture_bytes, make_transport

RSS_URL = "https://alpha.example.com/feed.xml"
ATOM_URL = "https://beta.example.org/atom.xml"
BLOG_URL = "https://blog.example.net/blog"


def _collect(cfg: SourceConfig, routes, settings=None, calls=None):
    settings = settings or Settings(max_retries=1, backoff_base=0.001, backoff_max=0.002)

    async def go():
        async with Fetcher(settings, transport=make_transport(routes, calls)) as f:
            return await make_connector(cfg, settings).collect(f)

    return asyncio.run(go())


def _rss_routes():
    return {
        RSS_URL: (200, fixture_bytes("feed_rss_alpha.xml")),
        "https://alpha.example.com/2026/12/07/beta-hires": (200, fixture_bytes("page_beta_hires.html")),
        "https://alpha.example.com/stories/gamma-hiring": (200, fixture_bytes("page_gamma_hiring.html")),
        "https://www.alpha.example.com/2026/12/08/acme-raises/": (200, fixture_bytes("page_acme_full.html")),
        "http://alpha.example.com/2026/12/08/acme-raises": (200, fixture_bytes("page_acme_full.html")),
    }


def test_rss_parsing_and_record_fields():
    r = _collect(SourceConfig(name="Alpha Tech", type="rss", url=RSS_URL), _rss_routes())
    assert r.status.ok and r.status.error is None
    by_title = {}
    for a in r.articles:
        by_title.setdefault(a.title, []).append(a)
    acme = by_title["Acme Robotics raises $12M Series A"][0]
    assert acme.source_name == "Alpha Tech"
    assert acme.published_at is not None and acme.published_at.isoformat() == "2026-12-08T14:00:00+00:00"
    assert acme.text_source == "feed_content"  # long content:encoded counts as full text -> no page fetch needed
    assert "Northwind Ventures" in acme.clean_text
    assert "appeared first on" not in acme.clean_text  # boilerplate stripped
    assert "<p>" not in acme.clean_text


def test_rss_description_is_not_treated_as_full_text_and_page_is_fetched():
    r = _collect(SourceConfig(name="Alpha Tech", type="rss", url=RSS_URL), _rss_routes())
    beta = next(a for a in r.articles if a.title.startswith("Beta Labs"))
    assert beta.text_source == "full_article"
    assert "Priya Raman" in beta.clean_text
    # navigation / cookie / ad / newsletter / footer noise removed
    for noise in ("We use cookies", "Sign up for our newsletter", "All rights reserved", "window.ads", "Advertisement"):
        assert noise not in beta.clean_text


def test_missing_pub_date_is_none_when_page_has_no_date_either():
    r = _collect(SourceConfig(name="Alpha Tech", type="rss", url=RSS_URL), _rss_routes())
    gamma = next(a for a in r.articles if a.title.startswith("Gamma Systems"))
    assert gamma.published_at is None
    assert gamma.text_source == "full_article"


def test_missing_date_recovered_from_page_metadata():
    routes = _rss_routes()
    # same item, but the page now carries a date
    routes["https://alpha.example.com/stories/gamma-hiring"] = (200, fixture_bytes("page_beta_hires.html"))
    r = _collect(SourceConfig(name="Alpha Tech", type="rss", url=RSS_URL), routes)
    gamma = next(a for a in r.articles if a.title.startswith("Gamma Systems"))
    assert gamma.published_at is not None and gamma.published_at.year == 2026


def test_invalid_missing_items_rejected_with_reasons():
    r = _collect(SourceConfig(name="Alpha Tech", type="rss", url=RSS_URL), _rss_routes())
    titles = [a.title for a in r.articles]
    assert "Broken link item" not in titles and "No link item" not in titles
    assert r.status.rejected.get("invalid_url") == 1
    assert r.status.rejected.get("missing_url") == 1
    assert r.status.rejected.get("missing_title", 0) == 1
    assert r.status.items_seen == 7


def test_page_fetch_failure_falls_back_to_feed_summary():
    routes = _rss_routes()
    routes["https://alpha.example.com/2026/12/07/beta-hires"] = (500, b"boom")
    r = _collect(SourceConfig(name="Alpha Tech", type="rss", url=RSS_URL), routes)
    beta = next(a for a in r.articles if a.title.startswith("Beta Labs"))
    assert beta.text_source == "feed_summary" and "appointed a new CTO" in beta.clean_text
    assert r.status.article_fetch_failures >= 1 and r.status.ok  # source still healthy


def test_fetch_full_text_disabled_makes_no_page_requests():
    calls: list[str] = []
    cfg = SourceConfig(name="Alpha Tech", type="rss", url=RSS_URL, fetch_full_text=False)
    r = _collect(cfg, _rss_routes(), calls=calls)
    assert calls == [RSS_URL]
    assert all(a.text_source in ("feed_content", "feed_summary", "none") for a in r.articles)


def test_atom_feed():
    cfg = SourceConfig(name="Beta News", type="rss", url=ATOM_URL, fetch_full_text=False)
    r = _collect(cfg, {ATOM_URL: (200, fixture_bytes("feed_atom_beta.xml"))})
    assert r.status.ok and len(r.articles) == 3
    acme = next(a for a in r.articles if "Acme" in a.title)
    assert acme.url == "https://beta.example.org/news/acme-series-a"
    assert "Northwind" in acme.clean_text
    gamma = next(a for a in r.articles if "Gamma" in a.title)
    assert gamma.clean_text == "" and gamma.text_source == "none"  # empty summary handled
    delta = next(a for a in r.articles if "Delta" in a.title)
    assert delta.url == "https://beta.example.org/news/delta-bio"  # URL taken from <id>... or link


def test_malformed_feed_reports_failure_without_raising():
    r = _collect(SourceConfig(name="Bad", type="rss", url=RSS_URL), {RSS_URL: (200, fixture_bytes("feed_malformed.xml"))})
    assert not r.status.ok and r.status.error.startswith("malformed_feed") and r.articles == []


def test_empty_feed_is_healthy_with_zero_articles():
    r = _collect(SourceConfig(name="E", type="rss", url=RSS_URL), {RSS_URL: (200, fixture_bytes("feed_empty.xml"))})
    assert r.status.ok and r.articles == []


def test_http_failure_and_timeout_isolated():
    r = _collect(SourceConfig(name="Down", type="rss", url=RSS_URL), {RSS_URL: (503, b"")})
    assert not r.status.ok and r.status.error == "feed_fetch_failed:http_503"
    r = _collect(SourceConfig(name="Slow", type="rss", url=RSS_URL), {RSS_URL: httpx.ReadTimeout("t")})
    assert not r.status.ok and r.status.error == "feed_fetch_failed:timeout"


# ------------------------------------------------------------------ HTML
def _blog_routes():
    return {
        BLOG_URL: (200, fixture_bytes("blog_index.html")),
        "https://blog.example.net/blog/post-one": (200, fixture_bytes("blog_post_one.html")),
        "https://blog.example.net/blog/post-two/": (200, fixture_bytes("blog_post_two.html")),
        "https://blog.example.net/blog/post-empty": (200, fixture_bytes("blog_post_empty.html")),
    }


def test_html_connector_extracts_clean_articles():
    cfg = SourceConfig(name="Example Blog", type="html", url=BLOG_URL, link_selector="article a[href]", link_pattern=r"/blog/post-")
    calls: list[str] = []
    r = _collect(cfg, _blog_routes(), calls=calls)
    assert r.status.ok
    # post-one (deduped across 2 anchors), post-two, post-empty, post-missing -> 4 candidate links; external/#/mailto excluded
    assert r.status.items_seen == 4
    titles = sorted(a.title for a in r.articles)
    assert "Post one: how we hire early engineers" in titles
    one = next(a for a in r.articles if a.title.startswith("Post one"))
    assert one.published_at is not None and one.published_at.isoformat().startswith("2026-12-04")
    assert one.text_source == "full_article" and "founding backend engineer" in one.clean_text
    for noise in ("We use cookies", "Sign up for our newsletter", "window.ads", "Home About"):
        assert noise not in one.clean_text
    assert not any("elsewhere.example.com" in c for c in calls)
    assert r.status.article_fetch_failures == 1  # post-missing -> 404


def test_html_empty_article_content_is_kept_but_flagged_empty():
    cfg = SourceConfig(name="Example Blog", type="html", url=BLOG_URL, link_selector="article a[href]", link_pattern=r"/blog/post-")
    r = _collect(cfg, _blog_routes())
    empty = next(a for a in r.articles if a.title.startswith("Empty post"))
    assert empty.clean_text == "" and empty.text_source == "none"
    assert r.status.rejected.get("empty_content") == 1


def test_html_index_failure_reported():
    cfg = SourceConfig(name="Example Blog", type="html", url=BLOG_URL)
    r = _collect(cfg, {BLOG_URL: (404, b"")})
    assert not r.status.ok and r.status.error == "index_fetch_failed:http_404"
