# News Digest: ingestion and deduplication engine (Day 1)

Automated news gathering pipeline: configurable RSS/Atom + HTML sources -> clean normalized articles ->
exact and fuzzy deduplication -> explainable story clusters. Day 2 (LLM extraction, grounding, ranking) and
Day 3 (digest, FastAPI, SQLite) consume `StoryCluster` objects directly.

## Setup
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # optional; every setting has a default
```

## Run
```bash
# Offline demo (no network): serves tests/fixtures; 2 of 5 sources intentionally fail
python -m app.cli ingest --demo --sources examples/sources.demo.toml --out data/ingestion_demo.json

# Real sources (edit sources.toml to add/remove sources; needs internet)
python -m app.cli ingest --sources sources.toml --out data/ingestion.json

# Tests (no network, no API keys) and benchmark
python -m pytest
python -m benchmarks.bench_dedup --sizes 100 500 1000 5000      # writes benchmarks/results/
```
Output JSON contains run stats (per-source status, stage timings, counters, dedup stats) and every cluster with
its articles (text is truncated to a preview unless `--include-text`). Exit code 2 means every source failed.
Settings are overridable with `DIGEST_*` environment variables (see `.env.example`).

## Layout
| Path | Responsibility |
|---|---|
| `app/config.py`, `sources.toml` | Settings (env-overridable) and the source list |
| `app/ingestion/fetcher.py` | Shared `httpx.AsyncClient`, global + per-host semaphores, retry/backoff/jitter/Retry-After, per-run URL cache |
| `app/ingestion/normalizer.py` | Raw item -> validated `Article` (or a counted rejection reason) |
| `app/connectors/` | `RSSConnector` (RSS 2.0 + Atom), `HTMLConnector`; both return `ConnectorResult` and never raise |
| `app/extraction/text_cleaner.py` | trafilatura first, BeautifulSoup fallback; noise/boilerplate removal |
| `app/deduplication/` | `url_normalizer`, `similarity` (features, blocking, pair scoring), `clusterer` (guarded union-find) |
| `app/pipeline.py`, `app/cli.py` | Orchestration and command line |
| `app/monitoring/metrics.py` | JSON logging (secret-redacting) and `RunStats` |
| `benchmarks/bench_dedup.py` | Optimized vs naive benchmark with ground-truth accuracy |

## Key design decisions
- **One shared AsyncClient**, bounded by a global semaphore (`DIGEST_CONCURRENCY`) and a per-host one. Semaphore slots are released while backing off.
- **Retry only transient failures** (timeouts, connection errors, 408/425/429/500/502/503/504). 404 and other 4xx, oversized bodies and proxy refusals are permanent. `Retry-After` is honoured, but a wait longer than `max_retry_after` fails fast rather than stalling the run. Each URL is fetched once per run, and failures are cached too.
- **RSS descriptions are not article text.** Only long `content:encoded`/Atom content counts as full text; otherwise the article page is fetched. Every article records `text_source` (`full_article | feed_content | feed_summary | none`).
- **Missing dates stay `None`.** trafilatura's free-text date guessing is disabled (it turned a copyright year into 2026-01-01). Ranking in Day 2 must handle `None` explicitly.
- **Conservative URL normalization**: tracking params stripped, remaining params sorted, fragment/trailing slash/host case/default port/`www.`/http->https normalized; path case and meaningful params (`?id=`) preserved.
- **Dedup stages**: exact URL -> title normalization (once per article) -> inverted-index blocking -> time gate -> vetoes -> RapidFuzz -> lead-text confirmation for borderline titles -> structured evidence -> guarded union-find.
  - *Vetoes* (conflicting amount, round, event type, or named entities) stop "same company, different event" merges that fuzzy matching alone would accept.
  - *Structured evidence* (shared rare name + amount + round + event; at least 3 points) catches differently worded headlines for one event. A shared company name alone is 1 point and never merges.
  - *Union-find guard*: plain single-linkage chains A~B~C into one cluster even when A and C are unrelated. A merge is applied only if every cross pair is an accepted match (never vetoed, inside the time window). Edges are applied strongest-first and sorted, so output is independent of input order (tested).

## Benchmark (measured; details in `benchmarks/results/BENCHMARK.md`)
Environment: Intel Xeon @ 2.10GHz, 2 logical cores, Python 3.13.18, RapidFuzz 3.14.7, seed 42. Synthetic labelled data; optimized = median of 3 runs.

| articles | optimized | naive all-pairs | speedup | candidate pairs (opt / naive) | recall opt / naive | precision |
|---:|---:|---:|---:|---:|---:|---:|
| 100 | 0.005s | 0.009s | 1.7x | 247 / 4,278 | 0.683 / 0.683 | 1.0 |
| 500 | 0.036s | 0.168s | 4.7x | 2,804 / 107,880 | 0.724 / 0.730 | 1.0 |
| 1000 | 0.076s | 0.632s | 8.4x | 8,695 / 431,985 | 0.881 / 0.898 | 1.0 |
| 5000 | 0.275s | 15.0s | 54.5x | 4,968 / 10,808,925 | 0.875 / 0.882 | 1.0 |

Accuracy limitations, stated honestly:
- Blocking misses a small number of pairs the naive scan finds (24 of 2,914 at 5,000 articles) because very common tokens are not used to generate candidates. An earlier version lost far more (recall 0.527 at 5,000); the benchmark caught it and it is fixed and covered by a regression test.
- Overall recall is 0.68-0.88: the pipeline deliberately prefers missing a merge to a false merge. Mostly missed: same-event articles with completely different wording (e.g. "opens roles in Austin" vs "is hiring engineers").
- Ground truth comes from a synthetic generator, so absolute precision/recall will differ on real news. Speedup and comparison counts are the more transferable numbers. Timings are one 2-core VM; peak memory is Python allocations only (`tracemalloc`).
- This sandbox cannot reach the real feeds (egress proxy blocks them), so the real `sources.toml` was never run end to end here; connectors are verified against saved fixtures and a mocked transport only.

## Known limitations
- Real-feed behaviour (paywalls, JS-rendered blogs, odd feeds) is untested here for the reason above. Selectors for the HTML source are a starting point.
- Entity detection in titles is capitalization-based; all-lowercase or ALL-CAPS headlines lose the entity veto (title/amount/round/event checks still apply).
- Syndicated copies are grouped as one story but `source_names` is not proof of independent reporting; Day 2 ranking must discount it.
