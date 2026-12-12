# Live end-to-end generation (real news + Gemini)

Until now the Day 2/Day 3 demos and the UI used synthetic fixtures and a mock LLM. **Live mode** runs the same pipeline on real input:

```
sources.toml -> Day 1 run_ingestion (fetch, extract text, clean, dedup/cluster)
  -> eligible clusters (enough text, newest first, capped)
  -> Day 2 run_intelligence with GeminiClient (JSON -> Pydantic -> repair -> grounding -> conflicts -> filter/rank)
  -> source-integrity check -> Day 3 build_edition + Markdown -> SQLite -> GET /editions/latest -> React UI
```

Nothing is re-implemented: `app/publishing/live.py` only wires `run_ingestion`, `run_intelligence`, `result_to_json` and `generate_from_day2` together.

## Modes

| | Live (default) | Fixture |
|---|---|---|
| Request | `{"mode":"live"}` or `{}` | `{"mode":"fixture"}` |
| Input | the 4 sources in `sources.toml`, fetched now | `tests/fixtures/day3/day2_demo.json` (synthetic) |
| LLM | real Gemini | none (pre-recorded mock output) |
| Network | yes | no |
| Edition `mode` | `live` (+ `ingestion` block) | `fixture` |

There is **no fallback** between them. A live run that cannot reach Gemini or the sources fails with a clear error and publishes nothing. `DIGEST_DEFAULT_DAY2_PATH` only changes the fixture file. Browsers cannot send file paths: `day2_path` / `ingestion_path` are refused (403 `path_inputs_disabled`) unless `DIGEST_ALLOW_PATH_INPUTS=true` (local tooling only; those editions get `mode: "imported"`).

## Configuration (`.env` in the project root, never committed)

| Variable | Meaning |
|---|---|
| `GEMINI_API_KEY` | required for live mode; backend only |
| `GEMINI_MODEL` | required; no model name is hardcoded |
| `GEMINI_THINKING_BUDGET` | optional integer |
| `LLM_PRICE_INPUT_PER_MTOK`, `LLM_PRICE_OUTPUT_PER_MTOK` | optional; cost is reported only if both are set AND the response had full usage |
| `DIGEST_LIVE_MAX_CLUSTERS` (30) | max LLM calls per live edition; newest eligible stories first; the rest are counted as "deferred" |
| `DIGEST_LIVE_TIMEOUT_SECONDS` (600) | overall limit, then 504 `generation_timeout` |
| `DIGEST_SOURCES_PATH` (`sources.toml`) | live sources |
| `DIGEST_FIXTURE_DAY2_PATH`, `DIGEST_DEFAULT_DAY2_PATH`, `DIGEST_ALLOW_PATH_INPUTS` | see above |
| existing `DIGEST_*` | retries, timeouts, concurrency (`DIGEST_CONCURRENCY`, `DIGEST_LLM_CONCURRENCY`, `DIGEST_LLM_MAX_RETRIES`, ...) are reused unchanged |

The key is never sent to the browser, logged, or written to SQLite or edition JSON (tests assert this). `.env` and `data/` are gitignored; keep it that way.

## Windows PowerShell commands

```powershell
cd path\to\news-digest
.\.venv\Scripts\Activate.ps1

# 0. offline test suite (no network, no key needed)
python -m pytest -q

# 1. create .env (only if you don't have one; do NOT paste the key into chat or commit it)
Copy-Item .env.example .env      # then edit .env: GEMINI_API_KEY=...  GEMINI_MODEL=...

# 2. live ingestion WITHOUT Gemini: real fetch, dedup, no LLM
python -m app.cli ingest --sources sources.toml --include-text --out data\live_ingest.json
#    check the per-source table: which sources are OK, article counts, full_text counts

# 3. ONE small real Gemini batch on that ingestion (3 clusters)
python -m app.cli extract --input data\live_ingest.json --out data\live_day2.json --max-clusters 3
#    check llm.provider/model, tokens and failures in data\live_day2.json

# 4. full live generation through the API + UI
python -m uvicorn app.api:create_app --factory --port 8000     # window 1
cd frontend; npm install; npm run dev                           # window 2 -> http://localhost:5173, pick "Live", Generate

# 5. API only, same thing
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/editions/generate -ContentType "application/json" -Body '{"mode":"live"}'
Invoke-RestMethod http://127.0.0.1:8000/editions/generate/status

# 6. inspect results
Invoke-RestMethod http://127.0.0.1:8000/editions/latest | ConvertTo-Json -Depth 20 > data\latest.json
Select-String -Path data\latest.json -Pattern "example\.com|example\.org"     # must print nothing for a live edition
python -c "import sqlite3;print(sqlite3.connect('data/digest.db').execute('select edition_id,generated_at from editions order by seq desc limit 3').fetchall())"

# fixture demo (no key, no network)
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/editions/generate -ContentType "application/json" -Body '{"mode":"fixture"}'
```

## Progress reporting

`GET /editions/generate/status` reports only stages that really happen: `ingesting` (fetch, text extraction and dedup are one Day 1 call, so they are one stage), `extracting` (Gemini + grounding + ranking; includes the number of stories sent), `publishing`, plus `elapsed_s`, provider and model. It does not report per-story progress or percentages because the pipeline does not expose them. The UI shows that stage text and elapsed seconds, or a plain "working" message if no stage has been reported yet.

## What is real, and what is unavailable

Real (from Day 1 counters and provider responses): per-source ok/error, articles fetched, full-text vs feed-only vs no-text counts, clusters, how many were sent to the LLM, publisher URLs and domains (original URLs preserved), LLM requests, retries, repairs, token counts **when Gemini returns `promptTokenCount` and `totalTokenCount`**.
Unavailable (shown as "Not available"/`null`, never estimated): token counts when the response lacks them; cost unless both price variables are set and usage is complete. Output tokens = total - prompt, so Gemini thinking tokens are included.

## Safeguards

- Credentials are checked **before** any fetching; missing credentials return 503 `llm_not_configured` (no fixture result).
- Clusters without enough article text are never sent to the model; sources are fetched once per run; LLM calls are capped.
- Pydantic validates structure, **not truth**. Day 2 grounding thresholds are unchanged; "supported" still means "found in the article text", not independently verified. Conflicting funding amounts are still flagged.
- Integrity guard: every published URL must be one of the URLs fetched in this run and must not be an `example.com/.org/.net` or the three synthetic fixture hosts; otherwise nothing is published (500 `source_integrity_violation`).
- If every extraction fails with the same provider error you get 502 `llm_auth_failed` or `llm_unavailable` instead of an empty edition; partial failures are kept in the edition's `failures` list and the successful stories are published.
- One generation at a time (409 otherwise).

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| 503 `llm_not_configured` | `GEMINI_API_KEY` / `GEMINI_MODEL` missing in `.env`; restart uvicorn after editing |
| 502 `llm_auth_failed` | key invalid, expired or restricted; create a new key |
| 502 `llm_unavailable` | rate limit/quota or provider outage for every request; wait, lower `DIGEST_LLM_CONCURRENCY`, or use a model with more quota |
| failures with `llm_blocked` / `llm_bad_response` | provider safety block or empty output for that story; it is listed under failures |
| 502 `no_sources_available` | every source failed (offline, proxy/firewall, site blocking bots); see the per-source errors in the log or `ingest` output |
| 502 `no_usable_text` | articles had no extractable text |
| 504 `generation_timeout` | raise `DIGEST_LIVE_TIMEOUT_SECONDS` or lower `DIGEST_LIVE_MAX_CLUSTERS` |
| UI says cannot reach backend | start uvicorn on port 8000 |

## What was verified

Verified offline (this repository's tests): Gemini adapter against mocked HTTP (request shape, key in header only, usage, auth failure, 429 with retryDelay, 5xx, blocked prompt, malformed body, thinking-part handling, config); live orchestration with mocked feeds and a mocked Gemini transport (success, partial source failure, one fetch per source, all sources failing, empty feed, no usable text, missing key, 401, 503, malformed JSON repaired, schema failure for one story, grounding of an unsupported amount, cluster cap, timeout, integrity guard, fixture determinism, mode selection, path inputs refused, status endpoint, no key in edition/SQLite); frontend API client (vitest); typecheck and production build; UI run against a local backend for fixture mode and live-without-key error display.

**Not verified by the author:** any call to the real Gemini API, any fetch of the real news sites (the build sandbox's network blocks them), and therefore a full real live generation. The commands above are how you verify those; until you have run them treat live mode as implemented and unit-tested, not proven. Gemini's REST shape was taken from Google's public API reference and may differ for some models.

## Limitations

- Sources that block bots or need JavaScript will fail; failures are reported, not hidden.
- One edition per request; synchronous (the HTTP request stays open, up to the timeout). No queue, no auth on the API (run it locally).
- Progress is stage-level only.
- No per-story deduplication against earlier editions.
- Grounding checks quotes against article text only; it does not verify claims independently.
