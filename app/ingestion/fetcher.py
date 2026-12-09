"""Shared async HTTP fetcher: one AsyncClient, bounded concurrency, retries, in-run URL cache.

Policy
  * ONE httpx.AsyncClient (connection pooling / keep-alive) for the whole run.
  * Global semaphore + per-host semaphore bound in-flight requests.
  * Retry only transient failures: timeouts, connection/read errors, 408/425/429/5xx(500,502,503,504).
    Other 4xx, invalid URLs, too-large bodies and proxy refusals are permanent and never retried.
  * Backoff = min(max, base * 2^(attempt-1)) with jitter in [0.5, 1.0]; Retry-After (seconds or HTTP date)
    overrides it for 429/503, but a Retry-After longer than `max_retry_after` fails fast instead of stalling.
  * Semaphore slots are released while sleeping, so a backing-off request does not block others.
  * Every URL is fetched at most once per run: concurrent and repeated requests share one task, and
    failures are cached too (no hammering a broken URL).
  * Responses are streamed and aborted past `max_response_bytes` (bounded memory).
Fetcher.fetch() never raises for HTTP/network problems; it returns a FetchResult.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from collections import defaultdict
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from typing import Awaitable, Callable
from urllib.parse import urlsplit

import httpx

from app.config import Settings
from app.deduplication.url_normalizer import safe_normalize

log = logging.getLogger("fetcher")

RETRYABLE_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})


@dataclass(slots=True)
class FetchResult:
    url: str
    ok: bool
    status: int | None = None
    content: bytes | None = None
    error: str | None = None  # stable short code: http_404, timeout, connect_error, too_large, ...
    attempts: int = 0
    elapsed_s: float = 0.0


def parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, (when - (now or datetime.now(timezone.utc))).total_seconds())
    except (TypeError, ValueError):
        return None


class Fetcher:
    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: random.Random | None = None,
    ):
        self.s = settings
        self._transport = transport
        self._sleep = sleep
        self._rng = rng or random.Random()
        self._client: httpx.AsyncClient | None = None
        self._global = asyncio.Semaphore(settings.concurrency)
        self._hosts: dict[str, asyncio.Semaphore] = defaultdict(lambda: asyncio.Semaphore(settings.per_host_concurrency))
        self._tasks: dict[str, asyncio.Task[FetchResult]] = {}
        self.stats = {"http_requests": 0, "cache_hits": 0, "retries": 0, "failed_urls": 0, "ok_urls": 0}

    async def __aenter__(self) -> "Fetcher":
        s = self.s
        self._client = httpx.AsyncClient(
            transport=self._transport,
            timeout=httpx.Timeout(s.read_timeout, connect=s.connect_timeout),
            limits=httpx.Limits(max_connections=s.concurrency * 2, max_keepalive_connections=s.concurrency),
            headers={"User-Agent": s.user_agent, "Accept": "text/html,application/xhtml+xml,application/xml,application/rss+xml,application/atom+xml;q=0.9,*/*;q=0.5"},
            follow_redirects=True,
            max_redirects=5,
        )
        return self

    async def __aexit__(self, *exc) -> None:
        if self._client:
            await self._client.aclose()

    # ------------------------------------------------------------------ public
    async def fetch(self, url: str) -> FetchResult:
        key = safe_normalize(url) or url
        task = self._tasks.get(key)
        if task is not None:
            self.stats["cache_hits"] += 1
        else:
            task = asyncio.ensure_future(self._fetch_with_retries(url))
            self._tasks[key] = task
        return await asyncio.shield(task)

    # --------------------------------------------------------------- internals
    async def _fetch_with_retries(self, url: str) -> FetchResult:
        t0 = time.perf_counter()
        host = urlsplit(url).hostname or ""
        attempts = 0
        result = FetchResult(url=url, ok=False, error="not_attempted")
        while True:
            attempts += 1
            async with self._global, self._hosts[host]:
                ok, status, body, error, retry_after, retryable = await self._attempt(url)
            if ok:
                result = FetchResult(url, True, status, body, None, attempts, time.perf_counter() - t0)
                self.stats["ok_urls"] += 1
                return result
            result = FetchResult(url, False, status, None, error, attempts, time.perf_counter() - t0)
            if not retryable or attempts > self.s.max_retries:
                break
            delay = self._delay(attempts, retry_after)
            if delay is None:  # Retry-After too long: fail fast
                result.error = f"{error}_retry_after_too_long"
                break
            self.stats["retries"] += 1
            log.debug("retrying", extra={"event": "http_retry", "url": url, "attempt": attempts, "delay_s": round(delay, 3), "reason": error})
            await self._sleep(delay)
        self.stats["failed_urls"] += 1
        return result

    def _delay(self, attempt: int, retry_after: float | None) -> float | None:
        if retry_after is not None:
            return None if retry_after > self.s.max_retry_after else retry_after
        base = min(self.s.backoff_max, self.s.backoff_base * (2 ** (attempt - 1)))
        return base * self._rng.uniform(0.5, 1.0)

    async def _attempt(self, url: str):
        """One HTTP attempt -> (ok, status, body, error, retry_after, retryable)."""
        assert self._client is not None
        self.stats["http_requests"] += 1
        try:
            async with self._client.stream("GET", url) as resp:
                status = resp.status_code
                if 200 <= status < 300:
                    declared = resp.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > self.s.max_response_bytes:
                        return False, status, None, "too_large", None, False
                    chunks: list[bytes] = []
                    size = 0
                    async for chunk in resp.aiter_bytes():
                        size += len(chunk)
                        if size > self.s.max_response_bytes:
                            return False, status, None, "too_large", None, False
                        chunks.append(chunk)
                    return True, status, b"".join(chunks), None, None, False
                retry_after = parse_retry_after(resp.headers.get("retry-after"))
                return False, status, None, f"http_{status}", retry_after, status in RETRYABLE_STATUS
        except httpx.TimeoutException:
            return False, None, None, "timeout", None, True
        except (httpx.UnsupportedProtocol, httpx.InvalidURL):
            return False, None, None, "invalid_url", None, False
        except httpx.TooManyRedirects:
            return False, None, None, "too_many_redirects", None, False
        except httpx.ProxyError:  # proxy policy/auth refusal is deterministic: retrying only wastes time
            return False, None, None, "proxy_refused", None, False
        except httpx.TransportError as exc:  # connect/read/protocol errors: transient
            return False, None, None, type(exc).__name__.lower(), None, True
        except httpx.HTTPError as exc:
            return False, None, None, type(exc).__name__.lower(), None, False
