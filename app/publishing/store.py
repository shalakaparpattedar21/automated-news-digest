"""Day 3: SQLite persistence for editions (stdlib sqlite3, no ORM).

One short-lived connection per operation; every write runs in a transaction (`with conn:` commits on success and
rolls back on error). All SQL is parameterized. The database is the source of truth for both the JSON payload
and the Markdown, so they can never drift apart or point at a missing file.
"""
from __future__ import annotations

import contextlib
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.publishing.digest import Edition

SCHEMA = """
CREATE TABLE IF NOT EXISTS editions (
    seq                  INTEGER PRIMARY KEY AUTOINCREMENT,   -- insertion order; 'latest' = highest seq
    edition_id           TEXT NOT NULL UNIQUE,
    generated_at         TEXT NOT NULL,
    created_at           TEXT NOT NULL,
    day2_run_id          TEXT,
    source_sha256        TEXT NOT NULL,
    story_count          INTEGER NOT NULL,
    needs_review_count   INTEGER NOT NULL,
    json_payload         TEXT NOT NULL,
    markdown             TEXT NOT NULL
);
"""


class StoreError(RuntimeError):
    """Database problem (unreadable file, locked, corrupt)."""


class DuplicateEditionError(StoreError):
    pass


@dataclass(frozen=True)
class StoredEdition:
    seq: int
    edition_id: str
    generated_at: str
    created_at: str
    story_count: int
    needs_review_count: int
    json_payload: str
    markdown: str


class EditionStore:
    def __init__(self, db_path: str | Path):
        self.path = Path(db_path)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._connect() as conn:
                conn.execute(SCHEMA)
        except (sqlite3.Error, OSError) as exc:
            raise StoreError(f"cannot open database {self.path}: {exc}") from exc

    @contextlib.contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:  # transaction: commit on success, rollback on exception
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _row(r: sqlite3.Row | None) -> StoredEdition | None:
        return None if r is None else StoredEdition(
            r["seq"], r["edition_id"], r["generated_at"], r["created_at"], r["story_count"], r["needs_review_count"],
            r["json_payload"], r["markdown"])

    def save(self, edition: Edition, markdown: str) -> StoredEdition:
        payload = edition.model_dump_json(indent=2)
        try:
            with self._connect() as conn:
                cur = conn.execute(
                    "INSERT INTO editions (edition_id, generated_at, created_at, day2_run_id, source_sha256, story_count,"
                    " needs_review_count, json_payload, markdown) VALUES (?,?,?,?,?,?,?,?,?)",
                    (edition.edition_id, edition.generated_at.isoformat(), datetime.now(timezone.utc).isoformat(),
                     edition.input.day2_run_id, edition.input.source_sha256, edition.stats.stories_published,
                     edition.stats.stories_needs_review, payload, markdown))
                row = conn.execute("SELECT * FROM editions WHERE seq = ?", (cur.lastrowid,)).fetchone()
        except sqlite3.IntegrityError as exc:
            raise DuplicateEditionError(f"edition {edition.edition_id} already exists") from exc
        except sqlite3.Error as exc:
            raise StoreError(f"could not save edition: {exc}") from exc
        return self._row(row)  # type: ignore[return-value]

    def latest(self) -> StoredEdition | None:
        try:
            with self._connect() as conn:
                return self._row(conn.execute("SELECT * FROM editions ORDER BY seq DESC LIMIT 1").fetchone())
        except sqlite3.Error as exc:
            raise StoreError(f"could not read latest edition: {exc}") from exc

    def get(self, edition_id: str) -> StoredEdition | None:
        try:
            with self._connect() as conn:
                return self._row(conn.execute("SELECT * FROM editions WHERE edition_id = ?", (edition_id,)).fetchone())
        except sqlite3.Error as exc:
            raise StoreError(f"could not read edition: {exc}") from exc

    def count(self) -> int:
        with self._connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM editions").fetchone()[0]
