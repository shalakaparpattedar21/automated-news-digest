# News Digest

**An automated pipeline that collects tech, startup and hiring news from multiple sources, removes duplicates, and groups articles about the same event into explainable story clusters.**


## Overview

The project is built for an AI Engineer Intern technical assessment. The full goal is a system that turns raw news feeds into a publication-ready digest with four sections: Fundraising, Talent / Leadership Moves, Startups Hiring, and Company Spotlight.

## Problem statement

News about funding rounds, executive moves and hiring appears in many outlets at once. The same event is published by several sources, often with reworded headlines and tracking-laden URLs, and some sources are slow, unavailable or malformed. A usable pipeline has to fetch concurrently without hammering sites, survive partial failures, and decide when two articles are the same story without wrongly merging two different events from the same company (for example, a seed round and a later Series B).

## Core objectives

| Objective | Day |
|---|---|
| Multi-source ingestion with bounded concurrency, retries and failure isolation | 1 (done) |
| Clean, normalized article records; URL normalization | 1 (done) |
| Staged deduplication and explainable story clusters | 1 (done) |
| Run metrics, structured logging, repeatable benchmark | 1 (done) |
| LLM structured extraction with source-evidence grounding | 2 (planned) |
| Transparent, configurable ranking | 2 (planned) |
| Markdown and JSON digest, FastAPI endpoints, SQLite persistence | 3 (planned) |

## Current implementation status

| Component | Status |
|---|---|
| RSS/Atom connector, HTML connector | Implemented |
| Async fetcher (shared client, retries, backoff, Retry-After) | Implemented |
| Text extraction (Trafilatura, BeautifulSoup fallback) | Implemented |
| URL normalization, exact dedup, fuzzy clustering | Implemented |
| CLI, run statistics, JSON logging | Implemented |
| Day 1 test suite (85 tests) and dedup benchmark | Implemented |
| Day 2: provider-independent LLM client, strict schemas, extraction with retry/repair | Implemented (tested with mocks only; never run against a live API) |
| Day 2: text-support grounding, `needs_review`, ranking, reconciliation, `extract` CLI | Implemented |
| Day 2 test suite (130 tests, offline) | Implemented |
| Day 3: edition builder (Markdown + JSON), SQLite store, FastAPI `POST /editions/generate` + `GET /editions/latest`, `edition` CLI | Implemented |
| Day 3 test suite (70 tests, offline) | Implemented |
| Web frontend "Startup Signal" (React + TypeScript + Vite + Tailwind) in `frontend/` | Implemented; see FRONTEND.md |

`fastapi` and `uvicorn` are used only by the Day 3 API (`app/api.py`); Day 1 and Day 2 code does not import them.

## Architecture

```mermaid
flowchart LR
    S[sources.toml] --> C[Connectors<br/>RSS / Atom / HTML]
    C <--> F[Shared async Fetcher<br/>semaphores, retries, URL cache]
    C --> X[Text extraction<br/>Trafilatura + BeautifulSoup]
    X --> N[Article normalization<br/>validated records]
    N --> B[Cross-article<br/>boilerplate removal]
    B --> D[Exact URL dedup]
    D --> K[Blocking + scoring<br/>RapidFuzz, vetoes]
    K --> U[Guarded union-find<br/>clusters]
    U --> O[(ingestion JSON<br/>+ run stats)]
    O -.-> L[Day 2: LLM extraction]
```

Each connector returns a `ConnectorResult` (articles plus a per-source status) and never raises into the pipeline, so one failing source cannot stop the others.

## Technology stack

| Technology | Role in this project |
|---|---|
| Python 3.11+ | Developed and tested on 3.13; uses `tomllib` (3.11+) |
| httpx | Async HTTP with a single shared `AsyncClient` (connection pooling) |
| feedparser | RSS 2.0 and Atom parsing, tolerant of malformed feeds |
| Trafilatura | Primary article-text extraction and metadata |
| BeautifulSoup4 + lxml | Fallback extraction, HTML link discovery, noise removal |
| RapidFuzz | Fast fuzzy title and lead-text similarity |
| Pydantic v2 | Validated config, `Article` and `StoryCluster` models |
| python-dotenv | Loads optional `.env` overrides |
| pytest | Offline test suite using fixtures and `httpx.MockTransport` |
| FastAPI, uvicorn | Day 3 publishing API |

## Project structure

```
news-digest/
├── sources.toml                  # configured sources (live)
├── app/
│   ├── cli.py                    # `python -m app.cli ingest`
│   ├── pipeline.py               # orchestration: fetch -> clean -> dedup -> clusters
│   ├── config.py                 # Settings (DIGEST_* env vars) and source loading
│   ├── connectors/               # base.py, rss_connector.py, html_connector.py
│   ├── ingestion/                # fetcher.py (HTTP), normalizer.py (record validation)
│   ├── extraction/text_cleaner.py
│   ├── deduplication/            # url_normalizer.py, similarity.py, clusterer.py
│   ├── models/                   # article.py, story.py
│   └── monitoring/metrics.py     # JSON logging, RunStats
│   ├── intelligence/             # Day 2: schemas, llm_client, prompts, extractor, grounding, ranking, reconcile, pipeline
│   ├── publishing/               # Day 3: digest.py (edition JSON + Markdown), store.py (SQLite), service.py
│   └── api.py                    # Day 3: FastAPI app factory
├── tests/                        # 85 Day 1 + 130 Day 2 + 70 Day 3 tests; fixtures/ holds saved RSS/Atom/HTML and SYNTHETIC Day 2 data
├── benchmarks/
│   ├── bench_dedup.py            # optimized vs naive benchmark
│   └── results/                  # BENCHMARK.md, latest.json (committed)
├── examples/
│   ├── sources.demo.toml         # offline demo sources
│   └── sample_ingestion_demo.json
├── data/                         # generated run output (gitignored)
├── DAY1.md                       # detailed Day 1 engineering report
├── DAY2.md                       # Day 2 design, results, limitations
├── FRONTEND.md                   # frontend setup, architecture, limitations
├── frontend/                     # React + TypeScript + Vite demo UI (Startup Signal)
├── DAY3.md                       # Day 3 design, API reference, results, limitations
└── .env.example
```

## Installation

Requires Python 3.11 or newer.

**Linux / macOS**

```bash
git clone <your-repo-url> news-digest
cd news-digest
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

**Windows PowerShell**

```powershell
git clone <your-repo-url> news-digest
cd news-digest
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned` first.

## Configuration

**Sources** are listed in `sources.toml` (`[[sources]]` tables). Supported `type` values are `rss` (RSS 2.0 and Atom) and `html`. Per-source options include `max_items`, `enabled`, `fetch_full_text`, and for HTML sources `link_selector`, `link_pattern` (regex) and `same_domain_only`.

**Settings** have defaults in `app/config.py` and can be overridden with `DIGEST_*` environment variables or a `.env` file. Copy `.env.example` to `.env` to start; every variable there maps to a real setting.

| Variable | Default | Purpose |
|---|---|---|
| `DIGEST_CONCURRENCY` | 8 | Global in-flight requests |
| `DIGEST_PER_HOST_CONCURRENCY` | 4 | In-flight requests per host |
| `DIGEST_CONNECT_TIMEOUT` / `DIGEST_READ_TIMEOUT` | 5 / 15 s | HTTP timeouts |
| `DIGEST_MAX_RETRIES` | 2 | Retries after the first attempt |
| `DIGEST_TITLE_THRESHOLD` | 85 | Title similarity accepted on its own |
| `DIGEST_BORDERLINE_LOW` | 75 | Lower bound for lead-text confirmation |
| `DIGEST_TIME_WINDOW_HOURS` | 72 | Articles further apart are different stories |
| `DIGEST_LOG_LEVEL` | INFO | Logging level |

Linux / macOS: `DIGEST_CONCURRENCY=4 python -m app.cli ingest ...`. PowerShell: `$env:DIGEST_CONCURRENCY = "4"` before running.

## Run the offline demo

No network required. Serves saved fixtures through a mock transport; two of the five demo sources fail on purpose to show failure isolation.

```bash
python -m app.cli ingest --demo --sources examples/sources.demo.toml --out data/ingestion_demo.json
```

## Run live ingestion

Requires internet access. Uses the sources in `sources.toml` (TechCrunch Startups, Crunchbase News, EU-Startups feeds and the Y Combinator blog).

```bash
python -m app.cli ingest --sources sources.toml --out data/ingestion.json
```

Useful flags: `--max-items N` (cap every source), `--include-text` (write full article text into the JSON instead of a preview). The process exits with code 2 if every source failed.



## Live end-to-end generation (real news + Gemini)

`POST /editions/generate` now defaults to **live mode**: real sources from `sources.toml`, Gemini structured extraction, Day 2 grounding and ranking, SQLite, and the React UI. **Fixture mode** (`{"mode":"fixture"}`) keeps the synthetic, no-network demo. There is no silent fallback between them. Config (`GEMINI_API_KEY`, `GEMINI_MODEL`), Windows PowerShell commands, troubleshooting, what is real vs unavailable, and limitations are in **[LIVE.md](LIVE.md)**. Live mode is covered by offline tests with mocked HTTP/Gemini; it has not been verified against the real Gemini API or real news sites by the author of this change.

## Web frontend

`frontend/` is a small React + TypeScript app (Startup Signal) that reads `GET /editions/latest` and triggers `POST /editions/generate`. Backend (PowerShell, project root):

```powershell
python -m uvicorn app.api:create_app --factory --port 8000
```

Frontend (second window):

```powershell
cd frontend
npm install
npm run dev        # http://localhost:5173
```

Details, architecture and limitations are in [FRONTEND.md](FRONTEND.md).

## Run the tests

Tests use saved fixtures and mocked HTTP; they need no network or API keys.

```bash
python -m pytest
```

## Run the benchmark

```bash
python -m benchmarks.bench_dedup --sizes 100 500 1000 5000
```

Generates labelled synthetic articles, compares the optimized deduplication against a naive all-pairs baseline, and writes `benchmarks/results/BENCHMARK.md` and `latest.json`. The 5,000-article naive run takes roughly 15 seconds on the 2-core machine used for the committed results. Use `--sizes 100 500` for a quick run.

## Sample output

`python -m app.cli ingest` prints a summary and writes JSON. A committed example is in [`examples/sample_ingestion_demo.json`](examples/sample_ingestion_demo.json). Top-level keys:

| Key | Contents |
|---|---|
| `run` | `run_id`, `total_seconds`, `stage_seconds`, `counters` (articles fetched, duplicates removed, comparisons, clusters), `http` stats, `dedup` stats, and per-source status |
| `clusters` | One entry per story (below) |
| `blocked_merges` | Merges the safeguard refused, with the reason |

A cluster from the offline demo (abridged):

```json
{
  "cluster_id": "c_13fe5dddd8",
  "canonical_title": "Acme Robotics raises $12M Series A",
  "source_names": ["Alpha Tech", "Beta News"],
  "n_articles": 2,
  "n_exact_duplicates_merged": 1,
  "matching_method": "exact_url+title_fuzzy+lead",
  "similarity_score": 77.8,
  "reason": "borderline title 77.8; lead text 83.9 >= 70; 2 shared distinctive tokens",
  "source_urls": ["http://alpha.example.com/2026/12/08/acme-raises", "..."]
}
```

`similarity_score` is the weakest accepted link inside the cluster (`null` for single-article stories). Article objects inside a cluster carry `text_source`, `text_chars` and a short `text_preview`. The Acme, Beta and Gamma companies in the demo data are fictional.


