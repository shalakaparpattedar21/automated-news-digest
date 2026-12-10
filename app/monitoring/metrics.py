"""Structured (JSON) logging and run-level statistics."""
from __future__ import annotations

import json
import logging
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

_RESERVED = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime"}
_SECRET_HINTS = ("key", "token", "secret", "password", "authorization")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "event": getattr(record, "event", record.getMessage()),
        }
        for k, v in record.__dict__.items():
            if k in _RESERVED or k == "event":
                continue
            payload[k] = "***" if any(h in k.lower() for h in _SECRET_HINTS) else v
        if record.exc_info:
            payload["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None  # no stack traces in logs
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO", stream=None) -> None:
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx logs every URL at INFO
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:6]


class RunStats:
    """Counters, stage timings and per-source status for one pipeline run."""

    def __init__(self, run_id: str | None = None):
        self.run_id = run_id or new_run_id()
        self.started_at = datetime.now(timezone.utc)
        self._t0 = time.perf_counter()
        self.stage_seconds: dict[str, float] = {}
        self.counters: dict[str, int] = {}
        self.sources: list[dict] = []
        self.dedup: dict = {}
        self.http: dict = {}
        self.sections: dict[str, dict] = {}  # extra stage-specific blocks (Day 2 adds "llm")
        self.total_seconds = 0.0

    def inc(self, name: str, n: int = 1) -> None:
        self.counters[name] = self.counters.get(name, 0) + n

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        t = time.perf_counter()
        try:
            yield
        finally:
            self.stage_seconds[name] = round(time.perf_counter() - t, 4)

    def finish(self) -> None:
        self.total_seconds = round(time.perf_counter() - self._t0, 4)

    def as_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "started_at": self.started_at.isoformat(),
            "total_seconds": self.total_seconds,
            "stage_seconds": self.stage_seconds,
            "counters": self.counters,
            "http": self.http,
            "dedup": self.dedup,
            "sources": self.sources,
            **self.sections,
        }
