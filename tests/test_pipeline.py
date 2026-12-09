from __future__ import annotations

import asyncio
import io
import json
import logging

from app.cli import demo_transport, result_to_json
from app.config import Settings, SourceConfig, load_sources
from app.monitoring.metrics import JsonFormatter, RunStats, configure_logging
from app.pipeline import run_ingestion, strip_cross_article_boilerplate
from app.models.article import Article

SOURCES = [
    SourceConfig(name="Alpha Tech", type="rss", url="https://alpha.example.com/feed.xml"),
    SourceConfig(name="Beta News", type="rss", url="https://beta.example.org/atom.xml", fetch_full_text=False),
    SourceConfig(name="Example Blog", type="html", url="https://blog.example.net/blog", link_selector="article a[href]", link_pattern="/blog/post-"),
    SourceConfig(name="Always Down", type="rss", url="https://down.example.com/feed.xml"),
    SourceConfig(name="Garbled Feed", type="rss", url="https://garbled.example.com/feed.xml"),
]
SETTINGS = Settings(max_retries=1, backoff_base=0.001, backoff_max=0.002)


def _run(sources=SOURCES, settings=SETTINGS):
    return asyncio.run(run_ingestion(sources, settings, transport=demo_transport(), run_id="test-run"))


def test_partial_source_failures_do_not_stop_the_run():
    res = _run()
    c = res.stats.counters
    assert c["sources_total"] == 5 and c["sources_succeeded"] == 3 and c["sources_failed"] == 2
    by_name = {s["name"]: s for s in res.stats.sources}
    assert by_name["Always Down"]["error"] == "feed_fetch_failed:http_503"
    assert by_name["Garbled Feed"]["error"].startswith("malformed_feed")
    assert c["articles_fetched"] == len(res.articles) > 0
    assert res.stats.http["retries"] >= 1  # the 503 source was retried before giving up


def test_cross_source_story_clustering_end_to_end():
    res = _run()
    acme = [c for c in res.clusters if "Acme" in c.canonical_title]
    assert len(acme) == 1, [c.canonical_title for c in res.clusters]
    cl = acme[0]
    assert {"Alpha Tech", "Beta News"} <= set(cl.source_names)
    assert cl.n_exact_duplicates_merged == 1  # the http://www... tracking-param twin inside the Alpha feed
    assert len(cl.source_urls) >= 3
    c = res.stats.counters
    assert c["exact_duplicates_removed"] == 1 and c["story_clusters"] == len(res.clusters)
    assert c["similarity_comparisons"] >= 1


def test_run_is_deterministic():
    a, b = _run(), _run()
    assert [c.cluster_id for c in a.clusters] == [c.cluster_id for c in b.clusters]
    assert result_to_json(a)["clusters"] == result_to_json(b)["clusters"]


def test_json_output_is_serializable_and_omits_full_text_by_default():
    res = _run()
    data = json.loads(json.dumps(result_to_json(res)))
    art = data["clusters"][0]["articles"][0]
    assert "clean_text" not in art and "text_preview" in art and "text_chars" in art
    assert "clean_text" in result_to_json(res, include_text=True)["clusters"][0]["articles"][0]
    assert data["run"]["run_id"] == "test-run" and "stage_seconds" in data["run"]


def test_all_sources_failing_yields_empty_result_not_exception():
    res = _run([SOURCES[3], SOURCES[4]])
    assert res.clusters == [] and res.articles == [] and res.stats.counters["sources_failed"] == 2


def test_cross_article_boilerplate_removed_per_source():
    arts = [Article(article_id=str(i), title=f"T{i}", url=f"https://e.com/{i}", normalized_url=f"https://e.com/{i}", published_at=None,
                    source_name="S", clean_text=f"Distinct reporting number {i} about something.\nGet our free daily startup briefing in your inbox.",
                    text_source="full_article") for i in range(5)]
    assert strip_cross_article_boilerplate(arts, 3) == 1
    assert all("daily startup briefing" not in a.clean_text for a in arts)
    # too few docs -> nothing inferred
    few = arts[:2]
    assert strip_cross_article_boilerplate(few, 3) == 0


def test_load_sources_validates(tmp_path):
    f = tmp_path / "s.toml"
    f.write_text('[[sources]]\nname="A"\ntype="rss"\nurl="https://a.com/f"\n[[sources]]\nname="B"\ntype="rss"\nurl="https://b.com/f"\nenabled=false\n')
    assert [s.name for s in load_sources(f)] == ["A"]
    f.write_text('[[sources]]\nname="A"\ntype="rss"\nurl="ftp://a.com/f"\n')
    try:
        load_sources(f)
        raise AssertionError("expected validation error")
    except ValueError:
        pass
    f.write_text('[[sources]]\nname="A"\ntype="rss"\nurl="https://a.com"\n[[sources]]\nname="A"\ntype="rss"\nurl="https://b.com"\n')
    try:
        load_sources(f)
        raise AssertionError("expected duplicate-name error")
    except ValueError as e:
        assert "unique" in str(e)


def test_structured_logging_json_and_secret_redaction():
    buf = io.StringIO()
    configure_logging("INFO", stream=buf)
    logging.getLogger("t").info("x", extra={"event": "evt", "run_id": "r1", "api_key": "sk-secret", "n": 3})
    rec = json.loads(buf.getvalue().strip().splitlines()[-1])
    assert rec["event"] == "evt" and rec["run_id"] == "r1" and rec["n"] == 3
    assert rec["api_key"] == "***" and "sk-secret" not in buf.getvalue()


def test_runstats_stage_timer_and_counters():
    s = RunStats("r")
    with s.stage("a"):
        pass
    s.inc("x"); s.inc("x", 2); s.finish()
    d = s.as_dict()
    assert d["counters"]["x"] == 3 and "a" in d["stage_seconds"] and d["run_id"] == "r"


def test_settings_from_env(monkeypatch):
    monkeypatch.setenv("DIGEST_CONCURRENCY", "3")
    monkeypatch.setenv("DIGEST_TITLE_THRESHOLD", "90")
    s = Settings.from_env()
    assert s.concurrency == 3 and s.title_threshold == 90.0
