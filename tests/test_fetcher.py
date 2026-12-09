from __future__ import annotations

import asyncio
import random

import httpx

from app.config import Settings
from app.ingestion.fetcher import Fetcher, parse_retry_after
from tests.conftest import no_sleep


def _fetch(settings, handler, urls, sleeps=None):
    async def go():
        async def sleep(d):
            if sleeps is not None:
                sleeps.append(d)

        async with Fetcher(settings, transport=httpx.MockTransport(handler), sleep=sleep, rng=random.Random(1)) as f:
            results = await asyncio.gather(*(f.fetch(u) for u in urls))
            return results, f.stats

    return asyncio.run(go())


def test_retries_transient_then_succeeds(settings):
    n = {"c": 0}

    def handler(req):
        n["c"] += 1
        return httpx.Response(503) if n["c"] < 3 else httpx.Response(200, content=b"ok")

    sleeps = []
    (res,), stats = _fetch(settings, handler, ["https://a.example.com/x"], sleeps)
    assert res.ok and res.content == b"ok" and res.attempts == 3
    assert stats["retries"] == 2 and len(sleeps) == 2
    assert sleeps[1] >= sleeps[0] * 0.5  # exponential trend (with jitter)


def test_permanent_4xx_not_retried(settings):
    (res,), stats = _fetch(settings, lambda r: httpx.Response(404), ["https://a.example.com/missing"])
    assert not res.ok and res.error == "http_404" and res.attempts == 1
    assert stats["http_requests"] == 1 and stats["retries"] == 0


def test_gives_up_after_max_retries(settings):
    (res,), stats = _fetch(settings, lambda r: httpx.Response(500), ["https://a.example.com/x"])
    assert not res.ok and res.attempts == settings.max_retries + 1
    assert stats["failed_urls"] == 1


def test_retry_after_header_respected(settings):
    n = {"c": 0}

    def handler(req):
        n["c"] += 1
        return httpx.Response(429, headers={"Retry-After": "3"}) if n["c"] == 1 else httpx.Response(200, content=b"x")

    sleeps = []
    (res,), _ = _fetch(settings, handler, ["https://a.example.com/x"], sleeps)
    assert res.ok and sleeps == [3.0]


def test_retry_after_too_long_fails_fast(settings):
    (res,), stats = _fetch(settings, lambda r: httpx.Response(503, headers={"Retry-After": "9999"}), ["https://a.example.com/x"])
    assert not res.ok and "retry_after_too_long" in res.error and stats["http_requests"] == 1


def test_timeout_is_retried_then_reported(settings):
    def handler(req):
        raise httpx.ReadTimeout("slow", request=req)

    (res,), stats = _fetch(settings, handler, ["https://a.example.com/x"])
    assert not res.ok and res.error == "timeout" and stats["http_requests"] == settings.max_retries + 1


def test_same_url_downloaded_once_per_run(settings):
    calls = []

    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(200, content=b"body")

    urls = ["https://a.example.com/p", "https://www.a.example.com/p/?utm_source=x", "https://a.example.com/p"]
    results, stats = _fetch(settings, handler, urls)
    assert all(r.ok for r in results) and len(calls) == 1
    assert stats["cache_hits"] == 2


def test_failures_are_cached_too(settings):
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(404)

    _fetch(settings, handler, ["https://a.example.com/x"] * 3)
    assert len(calls) == 1


def test_concurrency_is_bounded():
    s = Settings(concurrency=3, per_host_concurrency=3)
    state = {"cur": 0, "max": 0}

    async def handler(req):
        state["cur"] += 1
        state["max"] = max(state["max"], state["cur"])
        await asyncio.sleep(0.02)
        state["cur"] -= 1
        return httpx.Response(200, content=b"x")

    urls = [f"https://h{i % 5}.example.com/{i}" for i in range(20)]
    results, _ = _fetch(s, handler, urls)
    assert all(r.ok for r in results)
    assert state["max"] <= 3


def test_per_host_limit():
    s = Settings(concurrency=10, per_host_concurrency=2)
    state = {"cur": 0, "max": 0}

    async def handler(req):
        state["cur"] += 1
        state["max"] = max(state["max"], state["cur"])
        await asyncio.sleep(0.02)
        state["cur"] -= 1
        return httpx.Response(200, content=b"x")

    _fetch(s, handler, [f"https://same.example.com/{i}" for i in range(10)])
    assert state["max"] <= 2


def test_oversized_response_rejected():
    s = Settings(max_response_bytes=1000)
    (res,), _ = _fetch(s, lambda r: httpx.Response(200, content=b"x" * 5000), ["https://a.example.com/big"])
    assert not res.ok and res.error == "too_large"


def test_parse_retry_after_variants():
    assert parse_retry_after("5") == 5.0
    assert parse_retry_after(None) is None
    assert parse_retry_after("garbage") is None
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0  # date in the past -> no wait


def test_proxy_refusal_and_connect_errors_classified(settings):
    def refuse(req):
        raise httpx.ProxyError("403 Forbidden", request=req)

    (res,), stats = _fetch(settings, refuse, ["https://a.example.com/x"])
    assert not res.ok and res.error == "proxy_refused" and stats["http_requests"] == 1  # permanent: no retries

    def flaky(req):
        raise httpx.ConnectError("refused", request=req)

    (res,), stats = _fetch(settings, flaky, ["https://a.example.com/x"])
    assert res.error == "connecterror" and stats["http_requests"] == settings.max_retries + 1  # transient: retried
