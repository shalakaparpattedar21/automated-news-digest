"""Day 3: minimal FastAPI publishing API.

Run:  python -m uvicorn app.api:create_app --factory
The app is built by a factory (no work at import time) so tests can inject settings and a temp database.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.config import Settings
from app.publishing.digest import Edition, EditionStats
from app.publishing.live import RunStatus, run_live
from app.publishing.service import PublishError, generate_from_day2, load_json_file, resolve_input_path, run_day2
from app.publishing.store import DuplicateEditionError, EditionStore, StoreError

log = logging.getLogger("api")


class GenerateRequest(BaseModel):
    """Normal browser use: {"mode": "live"} (default) or {"mode": "fixture"}. The server alone decides which files/credentials are used.

    day2_path / ingestion_path are for local tooling only and are refused unless DIGEST_ALLOW_PATH_INPUTS=true."""
    model_config = ConfigDict(extra="forbid")

    mode: Literal["live", "fixture"] | None = Field(None, description="live (default): real sources + real LLM. fixture: synthetic demo data")
    day2_path: str | None = Field(None, min_length=1, description="Path to an existing Day 2 JSON (needs DIGEST_ALLOW_PATH_INPUTS)")
    ingestion_path: str | None = Field(None, min_length=1, description="Path to a Day 1 JSON with text; Day 2 is run on it (needs DIGEST_ALLOW_PATH_INPUTS)")
    mock_llm_path: str | None = Field(None, min_length=1, description="With ingestion_path only: replay a scripted mock LLM (offline demo)")
    now: datetime | None = Field(None, description="With ingestion_path only: ranking reference time (default: current time)")

    @model_validator(mode="after")
    def _one_input(self) -> "GenerateRequest":
        if self.day2_path is not None and self.ingestion_path is not None:
            raise ValueError("provide exactly one of day2_path or ingestion_path")
        paths = self.day2_path is not None or self.ingestion_path is not None
        if paths and self.mode is not None:
            raise ValueError("mode cannot be combined with day2_path/ingestion_path")
        if self.day2_path and (self.mock_llm_path or self.now):
            raise ValueError("mock_llm_path and now only apply together with ingestion_path")
        if not paths and (self.mock_llm_path or self.now):
            raise ValueError("mock_llm_path and now only apply together with ingestion_path")
        return self


class GenerateResponse(BaseModel):
    edition_id: str
    generated_at: datetime
    mode: str
    story_count: int
    section_counts: dict[str, int]
    needs_review_count: int
    stats: EditionStats
    latest_url: str = "/editions/latest"


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def _err_details(message: str) -> JSONResponse:
    """Same body shape as a request-validation failure, for the 'no input given' case."""
    return JSONResponse(status_code=422, content={"error": {"code": "invalid_request", "message": "invalid request body",
                                                            "details": [{"field": "body", "message": message}]}})


def create_app(settings: Settings | None = None, store: EditionStore | None = None, *, live_kwargs: dict | None = None) -> FastAPI:
    """`live_kwargs` (http_transport, llm_transport, llm_client, llm_config) is a test seam; production leaves it empty."""
    settings = settings or Settings.from_env()
    store = store or EditionStore(settings.db_path)
    app = FastAPI(title="News Digest publishing API", version="0.3.0")
    app.state.store, app.state.settings = store, settings
    status = RunStatus()
    app.state.status = status
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    if origins:  # only needed when a browser app is served from a different origin than the API
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"], allow_headers=["Content-Type"])
    busy = threading.Lock()  # one generation at a time; a second concurrent request gets 409 instead of racing

    @app.exception_handler(PublishError)
    async def _publish_error(_: Request, exc: PublishError):
        return _err(exc.status, exc.code, exc.message)

    @app.exception_handler(StoreError)
    async def _store_error(_: Request, exc: StoreError):
        log.error("store_error", extra={"event": "store_error", "error": type(exc).__name__})
        return _err(500, "storage_error", "the edition database could not be read or written")

    @app.exception_handler(RequestValidationError)
    async def _bad_request(_: Request, exc: RequestValidationError):
        errs = [{"field": ".".join(str(x) for x in e["loc"][1:]) or "body", "message": e["msg"]} for e in exc.errors()]
        return JSONResponse(status_code=422, content={"error": {"code": "invalid_request", "message": "invalid request body", "details": errs}})

    @app.post("/editions/generate", response_model=GenerateResponse, status_code=201)
    async def generate(req: GenerateRequest) -> GenerateResponse:
        if not busy.acquire(blocking=False):
            raise PublishError(409, "generation_in_progress", "an edition is already being generated; retry shortly")
        mode = "imported" if (req.day2_path or req.ingestion_path) else (req.mode or "live")
        status.start(mode)
        try:
            gen = await _generate(req, mode)
            status.finish()
            ed = gen.edition
            return GenerateResponse(edition_id=ed.edition_id, generated_at=ed.generated_at, mode=ed.mode,
                                    story_count=ed.stats.stories_published, section_counts=ed.counts,
                                    needs_review_count=ed.stats.stories_needs_review, stats=ed.stats)
        except PublishError as exc:
            status.finish((exc.code, exc.message))
            raise
        except DuplicateEditionError:
            status.finish(("edition_exists", "an edition with this id already exists"))
            raise PublishError(409, "edition_exists", "an edition with this id already exists") from None
        except BaseException as exc:
            status.finish(("internal_error", type(exc).__name__))
            raise
        finally:
            busy.release()

    async def _generate(req: GenerateRequest, mode: str):
        if mode == "live":
            try:
                return await asyncio.wait_for(run_live(settings, store, status, **(live_kwargs or {})), settings.live_timeout_seconds)
            except asyncio.TimeoutError:
                raise PublishError(504, "generation_timeout",
                                   f"live generation exceeded {settings.live_timeout_seconds}s and was stopped; nothing was published") from None
        if mode == "fixture":
            status.update(stage="publishing")
            path = Path(settings.default_day2_path or settings.fixture_day2_path)
            if not path.is_file():
                raise PublishError(404, "fixture_not_found", "the synthetic fixture file is missing on the server")
            return generate_from_day2(load_json_file(path), store, mode="fixture")
        if not settings.allow_path_inputs:
            raise PublishError(403, "path_inputs_disabled", "file-path inputs are disabled on this server; use mode live or fixture")
        root = settings.api_input_root
        if req.day2_path:
            return generate_from_day2(load_json_file(resolve_input_path(req.day2_path, root)), store)
        ingestion = resolve_input_path(req.ingestion_path, root)  # type: ignore[arg-type]
        mock = resolve_input_path(req.mock_llm_path, root) if req.mock_llm_path else None
        day2 = await run_day2(ingestion, settings, mock_llm_file=mock, now=req.now)
        try:
            return generate_from_day2(day2, store)
        except PublishError as exc:
            if exc.code == "no_publishable_stories":
                raise PublishError(502, "pipeline_failed", exc.message) from None
            raise

    @app.get("/editions/generate/status")
    def generate_status() -> dict:
        return status.snapshot()

    @app.get("/editions/latest", response_model=Edition)
    def latest() -> Any:
        stored = store.latest()
        if stored is None:
            raise PublishError(404, "no_edition", "no edition has been generated yet; POST /editions/generate first")
        return JSONResponse(content=json.loads(stored.json_payload))

    @app.get("/editions/latest/markdown", response_class=PlainTextResponse)
    def latest_markdown() -> PlainTextResponse:
        stored = store.latest()
        if stored is None:
            raise PublishError(404, "no_edition", "no edition has been generated yet; POST /editions/generate first")
        return PlainTextResponse(stored.markdown, media_type="text/markdown; charset=utf-8")

    return app
