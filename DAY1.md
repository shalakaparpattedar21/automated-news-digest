# News Digest Pipeline

**From a bunch of feeds to a cleaner view of what's happening in tech and startups.**

News about a startup rarely comes from just one place. A funding announcement might show up on TechCrunch, Crunchbase and a company's blog, each with a slightly different headline. Before turning this information into a useful digest, the first job is to collect it, clean it up and figure out which articles are actually talking about the same story.

That's what this project starts with.

I'm building a Python-based news pipeline that pulls articles from RSS/Atom feeds and HTML pages, extracts their content, and groups duplicate or closely related stories. The next stages will use an LLM to extract structured information, rank stories and generate a daily digest.

## Where things stand

This is a three-day AI Engineer Intern assessment project.

| Stage | Work | Status |
|---|---|---|
| Day 1 | News ingestion, text extraction and deduplication | Complete |
| Day 2 | Structured LLM extraction and story ranking | Planned |
| Day 3 | Digest generation, API and storage | Planned |

The repository currently contains the Day 1 implementation. The remaining features are not implemented yet.

## What happens in Day 1?

The current pipeline takes care of the collection and cleanup work:

- Reads RSS 2.0 and Atom feeds, and can also collect articles from HTML blog pages.
- Fetches multiple sources concurrently using a shared HTTP client.
- Limits concurrent requests, handles timeouts and retries temporary failures.
- Extracts article text using Trafilatura, with BeautifulSoup as a fallback.
- Normalizes URLs and removes exact duplicates before running similarity checks.
- Compares article titles and supporting text to identify stories covering the same event.
- Uses safeguards to avoid grouping different events just because they mention the same company.
- Records source-level failures, processing times and deduplication statistics.

The output is a set of `StoryCluster` objects containing the original articles, source URLs and the reason behind each grouping decision. This is the input for the next stage.

## How the pipeline is put together

```mermaid
flowchart TD
    A[sources.toml] --> B[RSS / Atom / HTML connectors]
    B --> C[Async fetcher]
    C --> D[Text extraction]
    D --> E[Article normalization]
    E --> F[Exact URL deduplication]
    F --> G[Candidate blocking]
    G --> H[Similarity checks and safeguards]
    H --> I[Story clusters]
    I --> J[JSON output]
    J -.-> K[Day 2: LLM extraction]
```

A source is handled independently, so a broken feed doesn't bring down the entire run. Once articles are collected, they pass through the same normalization and deduplication stages regardless of where they came from.

I kept the deduplication process in stages rather than comparing every article against every other article. Exact URL matches are handled first, and candidate blocking reduces the number of pairs that need more expensive similarity checks.

## A few implementation choices

Some decisions that shaped the first stage:

- **One shared HTTP client:** avoids creating a new client for every request and allows connection reuse.
- **Bounded concurrency:** keeps requests under control globally and per host.
- **URL normalization first:** removes tracking parameters and other URL variations before similarity matching.
- **Conservative story grouping:** avoiding false merges matters more than forcing every possible duplicate into one cluster.
- **Keeping source records:** original article text and URLs are retained for later evidence checking.
- **Offline fixtures:** tests use saved feeds and mocked HTTP responses, so they don't depend on live websites.

The reasoning and trade-offs are documented in [DAY1.md](DAY1.md).

## Tech stack

| Tool | Used for |
|---|---|
| Python | Core pipeline |
| httpx | Asynchronous HTTP requests |
| feedparser | RSS and Atom parsing |
| Trafilatura | Main article text extraction |
| BeautifulSoup + lxml | HTML parsing and fallback extraction |
| RapidFuzz | Fuzzy similarity matching |
| Pydantic | Data validation |
| pytest | Automated testing |

FastAPI and Uvicorn are included in the dependencies for the planned API stage; they are not used in the current Day 1 implementation.

## Getting started

**Requirements:** Python 3.11 or newer.

```bash
git clone <your-repo-url>
cd news-digest-pipeline

python -m venv .venv
```

Activate the environment:

```bash
# Windows PowerShell
.\.venv\Scripts\Activate.ps1

# Linux / macOS
source .venv/bin/activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

## Run it

**Offline demo** — uses saved fixtures and doesn't require internet access:

```bash
python -m app.cli ingest --demo --sources examples/sources.demo.toml --out data/ingestion_demo.json
```

Two demo sources are intentionally configured to fail, so the pipeline's failure-handling behaviour can be tested.

**Live ingestion:**

```bash
python -m app.cli ingest --sources sources.toml --out data/ingestion.json
```

**Run tests:**

```bash
python -m pytest
```

**Run the deduplication benchmark:**

```bash
python -m benchmarks.bench_dedup --sizes 100 500 1000 5000
```

## Day 1 results

These are results from my local Windows run on December 9, 2026.

| Check | Result |
|---|---:|
| Automated tests | 85 passed |
| Live sources processed | 4 / 4 |
| Articles collected | 49 |
| Articles with full text | 49 |
| Live ingestion time | ~5.47 seconds |
| Offline demo | Completed successfully |

The offline demo also tested two deliberately failing sources. The other sources continued processing successfully.

The deduplication benchmark compares the optimized candidate-blocking approach against an all-pairs baseline on generated test data. At 5,000 articles, the optimized run took 0.275 seconds versus 15 seconds for the baseline.

These benchmark figures are from synthetic data, not a measurement of real-world news deduplication accuracy. More evaluation on manually labelled articles is still needed.

## What's next?

**Day 2:** Extract funding details, leadership changes, hiring information and company spotlights from story clusters. Validate extracted fields against the source articles and flag claims that need review.

**Day 3:** Turn the extracted information into Markdown and JSON editions, expose generation and retrieval through FastAPI, and persist editions using SQLite.

---

For the implementation details, benchmark methodology, engineering trade-offs and known limitations, see [DAY1.md](DAY1.md).