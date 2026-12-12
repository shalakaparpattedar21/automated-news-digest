# Day 3 — Digest Builder, Publishing API & Persistence

Day 3 turns the ranked Day 2 stories into a newsletter (`edition.md`), a structured `edition.json`, stores both in SQLite, and serves the latest edition over a small FastAPI app. Day 1 and Day 2 logic is unchanged; the only edits to existing files are two new settings in `app/config.py` and a new `edition` subcommand in `app/cli.py`.

All results below come from the **synthetic** Day 2 demo data and a **mocked** LLM. No live LLM, news site or Windows machine was used by me; see Limitations.

## Architecture

```
Day 1 ingestion JSON --(Day 2 pipeline)--> day2.v1 JSON --> build_edition --> Edition (JSON)  ──┐
                                                                  └─> render_markdown --> Markdown ──┤
                                                                                                     ▼
                              CLI: edition                       SQLite table `editions` (JSON + Markdown + metadata)
                              API: POST /editions/generate  ──►  API: GET /editions/latest, /editions/latest/markdown
```

| File | Role |
|---|---|
| `app/publishing/digest.py` | Pure functions: validate Day 2 input, build the `Edition` model, render Markdown. No I/O. |
| `app/publishing/store.py` | `EditionStore`: SQLite (stdlib `sqlite3`), transactions, parameterized SQL. |
| `app/publishing/service.py` | Orchestration shared by CLI and API: path safety, file loading, `generate_from_day2`, `run_day2`. |
| `app/api.py` | `create_app()` factory, request/response models, error mapping. |
| `app/cli.py` | `edition` subcommand. |

## Design decisions (and why)

- **The edition is built only from Day 2 output.** Every sentence is an extracted field, a fixed label, or a number counted from the Day 2 result. There is no second LLM call in Day 3, so Day 3 cannot introduce new claims.
- **Grounding drives what is printed.** Day 2 grades every field (`supported`, `partial`, `ambiguous`, `unsupported`, `missing`). Fields graded `unsupported`/`ambiguous` stay in `edition.json` (with `unverified_fields`) but are **not shown in the Markdown body**; they are disclosed inside the review note instead (e.g. "amount ($18M) not found in the source text"). If the LLM headline is unsupported, the headline falls back to the article's own title (`headline_from_source_title: true`). Partly confirmed investor/role lists are labelled "(only partly confirmed)".
- **`needs_review` and conflicts are never dropped.** Review reasons are kept verbatim (`review_reasons`) and translated to plain English (`review_notes`). Conflicting records point at each other (`conflicts_with` with the counterpart headline).
- **Ranking order is Day 2's.** Stories are grouped by category and sorted by Day 2's overall `rank` (tie: cluster id), so order is the same however the input file is shuffled.
- **Empty sections stay visible** ("No stories in this section for this edition.") so the four-section layout is stable for a frontend.
- **An all-failed run is not published as an empty edition.** If Day 2 produced zero stories and had failures (or everything was skipped), generation returns an error (422 for a file, 502 when the API ran Day 2 itself). A genuinely quiet run (no stories, no failures) does produce an empty edition.
- **SQLite holds JSON and Markdown together.** One row per edition, written in one transaction, so the two outputs cannot diverge or point at a missing file. "Latest" is the highest autoincrement `seq` (insertion order), not the timestamp, so clock changes cannot reorder it. One short connection per operation; `with conn:` commits or rolls back.
- **API input is a file path, restricted to a folder.** The API has no authentication, so `day2_path` / `ingestion_path` must resolve inside `DIGEST_API_INPUT_ROOT` (default: the working directory); anything else gets 400. This stops "read any file on the server".
- **One generation at a time.** A process-wide lock; a second concurrent request gets 409 rather than racing two LLM runs.
- **App factory.** `create_app()` does no work at import time, so tests can inject a temp database and settings.
- **Usage and cost are passed through, never computed.** Token counts and cost come from Day 2's `run.llm` block and stay `null` when the provider reported nothing.

## Edition JSON (`edition.v1`)

Top level: `edition_id`, `generated_at`, `scope_note`, `input` (Day 2 run id, ingestion run id, ranking reference time, `source_sha256` of the Day 2 content), `counts` (stories per section), `stats`, `sections` (always the four, in fixed order), `filtered_out`, `duplicates_merged`, `failures`, `skipped`.

Each story: `rank`, `section_rank`, `cluster_id`, `headline`, `headline_from_source_title`, `data` (all extracted fields), `unverified_fields`, `partial_fields`, `summary`, `source_urls` (exact Day 1 URLs), `published_at` (earliest article date, `null` if none), `needs_review`, `review_reasons`, `review_notes`, `uncertain_claims`, `conflicts_with`, `merged_duplicate_cluster_ids`, `score`, `support_level`, `verification_score`. The full per-component ranking breakdown stays in the Day 2 file.

`stats`: clusters processed/extracted, stories published, filtered, duplicates merged, conflicts flagged, stories needing review, extractions failed/skipped, inputs truncated, source URLs and distinct source domains in published stories, and `llm` (provider, model, requests, retries, repair attempts, input/output tokens, `usage_complete`, `estimated_cost_usd`). `articles_processed` is always `null`: the Day 2 output does not carry the Day 1 article total, and it is not guessed.

`edition_id` format: `ed_<UTC timestamp>_<8 hex random>` (override with `--edition-id`).

## API

Start: `python -m uvicorn app.api:create_app --factory --port 8000`. Interactive docs at `/docs`. Errors always look like `{"error": {"code": "...", "message": "..."}}`.

### POST /editions/generate  → 201

> **Updated for live generation, see [LIVE.md](LIVE.md).** The normal body is `{"mode": "live"}` (default, also for `{}`) or `{"mode": "fixture"}`. The server alone chooses sources, files and credentials. The path inputs below are refused with 403 `path_inputs_disabled` unless `DIGEST_ALLOW_PATH_INPUTS=true`, and their `mode` in the response is `imported`.

Body (path inputs, local tooling only):

| Field | Meaning |
|---|---|
| `day2_path` | Existing Day 2 JSON (offline mode, no LLM). |
| `ingestion_path` | Day 1 JSON written with `--include-text`; the existing Day 2 pipeline is run on it (LLM from `LLM_*` env vars). |
| `mock_llm_path` | With `ingestion_path` only: replay a scripted mock LLM (offline demo). |
| `now` | With `ingestion_path` only: ranking reference time (ISO). |

Response: `edition_id`, `generated_at`, `mode`, `story_count`, `section_counts`, `needs_review_count`, `stats`, `latest_url`.

| Status | Code | When |
|---|---|---|
| 201 | | edition generated and stored |
| 403 | `path_inputs_disabled` | `day2_path`/`ingestion_path` sent while `DIGEST_ALLOW_PATH_INPUTS` is false |
| 503 | `llm_not_configured` (live) | no Gemini credentials; no fixture fallback |
| 502 | `no_sources_available`, `no_articles`, `no_usable_text`, `llm_auth_failed`, `llm_unavailable`, `pipeline_failed` (live) | see LIVE.md |
| 504 | `generation_timeout` (live) | exceeded `DIGEST_LIVE_TIMEOUT_SECONDS` |
| 400 | `path_not_allowed` | path outside the input root |
| 404 | `input_not_found` | file does not exist |
| 409 | `generation_in_progress` | another generation is running |
| 422 | `invalid_request` | bad body (none/both inputs, unknown field, wrong type, bad date) |
| 422 | `invalid_json_file`, `invalid_day2_output`, `invalid_ingestion_file`, `invalid_mock_script` | input file unusable (the ingestion error tells you to re-run with `--include-text`) |
| 422 | `no_publishable_stories` | Day 2 file has no stories and recorded failures |
| 502 | `pipeline_failed` | Day 2 run produced no stories and had failures |
| 503 | `llm_not_configured` | `ingestion_path` without `mock_llm_path` and no `LLM_*` credentials |
| 500 | `storage_error` | SQLite could not be read/written (details only in the server log) |

### GET /editions/latest → 200 / 404

Returns the stored edition JSON; 404 `no_edition` if none exists. Also `GET /editions/latest/markdown` (an addition beyond the brief, for easy viewing) returns the Markdown as `text/markdown`.

## Exact commands — Windows PowerShell

Run from the project root, with the virtual environment active. I could only run the equivalent commands on Linux; I have **not** executed these PowerShell lines on Windows. Notes: `Invoke-RestMethod` throws on 4xx, hence the try/catch; use `Invoke-RestMethod`/`curl.exe`, not the `curl` alias.

```powershell
# 0. activate the venv (adjust the path if yours differs)
.\.venv\Scripts\Activate.ps1

# 1. produce a Day 2 file offline (mock LLM, synthetic data)
python -m app.cli extract `
  --input tests\fixtures\day2\ingestion.json `
  --mock-llm tests\fixtures\day2\llm_script.json `
  --out data\day2_demo.json `
  --now 2026-12-09T08:00:00Z

# 2. generate an edition from it (writes files and stores it in data\digest.db)
python -m app.cli edition --input data\day2_demo.json --out-dir data\edition

# 3. view the generated files
Get-Content data\edition\edition.md
Get-Content data\edition\edition.json -Raw | ConvertFrom-Json | Select-Object edition_id, counts
Get-Content data\edition\edition.json -Raw | ConvertFrom-Json | Select-Object -ExpandProperty stats | ConvertTo-Json -Depth 6
```

Add `--no-store` to skip SQLite, or `--generated-at 2026-12-09T09:00:00Z --edition-id ed_sample` for reproducible output.

API, in **two** PowerShell windows (both in the project root, venv active):

```powershell
# window 1: start the server
python -m uvicorn app.api:create_app --factory --port 8000
```

```powershell
# window 2
# GET before any edition exists -> 404
try { Invoke-RestMethod http://127.0.0.1:8000/editions/latest } catch { $_.Exception.Response.StatusCode.value__ }

# POST /editions/generate -> 201 with edition metadata and run stats
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/editions/generate `
  -ContentType "application/json" -Body '{"day2_path":"data/day2_demo.json"}' | ConvertTo-Json -Depth 8

# GET /editions/latest -> the JSON edition
Invoke-RestMethod http://127.0.0.1:8000/editions/latest | ConvertTo-Json -Depth 20

# the Markdown newsletter
Invoke-RestMethod http://127.0.0.1:8000/editions/latest/markdown

# run Day 2 inside the API call (mock LLM, offline)
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/editions/generate -ContentType "application/json" `
  -Body '{"ingestion_path":"tests/fixtures/day2/ingestion.json","mock_llm_path":"tests/fixtures/day2/llm_script.json","now":"2026-12-09T08:00:00Z"}'
```

Stop the server with Ctrl+C, start it again, and the `latest` call still returns the same edition (stored in `data\digest.db`).

Linux/macOS equivalents use `curl -X POST ... -H "Content-Type: application/json" -d '{...}'`.

## Offline end-to-end run (Linux, what I actually executed)

`extract` (mock LLM) → server started with `DIGEST_DB_PATH=data/e2e.db` → `GET /editions/latest` returned **404** → `POST` with `{}` returned **422** → `POST {"day2_path":"data/day2_e2e.json"}` returned **201** (9 stories: fundraising 5, talent 2, hiring 1, spotlight 1; 4 need review; 2 filtered; 1 duplicate merged; 2 failed; 1 skipped; 17 LLM requests, 1 retry, 2 repairs; tokens and cost `null`) → `GET /editions/latest` returned that edition → server restarted → `GET /editions/latest` returned the same edition id.

Samples: `examples/edition.md`, `examples/edition.json` (built with `--generated-at 2026-12-09T09:00:00Z --edition-id ed_sample_20261209`).

## Tests

`python -m pytest` → 285 passed (Day 1: 85, Day 2: 130, Day 3: 70), offline, no API key.

- `tests/test_day3_digest.py` (22): section order and grouping, ranking preserved (also when input shuffled), exact URLs (with query strings), `needs_review`/reasons, conflicts, unsupported values hidden from Markdown but kept in JSON, headline fallback, per-category rendering, missing date omitted, stats, null usage, usage passthrough, empty sections, empty edition, Markdown injection, invalid Day 2 input, id uniqueness.
- `tests/test_day3_store.py` (10): round trip, latest ordering, restart, duplicate id, rollback, parameterized SQL, unopenable/corrupt database, schema.
- `tests/test_day3_api.py` (38): both endpoints, 404 before any edition, restart persistence, ingestion mode with mock LLM, 422/404/400/503/502/409 cases, path traversal, concurrency lock, CLI (files, store, reproducibility, `--no-store`, clean errors).

Fixtures: `tests/fixtures/day3/day2_demo.json` is the synthetic Day 2 demo output.

## Support added for the web frontend

Two small, opt-in settings so a browser app can use the API without sending file paths (see FRONTEND.md):

- `DIGEST_DEFAULT_DAY2_PATH`: **superseded.** It now only overrides the file used by `{"mode": "fixture"}`; an empty body `{}` means live mode and never uses it (LIVE.md).
- `DIGEST_CORS_ORIGINS`: comma-separated origins to allow. Empty by default (no CORS headers); the Vite dev/preview proxy does not need it.
- Review notes for partly confirmed lists now read "not fully supported: Zenith Partners (unsupported)" instead of showing a Python list.

## Limitations

- **Not run on Windows or with a live LLM.** PowerShell commands are translated from the Linux commands I ran; Day 2 adapters are still only tested against mocks.
- **No live ingestion through the API.** `POST /editions/generate` runs Day 2 on an existing Day 1 JSON file; it does not fetch sources itself. Use `ingest --include-text` first.
- **Synchronous generation.** An `ingestion_path` request holds the HTTP call open for the whole LLM run; there is no background job or polling endpoint, and clients may time out on large inputs.
- **The lock is per process.** Several uvicorn workers would not coordinate, so two runs could proceed at once (SQLite writes remain safe).
- **No authentication.** Anyone who can reach the server can trigger generation (and LLM spend in `ingestion_path` mode). The input-root restriction only limits which files can be read.
- **Minimal read API.** Only "latest" (JSON and Markdown); no list or get-by-id endpoint, although the store can fetch by id.
- **`articles_processed` is `null`** because Day 2 output does not include the Day 1 article total.
- **"Supported" still means supported by the article text, not true.** Hiding unsupported fields reduces but does not remove the risk; stories with no `needs_review` flag can still be wrong.
- **Markdown escaping is basic** (backslash-escapes `\ ` * _ [ ] < >`); it was tested on injected headings, links and HTML, not across all renderers.
- **Date shown is the earliest article date in the cluster**, not an official announcement date.
- **Not implemented, by design:** frontend, authentication, vector DB, queues, multi-agent.
