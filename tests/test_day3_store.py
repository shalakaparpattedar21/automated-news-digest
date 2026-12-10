"""Day 3: SQLite persistence."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.publishing.digest import build_edition, render_markdown
from app.publishing.store import DuplicateEditionError, EditionStore, StoreError

DAY2 = json.loads((Path(__file__).parent / "fixtures/day3/day2_demo.json").read_text(encoding="utf-8"))


def make(i: int, **kw):
    ed = build_edition(DAY2, generated_at=datetime(2026, 12, 9, 9, i, tzinfo=timezone.utc), edition_id=f"ed_{i}")
    return ed, render_markdown(ed)


def test_save_and_latest_roundtrip(tmp_path):
    store = EditionStore(tmp_path / "d.db")
    assert store.latest() is None and store.count() == 0
    ed, md = make(1)
    row = store.save(ed, md)
    got = store.latest()
    assert got.edition_id == "ed_1" and got.markdown == md and got.story_count == 9 and got.needs_review_count == 4
    assert json.loads(got.json_payload)["edition_id"] == "ed_1" and row.seq == got.seq


def test_latest_is_most_recently_saved(tmp_path):
    store = EditionStore(tmp_path / "d.db")
    for i in (1, 2, 3):
        store.save(*make(i))
    assert store.latest().edition_id == "ed_3" and store.count() == 3 and store.get("ed_2").edition_id == "ed_2"
    assert store.get("missing") is None


def test_latest_follows_insertion_order_not_generated_at(tmp_path):
    store = EditionStore(tmp_path / "d.db")
    store.save(*make(5))
    store.save(*make(1))  # earlier generated_at, saved later
    assert store.latest().edition_id == "ed_1"


def test_survives_restart(tmp_path):
    path = tmp_path / "sub" / "d.db"  # parent folder is created
    EditionStore(path).save(*make(1))
    again = EditionStore(path)  # a brand-new object == application restart
    assert again.latest().edition_id == "ed_1"


def test_duplicate_id_rejected_and_nothing_half_written(tmp_path):
    store = EditionStore(tmp_path / "d.db")
    store.save(*make(1))
    with pytest.raises(DuplicateEditionError):
        store.save(*make(1))
    assert store.count() == 1


def test_failed_write_rolls_back(tmp_path):
    store = EditionStore(tmp_path / "d.db")
    ed, md = make(1)
    with pytest.raises(StoreError):
        store.save(ed, None)  # NOT NULL violation on markdown -> rollback
    assert store.count() == 0


def test_sql_is_parameterized(tmp_path):
    store = EditionStore(tmp_path / "d.db")
    store.save(*make(1))
    assert store.get("ed_1' OR '1'='1") is None


def test_unopenable_database_is_a_store_error(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(StoreError):
        EditionStore(blocker / "d.db")


def test_corrupt_database_file_is_a_store_error(tmp_path):
    p = tmp_path / "d.db"
    p.write_bytes(b"this is not a sqlite database" * 50)
    with pytest.raises(StoreError):
        EditionStore(p)


def test_schema_columns(tmp_path):
    EditionStore(tmp_path / "d.db")
    cols = {r[1] for r in sqlite3.connect(tmp_path / "d.db").execute("PRAGMA table_info(editions)")}
    assert {"edition_id", "generated_at", "json_payload", "markdown", "story_count", "needs_review_count", "source_sha256"} <= cols
