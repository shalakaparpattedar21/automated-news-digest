"""Day 3: FastAPI endpoints + CLI. Offline: SYNTHETIC fixtures, mocked LLM script, temp SQLite files."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.config import Settings

ROOT = Path(__file__).resolve().parent.parent
DAY2 = "tests/fixtures/day3/day2_demo.json"


def make_client(tmp_path, **kw):
    s = Settings(db_path=str(tmp_path / "api.db"), api_input_root=str(ROOT), llm_backoff_base=0.001, llm_backoff_max=0.01, **kw)
    return TestClient(create_app(s))


@pytest.fixture
def client(tmp_path):
    return make_client(tmp_path)


def test_latest_404_when_no_edition(client):
    r = client.get("/editions/latest")
    assert r.status_code == 404 and r.json()["error"]["code"] == "no_edition"
    assert client.get("/editions/latest/markdown").status_code == 404


def test_generate_from_day2_file_returns_201_with_metadata(client):
    r = client.post("/editions/generate", json={"day2_path": DAY2})
    assert r.status_code == 201
    b = r.json()
    assert b["edition_id"].startswith("ed_") and b["mode"] == "day2_file" and b["story_count"] == 9 and b["needs_review_count"] == 4
    assert b["section_counts"] == {"fundraising": 5, "talent_move": 2, "startup_hiring": 1, "company_spotlight": 1}
    assert b["stats"]["llm"]["input_tokens"] is None and b["stats"]["stories_filtered"] == 2 and b["latest_url"] == "/editions/latest"


def test_generate_then_latest_returns_same_edition_json(client):
    gen = client.post("/editions/generate", json={"day2_path": DAY2}).json()
    r = client.get("/editions/latest")
    assert r.status_code == 200
    ed = r.json()
    assert ed["edition_id"] == gen["edition_id"] and ed["schema_version"] == "edition.v1"
    assert [s["category"] for s in ed["sections"]] == ["fundraising", "talent_move", "startup_hiring", "company_spotlight"]
    first = ed["sections"][0]["stories"][0]
    assert first["source_urls"][0].startswith("https://") and "needs_review" in first


def test_latest_markdown_endpoint(client):
    client.post("/editions/generate", json={"day2_path": DAY2})
    r = client.get("/editions/latest/markdown")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown") and r.text.startswith("# Startup Digest")


def test_latest_is_the_newest_after_two_generations(client):
    a = client.post("/editions/generate", json={"day2_path": DAY2}).json()["edition_id"]
    b = client.post("/editions/generate", json={"day2_path": DAY2}).json()["edition_id"]
    assert a != b and client.get("/editions/latest").json()["edition_id"] == b


def test_edition_survives_application_restart(tmp_path):
    first = make_client(tmp_path)
    eid = first.post("/editions/generate", json={"day2_path": DAY2}).json()["edition_id"]
    second = make_client(tmp_path)  # new app + new store object on the same database file
    assert second.get("/editions/latest").json()["edition_id"] == eid
    assert "# Startup Digest" in second.get("/editions/latest/markdown").text


def test_generate_via_ingestion_file_and_mock_llm(client):
    r = client.post("/editions/generate", json={"ingestion_path": "tests/fixtures/day2/ingestion.json",
                                                "mock_llm_path": "tests/fixtures/day2/llm_script.json", "now": "2026-12-09T08:00:00Z"})
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["mode"] == "ingestion_file" and b["story_count"] == 9 and b["stats"]["llm"]["requests"] == 17
    assert client.get("/editions/latest").json()["stats"]["extractions_failed"] == 2


@pytest.mark.parametrize("body", [
    {}, {"day2_path": DAY2, "ingestion_path": "x.json"}, {"day2_path": ""}, {"day2_path": DAY2, "mock_llm_path": "x"},
    {"day2_path": DAY2, "unknown": 1}, {"day2_path": 5}, {"ingestion_path": "x.json", "now": "not-a-date"},
])
def test_invalid_request_bodies_get_422(client, body):
    r = client.post("/editions/generate", json=body)
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_request" and r.json()["error"]["details"]
    assert client.get("/editions/latest").status_code == 404  # nothing was saved


def test_malformed_json_body_is_422(client):
    r = client.post("/editions/generate", content=b"{not json", headers={"content-type": "application/json"})
    assert r.status_code == 422


def test_missing_input_file_is_404(client):
    r = client.post("/editions/generate", json={"day2_path": "data/nope.json"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "input_not_found"


@pytest.mark.parametrize("p", ["../outside.json", "../../etc/passwd", "/etc/passwd"])
def test_paths_outside_input_root_are_refused(client, p):
    r = client.post("/editions/generate", json={"day2_path": p})
    assert r.status_code == 400 and r.json()["error"]["code"] == "path_not_allowed"


def test_input_that_is_not_day2_output_is_422(client):
    r = client.post("/editions/generate", json={"day2_path": "tests/fixtures/day2/ingestion.json"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_day2_output"


def test_input_that_is_not_json_is_422(client):
    r = client.post("/editions/generate", json={"day2_path": "pytest.ini"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_json_file"


def test_day2_with_only_failures_is_not_published(tmp_path):
    bad = {"schema_version": "day2.v1", "run": {"counters": {"clusters_total": 2}}, "stories": [],
           "failures": [{"cluster_id": "c1", "stage": "llm", "code": "llm_http_401"}]}
    root = tmp_path / "in"
    root.mkdir()
    (root / "d2.json").write_text(json.dumps(bad))
    c = TestClient(create_app(Settings(db_path=str(tmp_path / "x.db"), api_input_root=str(root))))
    r = c.post("/editions/generate", json={"day2_path": "d2.json"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "no_publishable_stories"
    assert c.get("/editions/latest").status_code == 404


def test_ingestion_run_with_all_failures_is_502(client, monkeypatch):
    script = {}  # every cluster gets no scripted reply -> failures
    (ROOT / "data").mkdir(exist_ok=True)
    p = ROOT / "data" / "_all_fail_script.json"
    p.write_text(json.dumps(script))
    try:
        r = client.post("/editions/generate", json={"ingestion_path": "tests/fixtures/day2/ingestion.json", "mock_llm_path": "data/_all_fail_script.json"})
    finally:
        p.unlink()
    assert r.status_code == 502 and r.json()["error"]["code"] == "pipeline_failed"
    assert client.get("/editions/latest").status_code == 404


def test_missing_llm_credentials_is_503_not_a_crash(client, monkeypatch):
    for k in ("LLM_PROVIDER", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr("app.intelligence.llm_client.load_dotenv", lambda *a, **k: None)
    r = client.post("/editions/generate", json={"ingestion_path": "tests/fixtures/day2/ingestion.json"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "llm_not_configured" and "LLM_" in r.json()["error"]["message"]


def test_ingestion_file_without_text_is_422(client, tmp_path):
    src = json.loads((ROOT / "tests/fixtures/day2/ingestion.json").read_text())
    for c in src["clusters"]:
        for a in c["articles"]:
            a["text_chars"] = len(a.pop("clean_text", "") or "")
    (ROOT / "data").mkdir(exist_ok=True)
    p = ROOT / "data" / "_no_text.json"
    p.write_text(json.dumps(src))
    try:
        r = client.post("/editions/generate", json={"ingestion_path": "data/_no_text.json", "mock_llm_path": "tests/fixtures/day2/llm_script.json"})
    finally:
        p.unlink()
    assert r.status_code == 422 and "--include-text" in r.json()["error"]["message"]


def test_concurrent_generation_returns_409(tmp_path):
    c = make_client(tmp_path)
    import asyncio

    import app.api as api
    held = threading.Event()
    release = threading.Event()
    orig = api.run_day2

    async def slow(*a, **k):
        held.set()
        while not release.is_set():
            await asyncio.sleep(0.01)
        return await orig(*a, **k)

    api.run_day2 = slow
    try:
        results = {}

        def first():
            results["a"] = c.post("/editions/generate", json={"ingestion_path": "tests/fixtures/day2/ingestion.json",
                                                              "mock_llm_path": "tests/fixtures/day2/llm_script.json"})
        t = threading.Thread(target=first)
        t.start()
        assert held.wait(5)
        second = c.post("/editions/generate", json={"day2_path": DAY2})
        release.set()
        t.join(30)
    finally:
        api.run_day2 = orig
    assert second.status_code == 409 and second.json()["error"]["code"] == "generation_in_progress"
    assert results["a"].status_code == 201
    assert c.post("/editions/generate", json={"day2_path": DAY2}).status_code == 201  # lock released afterwards


def test_openapi_documents_endpoints(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert "post" in paths["/editions/generate"] and "get" in paths["/editions/latest"]


# ------------------------------------------------------------------ CLI
def cli(*args):
    return subprocess.run([sys.executable, "-m", "app.cli", *args], cwd=ROOT, capture_output=True, text=True, timeout=120)


def test_cli_edition_writes_files_and_stores(tmp_path):
    db, out = tmp_path / "c.db", tmp_path / "out"
    p = cli("edition", "--input", DAY2, "--out-dir", str(out), "--db", str(db), "--generated-at", "2026-12-09T09:00:00Z", "--edition-id", "ed_cli")
    assert p.returncode == 0, p.stderr
    assert (out / "edition.md").read_text(encoding="utf-8").startswith("# Startup Digest — Edition ed_cli")
    ed = json.loads((out / "edition.json").read_text(encoding="utf-8"))
    assert ed["edition_id"] == "ed_cli" and ed["generated_at"].startswith("2026-12-09T09:00:00")
    from app.publishing.store import EditionStore
    assert EditionStore(db).latest().edition_id == "ed_cli"


def test_cli_edition_is_reproducible_with_fixed_inputs(tmp_path):
    outs = []
    for i in (1, 2):
        out = tmp_path / f"o{i}"
        cli("edition", "--input", DAY2, "--out-dir", str(out), "--no-store", "--generated-at", "2026-12-09T09:00:00Z", "--edition-id", "ed_fixed")
        outs.append(((out / "edition.md").read_bytes(), (out / "edition.json").read_bytes()))
    assert outs[0] == outs[1]


def test_cli_edition_no_store_does_not_create_db(tmp_path):
    db = tmp_path / "never.db"
    p = cli("edition", "--input", DAY2, "--out-dir", str(tmp_path / "o"), "--db", str(db), "--no-store")
    assert p.returncode == 0 and not db.exists()


@pytest.mark.parametrize("args,needle", [
    (["--input", "tests/fixtures/day3/missing.json"], "not found"),
    (["--input", "tests/fixtures/day2/ingestion.json"], "schema_version"),
    (["--input", DAY2, "--generated-at", "yesterday"], "--generated-at"),
])
def test_cli_edition_errors_are_clean(tmp_path, args, needle):
    p = cli("edition", "--out-dir", str(tmp_path / "o"), "--no-store", *args)
    assert p.returncode == 2 and needle in p.stderr and "Traceback" not in p.stderr


# ------------------------------------------------------------------ frontend support: default input + CORS
def test_empty_body_uses_server_configured_default_input(tmp_path):
    c = make_client(tmp_path, default_day2_path=DAY2)
    r = c.post("/editions/generate", json={})
    assert r.status_code == 201 and r.json()["mode"] == "day2_file" and r.json()["story_count"] == 9
    assert c.get("/editions/latest").json()["edition_id"] == r.json()["edition_id"]


def test_empty_body_without_default_is_still_422(client):
    r = client.post("/editions/generate", json={})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_request" and r.json()["error"]["details"]


def test_default_input_path_is_still_confined_to_input_root(tmp_path):
    c = make_client(tmp_path, default_day2_path="../outside.json")
    assert c.post("/editions/generate", json={}).status_code == 400


def test_explicit_input_overrides_default(tmp_path):
    c = make_client(tmp_path, default_day2_path="data/nope.json")
    assert c.post("/editions/generate", json={"day2_path": DAY2}).status_code == 201


def test_cors_headers_only_when_configured(tmp_path):
    off = make_client(tmp_path)
    assert "access-control-allow-origin" not in off.get("/editions/latest", headers={"Origin": "http://localhost:5173"}).headers
    on = make_client(tmp_path, cors_origins="http://localhost:5173, http://127.0.0.1:5173")
    r = on.get("/editions/latest", headers={"Origin": "http://localhost:5173"})
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-origin" not in on.get("/editions/latest", headers={"Origin": "http://evil.example"}).headers
    pre = on.options("/editions/generate", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
                                                   "Access-Control-Request-Headers": "content-type"})
    assert pre.status_code == 200 and "POST" in pre.headers["access-control-allow-methods"]
