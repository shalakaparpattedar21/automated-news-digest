"""Live-mode orchestration + API, entirely offline: mocked news HTTP, mocked Gemini transport. Never touches the network.

All article text, companies and people below are INVENTED. Hosts use the reserved `.test` TLD so they pass the
live-mode guard that rejects example.com/.org/.net (those are reserved for the synthetic fixtures).
"""
from __future__ import annotations

import json
import re
import threading
import asyncio
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api import create_app
from app.config import Settings
from app.intelligence.llm_client import LLMConfig, LLMConfigError
from app.publishing.live import check_source_integrity, is_fixture_host
from app.publishing.service import PublishError

ROOT = Path(__file__).resolve().parent.parent
KEY = "AIza-NEVER-LEAK-THIS-KEY"
FEED = "https://feed.livepub.test/rss.xml"

TEXT_A = ("Quillstone Labs, a Berlin startup building battery diagnostics software, said on Tuesday that it has raised $9 million "
          "in a Seed round led by Fjord Capital. The company plans to hire twelve engineers and open a second lab next year. "
          "Quillstone was founded in 2025 by two former automotive engineers and already counts three carmakers as pilot customers.")
TEXT_B = ("Marrow Analytics, a Lisbon data company, announced that Priya Nandakumar has joined as chief technology officer after "
          "six years at a large cloud provider. She will lead a platform team of forty people and oversee the migration of the "
          "company's reporting product. Marrow Analytics said the appointment follows a record quarter for new customers.")


def item(title, path, text, date):
    return (f"<item><title>{title}</title><link>https://feed.livepub.test/{path}</link><pubDate>{date}</pubDate>"
            f"<description>{text}</description></item>")


def feed_xml(*items):
    return ('<?xml version="1.0"?><rss version="2.0"><channel><title>Live Pub</title><link>https://feed.livepub.test/</link>'
            "<description>d</description>" + "".join(items) + "</channel></rss>").encode()


ITEMS = [item("Quillstone Labs raises $9M Seed", "2026/12/10/quillstone", TEXT_A, "Thu, 10 Dec 2026 08:00:00 +0000"),
         item("Marrow Analytics names new CTO", "2026/12/09/marrow", TEXT_B, "Wed, 09 Dec 2026 08:00:00 +0000")]


def news_transport(calls=None, *, feed=None, second_status=503):
    body = feed if feed is not None else feed_xml(*ITEMS)

    def handler(req: httpx.Request):
        if calls is not None:
            calls.append(str(req.url))
        if str(req.url) == FEED:
            return httpx.Response(200, content=body, headers={"content-type": "application/rss+xml"})
        return httpx.Response(second_status)
    return httpx.MockTransport(handler)


def gem_reply(obj_or_text):
    text = obj_or_text if isinstance(obj_or_text, str) else json.dumps(obj_or_text)
    return {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 500, "candidatesTokenCount": 80, "totalTokenCount": 580}, "modelVersion": "gemini-test"}


def extraction_for(prompt: str, **override):
    url = re.search(r"url: (\S+)", prompt).group(1)
    if "Quillstone" in prompt:
        d = {"category": "fundraising", "relevance": "high", "relevance_reason": "Seed round", "headline": "Quillstone Labs raises $9M Seed",
             "source_urls": [url], "company": "Quillstone Labs", "round": "Seed", "amount": "$9 million", "investors": ["Fjord Capital"],
             "summary": "Quillstone Labs raised $9 million in a Seed round led by Fjord Capital.",
             "evidence": [{"field": "amount", "quote": "raised $9 million in a Seed round led by Fjord Capital", "source_url": url},
                          {"field": "summary", "quote": "raised $9 million in a Seed round led by Fjord Capital", "source_url": url}],
             "uncertain_claims": []}
    else:
        d = {"category": "talent_move", "relevance": "high", "relevance_reason": "CTO hire", "headline": "Marrow Analytics names Priya Nandakumar CTO",
             "source_urls": [url], "person": "Priya Nandakumar", "new_role": "chief technology officer",
             "summary": "Priya Nandakumar joined Marrow Analytics as chief technology officer.",
             "evidence": [{"field": "person", "quote": "Priya Nandakumar has joined as chief technology officer", "source_url": url},
                          {"field": "summary", "quote": "Priya Nandakumar has joined as chief technology officer", "source_url": url}],
             "uncertain_claims": []}
    d.update(override)
    return d


def prompt_of(req: httpx.Request) -> str:
    return json.loads(req.content)["contents"][0]["parts"][0]["text"]


def gemini_transport(reply=None, seen=None, status=200):
    def handler(req: httpx.Request):
        assert req.headers["x-goog-api-key"] == KEY and KEY not in str(req.url)
        p = prompt_of(req)
        if seen is not None:
            seen.append(p)
        if status != 200:
            return httpx.Response(status, json={"error": {"status": "UNAUTHENTICATED" if status == 401 else "UNAVAILABLE"}})
        return httpx.Response(200, json=gem_reply(reply(p) if reply else extraction_for(p)))
    return httpx.MockTransport(handler)


def cfg():
    return LLMConfig(provider="gemini", api_key=SecretStr(KEY), model="gemini-test")


@pytest.fixture(autouse=True)
def no_real_credentials(monkeypatch):
    """A developer's real .env must never leak into tests: credentials only come from an explicit llm_config."""
    def refuse(environ=None):
        raise LLMConfigError("GEMINI_API_KEY is not set")
    monkeypatch.setattr(LLMConfig, "from_env", staticmethod(refuse))


def make(tmp_path, *, news=None, llm=None, sources_extra="", **kw):
    src = tmp_path / "sources.toml"
    src.write_text('[[sources]]\nname = "Live Pub"\ntype = "rss"\nurl = "%s"\nfetch_full_text = false\n%s' % (FEED, sources_extra))
    s = Settings(db_path=str(tmp_path / "live.db"), sources_path=str(src), api_input_root=str(ROOT), max_retries=0,
                 backoff_base=0.001, backoff_max=0.002, llm_backoff_base=0.001, llm_backoff_max=0.01, **kw)
    lk = {"http_transport": news or news_transport(), "llm_config": cfg(), "llm_transport": llm or gemini_transport()}
    return TestClient(create_app(s, live_kwargs=lk)), s


def err(r):
    return r.json()["error"]["code"]


# --------------------------------------------------------------------------- full live path
def test_live_generation_end_to_end_with_mocked_news_and_gemini(tmp_path):
    c, _ = make(tmp_path)
    r = c.post("/editions/generate", json={})  # {} must mean LIVE
    assert r.status_code == 201, r.text
    assert r.json()["mode"] == "live" and r.json()["story_count"] == 2
    ed = c.get("/editions/latest").json()
    assert ed["mode"] == "live"
    ing = ed["ingestion"]
    assert ing["sources_total"] == 1 and ing["sources_succeeded"] == 1 and ing["articles_fetched"] == 2 and ing["clusters_sent_to_llm"] == 2
    assert ing["sources"][0]["name"] == "Live Pub" and ing["sources"][0]["articles_kept"] == 2
    llm = ed["stats"]["llm"]
    assert llm["provider"] == "gemini" and llm["input_tokens"] == 1000 and llm["output_tokens"] == 160 and llm["estimated_cost_usd"] is None
    urls = [u for sec in ed["sections"] for s in sec["stories"] for u in s["source_urls"]]
    assert urls and all(u.startswith("https://feed.livepub.test/") for u in urls)  # original publisher URLs, real domain
    assert not any(is_fixture_host(urlparse_host(u)) for u in urls)
    blob = json.dumps(ed) + c.get("/editions/latest/markdown").text
    assert KEY not in blob and "alpha-tech.example.com" not in blob and "example.org" not in blob
    # persisted to SQLite, not only returned
    import sqlite3
    row = sqlite3.connect(tmp_path / "live.db").execute("select json_payload from editions").fetchone()[0]
    assert KEY not in row and json.loads(row)["mode"] == "live"
    assert c.get("/editions/generate/status").json()["state"] == "succeeded"


def urlparse_host(u):
    from urllib.parse import urlparse
    return urlparse(u).hostname


def test_one_failing_source_does_not_lose_successful_results(tmp_path):
    extra = '\n[[sources]]\nname = "Down Pub"\ntype = "rss"\nurl = "https://down.livepub.test/rss.xml"\nfetch_full_text = false\n'
    c, _ = make(tmp_path, sources_extra=extra)
    r = c.post("/editions/generate", json={"mode": "live"})
    assert r.status_code == 201
    ing = c.get("/editions/latest").json()["ingestion"]
    assert ing["sources_total"] == 2 and ing["sources_succeeded"] == 1 and ing["sources_failed"] == 1
    bad = next(s for s in ing["sources"] if s["name"] == "Down Pub")
    assert bad["ok"] is False and bad["error"]


def test_each_source_is_fetched_once_per_generation(tmp_path):
    calls: list[str] = []
    c, _ = make(tmp_path, news=news_transport(calls))
    assert c.post("/editions/generate", json={}).status_code == 201
    assert calls.count(FEED) == 1


def test_all_sources_failing_is_502_and_never_falls_back_to_fixtures(tmp_path):
    c, _ = make(tmp_path, news=httpx.MockTransport(lambda q: httpx.Response(503)), default_day2_path="tests/fixtures/day3/day2_demo.json")
    r = c.post("/editions/generate", json={})
    assert r.status_code == 502 and err(r) == "no_sources_available"
    assert c.get("/editions/latest").status_code == 404
    assert c.get("/editions/generate/status").json()["error"]["code"] == "no_sources_available"


def test_empty_feed_is_502_no_articles(tmp_path):
    c, _ = make(tmp_path, news=news_transport(feed=feed_xml()))
    r = c.post("/editions/generate", json={})
    assert r.status_code == 502 and err(r) == "no_articles" and c.get("/editions/latest").status_code == 404


def test_articles_without_usable_text_are_never_sent_to_the_llm(tmp_path):
    seen: list[str] = []
    thin = feed_xml(item("Tiny note", "2026/12/10/tiny", "short", "Thu, 10 Dec 2026 08:00:00 +0000"))
    c, _ = make(tmp_path, news=news_transport(feed=thin), llm=gemini_transport(seen=seen))
    r = c.post("/editions/generate", json={})
    assert r.status_code == 502 and err(r) == "no_usable_text" and seen == []


# --------------------------------------------------------------------------- Gemini failure handling, no silent mock
def test_missing_credentials_is_503_with_actionable_message_and_no_fetching(tmp_path):
    calls: list[str] = []
    s = Settings(db_path=str(tmp_path / "x.db"), default_day2_path="tests/fixtures/day3/day2_demo.json", api_input_root=str(ROOT))
    c = TestClient(create_app(s, live_kwargs={"http_transport": news_transport(calls)}))  # no llm_config -> from_env -> refuses
    r = c.post("/editions/generate", json={})
    assert r.status_code == 503 and err(r) == "llm_not_configured" and "GEMINI_API_KEY" in r.json()["error"]["message"]
    assert calls == [] and c.get("/editions/latest").status_code == 404  # no fixture edition was produced either


def test_gemini_auth_failure_is_reported_honestly_and_nothing_is_published(tmp_path):
    c, _ = make(tmp_path, llm=gemini_transport(status=401))
    r = c.post("/editions/generate", json={})
    assert r.status_code == 502 and err(r) == "llm_auth_failed" and KEY not in r.text
    assert c.get("/editions/latest").status_code == 404


def test_gemini_unavailable_everywhere_is_502_llm_unavailable(tmp_path):
    c, _ = make(tmp_path, llm=gemini_transport(status=503))
    r = c.post("/editions/generate", json={})
    assert r.status_code == 502 and err(r) == "llm_unavailable"


def test_malformed_output_is_repaired_once_then_published(tmp_path):
    n = {"quill": 0}

    def reply(p):
        if "Quillstone" in p and n["quill"] == 0:
            n["quill"] += 1
            return "not json at all"
        return extraction_for(p)
    c, _ = make(tmp_path, llm=gemini_transport(reply))
    assert c.post("/editions/generate", json={}).status_code == 201
    ed = c.get("/editions/latest").json()
    assert ed["stats"]["stories_published"] == 2 and ed["stats"]["llm"]["repair_attempts"] == 1


def test_schema_failure_for_one_cluster_is_recorded_other_story_survives(tmp_path):
    def reply(p):
        return {"category": "not-a-category"} if "Quillstone" in p else extraction_for(p)
    c, _ = make(tmp_path, llm=gemini_transport(reply))
    assert c.post("/editions/generate", json={}).status_code == 201
    ed = c.get("/editions/latest").json()
    assert ed["stats"]["stories_published"] == 1 and ed["stats"]["extractions_failed"] == 1
    assert ed["failures"][0]["code"] == "schema_validation"


def test_live_provider_output_is_still_grounded_not_trusted(tmp_path):
    """Gemini claims $90 million; the article says $9 million. Pydantic accepts it, grounding must not."""
    def reply(p):
        if "Quillstone" not in p:
            return extraction_for(p)
        url = re.search(r"url: (\S+)", p).group(1)
        return extraction_for(p, amount="$90 million", evidence=[
            {"field": "amount", "quote": "raised $90 million in a Seed round", "source_url": url},
            {"field": "summary", "quote": "raised $9 million in a Seed round led by Fjord Capital", "source_url": url}])
    c, _ = make(tmp_path, llm=gemini_transport(reply))
    assert c.post("/editions/generate", json={}).status_code == 201
    st = next(s for sec in c.get("/editions/latest").json()["sections"] for s in sec["stories"] if s["category"] == "fundraising")
    assert "amount" in st["unverified_fields"] and st["needs_review"] is True


def test_live_cluster_cap_bounds_llm_calls_newest_first(tmp_path):
    seen: list[str] = []
    c, _ = make(tmp_path, llm=gemini_transport(seen=seen), live_max_clusters=1)
    assert c.post("/editions/generate", json={}).status_code == 201
    assert len(seen) == 1 and "Quillstone" in seen[0]  # the newer article
    ing = c.get("/editions/latest").json()["ingestion"]
    assert ing["clusters_sent_to_llm"] == 1 and ing["clusters_deferred_by_cap"] == 1


def test_live_timeout_is_504_and_nothing_published(tmp_path):
    async def slow(req):
        await asyncio.sleep(5)
        return httpx.Response(200, json=gem_reply(extraction_for(prompt_of(req))))
    c, _ = make(tmp_path, llm=httpx.MockTransport(slow), live_timeout_seconds=0.3)
    r = c.post("/editions/generate", json={})
    assert r.status_code == 504 and err(r) == "generation_timeout" and c.get("/editions/latest").status_code == 404
    assert c.post("/editions/generate", json={"mode": "fixture"}).status_code == 201  # lock was released


# --------------------------------------------------------------------------- source integrity guard
def test_integrity_guard_rejects_urls_not_fetched_in_this_run():
    from tests.synthetic_day2 import cluster, art
    cl = cluster("T", [art("S", "feed.livepub.test", "a", "T", "x" * 300, 2)])
    ok = {"stories": [{"cluster_id": "c", "source_urls": [cl.articles[0].url], "cluster_source_urls": [cl.articles[0].url]}]}
    check_source_integrity(ok, [cl])
    for bad in ("https://other.livepub.test/x", "https://alpha-tech.example.com/news/x"):
        with pytest.raises(PublishError) as ei:
            check_source_integrity({"stories": [{"cluster_id": "c", "source_urls": [bad]}]}, [cl])
        assert ei.value.code == "source_integrity_violation"
    assert is_fixture_host("beta-news.example.org") and is_fixture_host("deltadaily.example.com") and not is_fixture_host("techcrunch.com")


# --------------------------------------------------------------------------- mode selection / fixture separation
def test_fixture_mode_is_deterministic_labelled_and_makes_no_network_or_llm_calls(tmp_path):
    calls: list[str] = []
    c, _ = make(tmp_path, news=news_transport(calls))
    a = c.post("/editions/generate", json={"mode": "fixture"})
    assert a.status_code == 201 and a.json()["mode"] == "fixture" and a.json()["story_count"] == 9
    e1 = c.get("/editions/latest").json()
    c.post("/editions/generate", json={"mode": "fixture"})
    e2 = c.get("/editions/latest").json()
    assert e1["mode"] == "fixture" and e1["ingestion"] is None and calls == []
    assert e1["sections"] == e2["sections"] and e1["input"]["source_sha256"] == e2["input"]["source_sha256"]


def test_default_day2_path_never_turns_live_into_fixture(tmp_path):
    c, _ = make(tmp_path, default_day2_path="tests/fixtures/day3/day2_demo.json")
    r = c.post("/editions/generate", json={})
    assert r.status_code == 201 and r.json()["mode"] == "live"


def test_browser_cannot_send_filesystem_paths_by_default(tmp_path):
    c, _ = make(tmp_path)
    for body in ({"day2_path": "tests/fixtures/day3/day2_demo.json"}, {"ingestion_path": "tests/fixtures/day2/ingestion.json"}):
        r = c.post("/editions/generate", json=body)
        assert r.status_code == 403 and err(r) == "path_inputs_disabled"
    assert c.get("/editions/latest").status_code == 404


def test_status_endpoint_reports_only_real_stages(tmp_path):
    holder: dict = {}
    seen: list[dict] = []

    def reply(p):
        seen.append(holder["c"].app.state.status.snapshot())
        return extraction_for(p)
    c, _ = make(tmp_path, llm=gemini_transport(reply))
    holder["c"] = c
    assert c.get("/editions/generate/status").json() == {"state": "idle"}
    assert c.post("/editions/generate", json={}).status_code == 201
    assert seen and all(s["state"] == "running" and s["stage"] == "extracting" and s["clusters_total"] == 2
                        and s["provider"] == "gemini" and "percent" not in s for s in seen)
    done = c.get("/editions/generate/status").json()
    assert done["state"] == "succeeded" and done["mode"] == "live" and done["error"] is None and KEY not in json.dumps(done)
