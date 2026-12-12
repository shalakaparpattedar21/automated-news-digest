# Day 1 — Multi-Source Ingestion & Intelligent Deduplication

Engineering milestone report for Day 1 of a three-day build. Day 2 and Day 3 work is not covered here and is not yet implemented.

## A. Objective

Day 1 requirements:

1. Collect technology, startup and hiring news from at least two RSS/Atom feeds and one HTML source, behind a common article interface.
2. Ingest concurrently with a shared HTTP client, bounded concurrency, timeouts, limited retries and failure isolation.
3. Produce clean, normalized article records (`title`, `url`, `published_at`, `source_name`, `clean_text`).
4. Normalize URLs deterministically and deduplicate exact URLs before any expensive comparison.
5. Cluster articles about the same event with a staged, configurable, deterministic method that avoids false merges.
6. Report run statistics and structured logs, and measure performance against a naive baseline.

Design constraint: Day 2 consumes `StoryCluster` objects directly, so the cluster record keeps every original article, every source URL, the matching method, a similarity score and a human-readable reason.

## B. Architecture

```mermaid
flowchart TD
    CFG[sources.toml + DIGEST_* settings] --> P[pipeline.run_ingestion]
    P --> CON[One connector per source<br/>run concurrently]
    CON --> FET[Fetcher<br/>1 AsyncClient, global + per-host semaphores,<br/>retry/backoff, per-run URL cache]
    CON --> EXT[Extraction in worker threads<br/>Trafilatura, BeautifulSoup fallback]
    EXT --> REC[build_article<br/>validate, normalize URL, UTC date]
    REC --> BP[Per-source boilerplate removal]
    BP --> EX[Stage 1: exact normalized-URL dedup]
    EX --> FE[Stage 2: title features, once per article]
    FE --> BL[Stage 3: candidate blocking]
    BL --> PS[Stage 4: pair scoring<br/>time gate, vetoes, RapidFuzz,<br/>lead text, structured evidence]
    PS --> UF[Stage 5: guarded union-find]
    UF --> OUT[StoryCluster list + RunStats]
```

Flow in words:

1. **Source configuration.** `sources.toml` is parsed into validated `SourceConfig` objects; disabled sources are dropped, duplicate names rejected.
2. **Collection.** `pipeline.run_ingestion` starts one connector per source under a single `Fetcher`. The RSS connector parses the feed, then fetches each article page unless the feed already carries long full-text content. The HTML connector discovers links on an index page (CSS selector plus optional URL regex) and fetches each page.
3. **Normalization.** `build_article` validates the URL and title, strips HTML from titles, converts dates to timezone-aware UTC, and computes `normalized_url` and a stable `article_id`.
4. **Extraction.** Parsing runs in worker threads so CPU-bound work does not block the event loop.
5. **Clustering.** `cluster_articles` runs the staged deduplication described below and returns clusters plus counters.

## C. Implementation details

### Connectors (RSS/Atom and HTML)

`Connector` is an abstract base with one public method, `collect()`, which wraps the source-specific `_collect()` and converts any unexpected exception into a failed `SourceStatus`. `RSSConnector` handles RSS 2.0 and Atom through feedparser. `HTMLConnector` handles blog index pages.

*Why:* a single `ConnectorResult` interface means the pipeline treats every source identically, and adding a source type means adding one class and one branch in `make_connector`. Handled cases: missing dates, empty descriptions, invalid or missing URLs, missing titles, malformed feeds, HTTP failures, timeouts and empty article bodies, each counted with a reason code in the source status.

### Asynchronous fetching, shared client, bounded concurrency

`Fetcher` owns one `httpx.AsyncClient` created on entry and closed on exit. A global semaphore (`DIGEST_CONCURRENCY`, default 8) and a per-host semaphore (default 4) bound in-flight requests.

*Why:* ingestion is I/O-bound across many hosts, so async overlaps waiting time; a shared client reuses TCP/TLS connections; the per-host limit keeps the crawler polite to any single site. Concurrency is configurable instead of hardcoded.

### Retries and timeouts

Connect and read timeouts are separate (5 s and 15 s by default). Retried: timeouts, connection and read errors, and HTTP 408, 425, 429, 500, 502, 503, 504, with exponential backoff and jitter. Not retried: other 4xx, invalid URLs, oversized responses, too many redirects and proxy refusals. A `Retry-After` header (seconds or HTTP date) is honoured, but a wait longer than `max_retry_after` (30 s) fails fast. Semaphore slots are released during backoff. Responses are streamed and aborted past `max_response_bytes`.

*Why:* retrying permanent failures wastes time and load; waiting arbitrarily long on one URL would stall the whole run. The proxy-refusal case was added after a sandbox run showed a policy block being retried pointlessly.

### Text extraction

Trafilatura is tried first; if the text is shorter than `min_text_chars` (200), BeautifulSoup extracts paragraphs from the `<article>`/`<main>` element after removing scripts, styles, navigation, headers, footers, forms and elements whose class or id look like ads, cookie banners, newsletters or share widgets. Boilerplate lines ("Advertisement", "Read more", cookie notices and similar) and repeated lines are dropped, then whitespace is normalized. After collection, lines repeated across several articles of the same source are removed as site boilerplate (only when a source has at least four articles).

RSS `<description>` text is never presented as full text: only long `content:encoded` or Atom content counts, otherwise the article page is fetched. Each article stores `text_source` (`full_article`, `feed_content`, `feed_summary`, `none`). Trafilatura's free-text date guessing is disabled, because it once produced a date from a copyright line; a wrong date is worse than a missing one.

### Standardized article records

`Article` carries `article_id`, `title`, `url` (as published, used for links), `normalized_url` (identity key), `published_at` (UTC or `None`), `source_name`, `clean_text` and `text_source`. Dates more than one day in the future are rejected as bogus.

### URL normalization and exact deduplication

`normalize_url` lowercases scheme and host, converts IDN hosts to punycode, drops default ports, fragments, tracking parameters (`utm_*`, `fbclid`, `gclid` and others), duplicate slashes and trailing slashes, sorts remaining query parameters, upgrades `http` to `https` only when no explicit port is given, and strips a leading `www.`. Path case and meaningful parameters (`?id=42`) are preserved.

*Why exact dedup runs first:* it is a hash grouping, essentially free, and it removes the most certain duplicates before any similarity work. Within each URL group the richest record (full text, longer text, earlier date) is kept and the dropped copies' URLs are still listed on the cluster.

### Candidate blocking and RapidFuzz matching

Comparing every pair is quadratic. An inverted index over distinctive title tokens produces candidate pairs only for articles that share at least two such tokens. Tokens that appear in too many articles (over `max_posting_size`, 50) are not used to *generate* candidates but still count toward the shared-token requirement.

Each candidate then goes through cheap checks before RapidFuzz:

| Check | Effect |
|---|---|
| Time gate | Dated articles more than 72 h apart are different stories; missing dates are not gated |
| Length gate | Titles under 3 tokens are not fuzzy-matched |
| Vetoes | Conflicting funding amounts, funding rounds, event types (funding vs leadership vs launch ...), or named entities reject the pair outright |
| Title similarity | `fuzz.ratio` on normalized, token-sorted titles; at or above 85 matches |
| Lead-text confirmation | Titles scoring 75 to 85 match only if the first ~400 characters of text also agree |
| Structured evidence | Differently worded titles match if at least 3 independent signals agree (shared rare name, amount, round, event type), including at least one shared name |

*Why:* the dangerous error is merging two different events about the same company. Fuzzy text similarity alone cannot distinguish "raises $10M seed" from "raises $50M seed", so conflict vetoes are applied first. Company-name overlap alone is one point of evidence and never merges.

### Story clustering and false-merge safeguards

Matched pairs are applied with union-find, strongest first, in sorted order so the output does not depend on input order (tested). Plain union-find merges A~B and B~C even if A and C are unrelated. Before merging two components, the clusterer requires every cross pair to be an accepted match (never vetoed, inside the time window). Merges also stop at `max_cluster_size` (50). Refused merges are reported in `blocked_merges`.

Each cluster keeps a deterministic ID, canonical title, all article records, all source URLs, article count, exact-duplicate count, matching method, weakest link score and the reason text.

### Structured logging and run metrics

Logs are single-line JSON with a run ID and event name; fields whose names look like keys, tokens or passwords are redacted, and stack traces are not logged. `RunStats` records stage timings, counters (sources total/succeeded/failed, articles fetched, full-text, feed-summary-only, without text, without date, rejections by reason, duplicates removed, similarity comparisons, clusters), HTTP stats and per-source status.

## D. Actual validation results

These figures come from **one execution each**, run by the project author on a local Windows machine on December 9, 2026. They show that the system worked on that run. They are not guaranteed future performance: live results depend on network conditions and on what the sources publish that day.

**Test suite**

| Metric | Result |
|---|---|
| Tests passed | 85 |
| Execution time | 8.01 s |
| Warnings | One non-blocking PySocks dependency warning |

**Offline demo** (`--demo`, fixtures)

| Metric | Result |
|---|---|
| Articles fetched | 10 |
| Full-text articles | 5 |
| RSS-summary-only articles | 3 |
| Articles without text | 2 |
| Story clusters | 8 |
| Exact duplicates removed | 1 |
| Sources deliberately failed | 2 |
| Sources processed successfully | 3 |
| Runtime | approx. 1.36 s |

**Live ingestion** (`sources.toml`)

| Source | Articles |
|---|---:|
| TechCrunch Startups | 19 |
| Crunchbase News | 10 |
| EU-Startups | 10 |
| Y Combinator Blog | 10 |
| **Total** | **49** |

| Metric | Result |
|---|---|
| Full-text extraction | 49 / 49 |
| Failed sources | 0 |
| Story clusters | 48 |
| Similarity comparisons | 2 |
| Runtime | approx. 5.47 s |

Reading the live numbers: 49 articles became 48 clusters, so exactly one pair was merged. With four different publishers covering mostly different stories on one day, few real overlaps are expected, so this run says little about deduplication quality.

## E. Performance benchmarking

`benchmarks/bench_dedup.py` generates labelled synthetic articles (funding, leadership, launch, acquisition and hiring stories, 1 to 4 reworded articles per story from different sources, hard negatives about the same company, and exact-URL duplicates with cosmetic differences) and runs the same pair evaluator and clustering with two candidate strategies: token-index blocking and all pairs.

Environment: Intel Xeon @ 2.10 GHz, 2 logical cores, Python 3.13.18, RapidFuzz 3.14.7, dataset seed 42, optimized time is the median of 3 runs, naive is a single run. Full methodology and data are in [`benchmarks/results/BENCHMARK.md`](benchmarks/results/BENCHMARK.md).

| Dataset size | Optimized | Naive | Speedup | Candidate pairs (opt / naive) |
|---:|---:|---:|---:|---:|
| 100 | 0.005 s | 0.009 s | 1.7x | 247 / 4,278 |
| 500 | 0.036 s | 0.168 s | 4.7x | 2,804 / 107,880 |
| 1,000 | 0.076 s | 0.632 s | 8.4x | 8,695 / 431,985 |
| 5,000 | 0.275 s | 15.0 s | 54.5x | 4,968 / 10,808,925 |

**Why blocking helps.** The naive baseline scores n(n-1)/2 pairs, which grows quadratically (about 10.8 million pairs at 5,000 articles). Blocking only compares articles that share distinctive title tokens, which in news is a small fraction of pairs, so work grows far more slowly. The saving comes from avoiding hopeless pairs, not from making each comparison faster.

**Accuracy alongside speed** (pairwise, against the generator's ground truth):

| Size | Precision (both) | Recall optimized | Recall naive |
|---:|---:|---:|---:|
| 100 | 1.0 | 0.683 | 0.683 |
| 500 | 1.0 | 0.724 | 0.730 |
| 1,000 | 1.0 | 0.881 | 0.898 |
| 5,000 | 1.0 | 0.875 | 0.882 |

**Read these carefully.** These are synthetic benchmark results, not real-world accuracy measurements. The ground truth comes from the generator, whose headline variants are templated, so absolute precision and recall will differ on real news. Deduplication recall and real-world accuracy still need further evaluation on real, hand-labelled articles. At 5,000 articles blocking missed 24 of the 2,914 pairs the naive scan found. The benchmark also caught a bug during development: an earlier blocking rule counted only rare tokens toward the shared-token requirement, which dropped recall to 0.527 at 5,000 articles. It was fixed and has a regression test. Peak memory (Python allocations via `tracemalloc`) was about 20 MB for the optimized run at 5,000 articles.

## F. Engineering decisions and trade-offs

**Why asynchronous ingestion.** The workload is dominated by waiting on remote servers. Async with a shared client overlaps those waits without a thread per request, and the semaphores keep concurrency bounded and configurable. CPU-bound parsing is pushed to worker threads so it does not stall the event loop. The trade-off is more complex failure handling, which is why the fetcher returns result objects instead of raising.

**Why URL normalization comes before fuzzy matching.** Many duplicates are the same URL with tracking parameters or a trailing slash. Collapsing them first is deterministic and nearly free, shrinks the input to the quadratic stage, and means fuzzy matching only has to resolve genuinely different URLs. The normalizer is deliberately conservative so a legitimate article is never merged into another by a URL rule.

**Why conservative clustering over false merges.** In a digest, merging two different funding rounds into one story would publish wrong information, whereas leaving a duplicate unmerged only adds a repeated item. The system therefore prefers a missed merge to a false one, which is why recall is below 1.0 while precision on the benchmark was 1.0. Vetoes, the structured-evidence minimum and the union-find guard all follow from this choice. Every grouping decision carries a reason string so it can be audited.

**Why original records and source links are preserved.** Clusters keep every article and every URL, including exact duplicates that were dropped. Day 2 needs the original text as evidence for grounding, and a reader needs links to every source. Nothing is discarded from the audit trail.

**Why failed sources are isolated.** One feed being down or malformed must not cancel the others. Each connector reports its own status and error code, the run continues, and the CLI exits non-zero only when every source failed. This was exercised with deliberately failing demo sources.

**Why deterministic fixtures for testing.** Live feeds change daily and tests need to run offline without API keys. Saved RSS, Atom and HTML fixtures with `httpx.MockTransport` make failures reproducible, including timeouts, 503s with `Retry-After`, malformed feeds and empty pages. Clustering is tested for identical output under shuffled input.

## G. Known limitations

- Live source coverage has only been tested with the four configured sources.
- Similarity-based deduplication requires more real-world evaluation; the benchmark data is synthetic.
- Candidate blocking can miss potential duplicate pairs (24 of 2,914 in the 5,000-article synthetic run).
- Synthetic benchmark performance does not guarantee production performance.
- HTML extraction selectors can change when websites update their layouts.
- Entity vetoes depend on capitalization in headlines.
- Different outlets grouped into one cluster are not proof of independent reporting (syndicated copies); this must be handled in Day 2 ranking.
- Articles without a publication date are not time-gated and rely on title evidence alone.

## H. Day 2 roadmap

Planned, not yet implemented:

- **LLM extraction.** An LLM client behind a provider-agnostic interface (provider chosen by environment variable, no keys in code, mocked in tests) extracts structured data from each `StoryCluster`.
- **Pydantic schemas.** Strict models for Fundraising (company, round, amount, investors, summary), Talent / Leadership Moves (person, previous role, new role, summary), Startups Hiring (company, stage, notable roles, apply or source URL) and Company Spotlight (company, what they do, why it matters). Malformed JSON and missing fields are validated and handled, and missing information is never invented.
- **Evidence grounding and verification.** Extracted names, numbers and key values are checked against the cluster's source text and each field keeps its supporting evidence and exact source URL. Text support is evidence of what the sources say, not proof of real-world truth.
- **Review flags.** Unsupported or uncertain claims set `needs_review`; nothing unsupported is silently treated as verified.
- **Ranking.** A transparent, deterministic score from recency, independent source coverage (syndicated copies discounted), relevance, content completeness and extraction confidence, with configurable weights, normalized to one range, and explicit handling of missing dates.
