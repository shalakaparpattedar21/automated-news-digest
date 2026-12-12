from __future__ import annotations

import asyncio
import os
from pathlib import Path

import httpx
import pytest

from app.config import Settings

FIXTURES = Path(__file__).parent / "fixtures"

# The test suite must never pick up real credentials (from the shell or a developer's .env) and must never call a real LLM.
# Scrubbed here at import time, before any test or subprocess starts; subprocess tests inherit this environment.
os.environ["DIGEST_NO_DOTENV"] = "1"
for _k in [k for k in os.environ if k.startswith(("LLM_", "GEMINI_"))]:
    del os.environ[_k]


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def make_transport(routes: dict[str, tuple[int, bytes] | Exception], calls: list[str] | None = None) -> httpx.MockTransport:
    """routes: exact URL (query ignored) -> (status, body) | exception to raise. Unknown URL -> 404."""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url.copy_with(query=None))
        if calls is not None:
            calls.append(str(request.url))
        hit = routes.get(url, routes.get(str(request.url)))
        if isinstance(hit, Exception):
            raise hit
        if hit is None:
            return httpx.Response(404, content=b"not found")
        status, body = hit
        return httpx.Response(status, content=body)

    return httpx.MockTransport(handler)


async def no_sleep(_: float) -> None:
    return None


@pytest.fixture
def settings() -> Settings:
    return Settings(max_retries=2, backoff_base=0.01, backoff_max=0.05)


@pytest.fixture
def run():
    """Run a coroutine to completion (avoids needing pytest-asyncio)."""
    return asyncio.run