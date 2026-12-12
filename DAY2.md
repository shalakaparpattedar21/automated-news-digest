# Day 2 — AI Extraction, Categorization & Fact Grounding

Day 2 turns Day 1 story clusters into structured, grounded, ranked stories (JSON for Day 3). Day 1 code is untouched apart from `app/config.py` (new settings), `app/monitoring/metrics.py` (an extra stats section) and `app/cli.py` (new `extract` subcommand).

**Everything below was verified only against a mocked LLM and SYNTHETIC articles** (`tests/synthetic_day2.py`: invented companies, people and replies). No live LLM provider was called, so extraction quality on real news is unmeasured.

## Architecture

```
ingestion JSON (Day 1, --include-text)
   └─ StoryCluster
        1. build_input    omit empty / over-limit / syndicated copies, budget chars, record truncation
        2. Extractor      prompt -> LLMClient -> JSON parse -> Pydantic validation
                          (retry transient errors; one repair re-prompt on invalid JSON / schema failure)
        3. grounding      pure Python check of every field against the exact text sent to the LLM
        4. filter         off_topic or relevance below `min_relevance` -> filtered_out (with reason)
   └─ rank_stories        weighted, recorded components, deterministic tie-break
   └─ reconcile           duplicates merged, conflicts flagged, different events kept
   └─ data/day2.json      stories, filtered_out, duplicates, skipped, failures, run stats
```

Clusters are processed independently (bounded concurrency, `llm_concurrency`), so one failure never stops the run. Every cluster ends in exactly one of: `stories`, `filtered_out`, `duplicates`, `skipped`, `failures` (tested: all 15 synthetic clusters are accounted for).

Modules in `app/intelligence/`: `schemas`, `llm_client`, `prompts`, `extractor`, `grounding`, `ranking`, `reconcile`, `pipeline`, `mock_script`, `textutil`.

## Schema design

Each cluster is assigned exactly one category via a Pydantic v2 discriminated union (`category` is the discriminator), `extra="forbid"`:

| Category | Fields |
|---|---|
| `fundraising` | company, round, amount, investors, summary |
| `talent_move` | person, previous_role, new_role, summary |
| `startup_hiring` | company, stage, notable_roles, apply_or_source_url |
| `company_spotlight` | company, what_they_do, why_it_matters |
| `off_topic` | nothing (filtered) |

Common fields: `relevance` (high/medium/low/none), `relevance_reason`, `headline`, `source_urls`, `evidence` (field + quote + url), `uncertain_claims`.

- The identity field (company / person) is required; everything else is optional. Missing optional values become `None`; null-like strings ("N/A", "unknown", "undisclosed", "-") are normalized to `None` so a placeholder is never mistaken for data.
- `amount` must be text as written ("$12M"); numbers are rejected rather than coerced.
- Unknown keys are rejected, so the model cannot smuggle in extra claims.

## Prompt decisions

- Use only the supplied text; never infer; use `null` when absent; copy names and numbers as written.
- Every article is given with its exact URL; the model must cite URLs from that list. Python independently verifies this.
- Article text is wrapped in `<article>` tags and declared untrusted data (prompt-injection guard; reduces, does not eliminate, the risk).
- The model may list `uncertain_claims`; any such claim sets `needs_review`.
- Truncation is not left to the model: Python records what was omitted or cut (`input.omitted`, `input.truncated`).
- Temperature 0, bounded output tokens. Invalid output triggers one repair prompt that shows the error.

## LLM interface

`LLMClient` ABC with `OpenAICompatibleClient` (any OpenAI-compatible endpoint, via `LLM_BASE_URL`), `AnthropicClient` and `MockLLMClient`. Credentials come only from environment variables (`LLM_PROVIDER`, `LLM_API_KEY`, `LLM_MODEL`, …); the key is a `SecretStr`, absent from repr/dumps, and error bodies from providers are never copied into errors or logs. Transient errors (429, 5xx, timeout, network) are retried with backoff, honouring `Retry-After` up to a cap; permanent errors (401, 400, malformed provider body) are not retried. **The adapters are tested only with `httpx.MockTransport`; they have never talked to a real API.**

## Grounding approach

Grounding is a separate Python layer, not the LLM re-checking itself. It checks each extracted field against the exact text that was sent:

| Field | Check |
|---|---|
| company / person / investors | name (corporate suffixes stripped) appears in the text; partial lists are `partial` |
| amount | parsed to a number (`$12M` = `$12 million`); must appear as an amount near the subject |
| round / stage | canonical round ("Series A", "pre-seed") must appear |
| roles | token co-occurrence in one sentence with alias expansion (CTO = chief technology officer) |
| free text (summary, what_they_do, why_it_matters) | numbers and mid-sentence capitalized names must appear in the text, plus content-word overlap; needs a verified quote to be fully supported |
| URLs | must be one of the cluster's exact Day 1 URLs; a tracking variant is remapped via its normalized URL and the remap is recorded; an unknown URL is dropped from `data` and listed in `dropped_values` |
| LLM quotes | must be found (fuzzily) in the cited article; evidence shown to users is copied from the source by Python |

Each field gets `supported | partial | ambiguous | unsupported | missing` with evidence snippets. `needs_review` is set with reasons such as `field_unsupported:amount`, `evidence_quote_not_found:summary`, `llm_flagged_uncertain_claims`, `no_valid_source_url`, `input_truncated` (only when something could not be confirmed).

**Scope:** `supported` means "supported by the article text". It does **not** mean independently verified as true — a wrong article would be "supported". Each report carries `scope: source_text_support_only`.

**Supported example (Meridian, synthetic):** company, round "Series A", amount "$12M", investors, summary and headline are all `supported`; the amount evidence is the source sentence "…it has raised $12 million in a Series A round led by Northwind Ventures." Verification score 1.0, no review flag.

**Unsupported example (Pixel Forge, synthetic):** the article says "$8 million in seed funding led by Harbor Capital". The scripted LLM reply said "$18M Series A", added investor "Sequoia Capital", a city, and a quoted sentence not in the article. Result: company `supported`; round and amount `unsupported`; investors `partial`; summary and headline `unsupported`; the fabricated quote `evidence_quote_not_found`. Verification score 0.357, `needs_review` true.

## Ranking methodology

Score = weighted sum of six components, each in [0,1], weights normalized to sum to 1. All values, weights, contributions and explanations are stored in `ranking.components`.

| Component | Default weight | Definition |
|---|---|---|
| verification | 0.35 | weighted share of supported fields (identity fields count double) |
| recency | 0.18 | `0.5^(age/48h)` from the earliest article date; no date → neutral 0.25 (date never guessed) |
| relevance | 0.17 | LLM relevance: high 1.0, medium 0.6, low 0.2 |
| completeness | 0.14 | populated category fields / total |
| coverage | 0.10 | `(independent_sources − 1)/2`, capped. Verbatim copies (lead-text ratio ≥ 90) and same-domain articles are one source |
| signal | 0.06 | text-source quality and depth of text sent |

Ties break on: dated before undated, newer first, then `cluster_id`. A fixed `--now` makes runs reproducible (tested, including independence from input order).

**Weights are judgment-based defaults, not tuned or validated against human rankings.** They were also adjusted once after seeing the synthetic demo: with the original weights (verification 0.25, recency 0.22, relevance 0.20, completeness 0.15, signal 0.08) the hallucination-flagged Pixel Forge story outranked a clean one (Rivet AI), so verification was raised and the others reduced. That is a fit to a synthetic example; real data may want different values. All weights are configurable (`DIGEST_RANK_W_*`).

**Reconciliation** (after ranking): same company + same round + same amount → duplicate, merged into the higher-ranked story (`duplicates` list); same round, different amounts → both kept, both flagged `conflicting_record`; different rounds → different events.

## Reliability handled

Timeouts / 429 / 5xx (retry, then recorded failure), permanent auth error (recorded, not retried), invalid JSON and schema failures (repair once, then recorded failure with stage and code), empty or too-short text (skipped without an LLM call), missing dates, unsupported claims, irrelevant stories (filtered with reason), duplicates and conflicts, partial failure (rest of the run completes). A total LLM outage yields 14 recorded failures and zero stories, never an empty "success"; the CLI exits non-zero when nothing was produced.

## Observability

Counters: clusters total / extracted / failed / skipped, filtered, ranked, needs-review, duplicates merged, conflicts flagged, inputs truncated, per-category and per-failure-code counts; stage timings. The `llm` block reports requests, retries, repair attempts and tokens **only when the provider returned usage metadata** (otherwise `null` with a note). Cost is computed only from configured `LLM_PRICE_*` plus complete usage; otherwise `null`.

## Mocked run results (synthetic)

`python -m app.cli extract --input tests/fixtures/day2/ingestion.json --mock-llm tests/fixtures/day2/llm_script.json --out data/day2_demo.json --now 2026-12-09T08:00:00Z` (output committed as `examples/sample_day2_demo.json`):

15 clusters → 9 ranked (4 needs review), 2 filtered (off-topic, below relevance), 1 duplicate merged, 1 skipped (no text), 2 failed (schema failure after repair; HTTP 401). 17 LLM requests, 1 retry, 2 repairs; tokens and cost unavailable (mock returns no usage).

| # | Score | Story | Note |
|---|---|---|---|
| 1 | 0.896 | Meridian Robotics $12M Series A | clean |
| 2 | 0.820 | Beta Labs names CTO | clean (after a retried 503) |
| 3 | 0.805 | Zephyr Bio $25M Series A | conflict with #4 |
| 4 | 0.803 | Zephyr Bio $20M Series A | conflict with #3 |
| 5 | 0.794 | Orbit Freight | clean |
| 6 | 0.791 | Gamma Systems hiring | clean |
| 7 | 0.748 | Quartz Health head of product | uncertain claim flagged |
| 8 | 0.717 | Rivet AI $5M pre-seed | undated |
| 9 | 0.640 | Pixel Forge | hallucinations flagged |

Meridian breakdown (value × weight): recency 0.749×0.18=0.135, relevance 1.0×0.17=0.170, signal 0.854×0.06=0.051, completeness 1.0×0.14=0.140, verification 1.0×0.35=0.350, coverage 0.5×0.10=0.050 → 0.896. Pixel Forge: recency 0.917→0.165, relevance 0.170, signal 0.040, completeness 0.140, verification 0.357→0.125, coverage 0→0 → 0.640.

## Exact demo instructions (Windows PowerShell)

Run from the project root (the folder containing `app\`, `tests\` and `sources.toml`). No network, API key or `.env` is needed; the LLM is mocked and the articles are synthetic.

```powershell
# 1. activate your virtual environment (adjust the path if yours differs)
.\.venv\Scripts\Activate.ps1

# 2. run the mocked Day 2 extraction (a fixed --now keeps the ranking reproducible)
python -m app.cli extract `
  --input tests\fixtures\day2\ingestion.json `
  --mock-llm tests\fixtures\day2\llm_script.json `
  --out data\day2_demo.json `
  --now 2026-12-09T08:00:00Z

# 3. inspect the stories
python -c "import json; d=json.load(open('data/day2_demo.json', encoding='utf-8')); [print(s['rank'], s['ranking']['score'], s['category'], s['headline'], 'REVIEW' if s['needs_review'] else '') for s in d['stories']]"

# 4. run the tests (Day 1 + Day 2)
python -m pytest
python -m pytest tests\test_day2_schemas.py tests\test_day2_llm_client.py tests\test_day2_extractor.py tests\test_day2_grounding.py tests\test_day2_ranking.py tests\test_day2_pipeline.py
```

Expected: `Clusters: 15 | extracted: 12 | failed: 2 | skipped: 1 | filtered out: 2 | duplicates merged: 1`, `Stories ranked: 9 (needs review: 4, conflicts flagged: 1)`, and 215 tests passing. Timestamps and run ids differ between runs; ranks and scores do not.

Real run (needs a provider key; adapters are untested against live APIs):

```powershell
python -m app.cli ingest --include-text --sources sources.toml --out data\ingestion.json
$env:LLM_PROVIDER = "openai"      # or "anthropic"
$env:LLM_API_KEY  = "<your key>"
$env:LLM_MODEL    = "<model name>"
python -m app.cli extract --input data\ingestion.json --out data\day2.json
```

## Tests

130 offline Day 2 tests (all passing) plus the 85 Day 1 tests (still passing): 215 total.

- `test_day2_schemas.py` — four category schemas, optional fields, null-like strings, required fields, extra keys, type strictness.
- `test_day2_llm_client.py` — both adapters via mock HTTP: parsing, usage, error classification, Retry-After, timeouts, no secret leakage, config validation, cost rules.
- `test_day2_extractor.py` — JSON parsing, input budgeting and truncation, syndication omission, retry, repair, failure codes, usage tracking.
- `test_day2_grounding.py` — supported vs hallucinated names, amounts, rounds, roles, fabricated quotes, URL preservation and remap.
- `test_day2_ranking.py` — components, recency, missing dates, independence counting, tie-breaks, reconciliation.
- `test_day2_pipeline.py` — full 15-cluster mocked run, partitioning, failures, partial failure, total outage, metrics, no fabricated usage, determinism, CLI errors.

Run: `python -m pytest` (Day 2 only: `python -m pytest tests/test_day2_*.py`).

## Limitations

- **No live LLM run.** Adapters and prompts were never exercised against a real provider; real-model extraction quality, JSON-mode behaviour and token/cost reporting are untested.
- All results above come from synthetic articles and scripted replies chosen by us; they show the mechanics work, not accuracy on real news.
- Grounding is lexical and numeric. It cannot verify truth, understand paraphrase deeply, or handle numbers written as words ("twelve million"). Entity checks rely on capitalization.
- Free-text fields (summary, why_it_matters) are only fully supported with a verified quote, otherwise `partial`; this can over-flag good summaries.
- Syndication detection catches near-verbatim copies and same-domain articles; rewrites of one press release still count as independent sources.
- Ranking weights are judgment-based, adjusted once after observing the synthetic demo, and not validated.
- Reconciliation compares same-entity stories within a category: fundraising by round and amount, talent moves by new role. Hiring and spotlight stories for the same company are treated as duplicates without further checks. Matching is by normalized name only.
- Prompt-injection protection is a mitigation, not a guarantee.
- Real Day 1 output must be produced with `--include-text`.
- Day 3 (digest, API, storage) is not implemented.


## Addendum: Gemini provider (live generation)

`LLM_PROVIDER=gemini` (or just setting `GEMINI_API_KEY`) selects a `GeminiClient` that uses the public REST `models/{model}:generateContent` endpoint through the same httpx transport as the other adapters (no SDK dependency, mock-testable). Config: `GEMINI_API_KEY`, `GEMINI_MODEL` (required, no default), optional `GEMINI_THINKING_BUDGET`. JSON mode is `responseMimeType: application/json`; the system prompt goes in `systemInstruction`. The key is sent in the `x-goog-api-key` header, never in the URL, and error messages use only enumerated status codes, never response bodies. Errors: 401/403/`API_KEY_INVALID` give permanent `llm_auth_failed`; 429/5xx are transient and retried by the existing extractor with `retryDelay` honoured; blocked prompts/candidates give `llm_blocked`; empty/odd bodies give `llm_bad_response`. Token usage is reported only when the response has both `promptTokenCount` and `totalTokenCount`; output tokens are `total - prompt`, which includes thinking tokens (billed as output). Otherwise usage is `null` and cost stays `null`. Schema validation, repair attempts and grounding are unchanged. See [LIVE.md](LIVE.md).
