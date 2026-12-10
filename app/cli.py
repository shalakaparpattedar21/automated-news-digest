"""Command line entry point.  python -m app.cli ingest --sources sources.toml --out data/ingestion.json"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from datetime import datetime, timezone

from app.config import Settings, load_sources
from app.monitoring.metrics import configure_logging
from app.pipeline import IngestionResult, run_ingestion


class CLIError(Exception):
    """User-facing error: printed as one line, exit code 2, no stack trace."""


def demo_transport():
    """Serve tests/fixtures through a mock transport so the pipeline can be demoed with no network."""
    import httpx

    fx = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
    read = lambda n: (200, (fx / n).read_bytes())  # noqa: E731
    routes = {
        "https://alpha.example.com/feed.xml": read("feed_rss_alpha.xml"),
        "https://alpha.example.com/2026/12/07/beta-hires": read("page_beta_hires.html"),
        "https://alpha.example.com/stories/gamma-hiring": read("page_gamma_hiring.html"),
        "https://beta.example.org/atom.xml": read("feed_atom_beta.xml"),
        "https://blog.example.net/blog": read("blog_index.html"),
        "https://blog.example.net/blog/post-one": read("blog_post_one.html"),
        "https://blog.example.net/blog/post-two/": read("blog_post_two.html"),
        "https://blog.example.net/blog/post-empty": read("blog_post_empty.html"),
        "https://down.example.com/feed.xml": (503, b"unavailable"),
        "https://garbled.example.com/feed.xml": read("feed_malformed.xml"),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        hit = routes.get(str(request.url.copy_with(query=None)))
        return httpx.Response(hit[0], content=hit[1]) if hit else httpx.Response(404)

    return httpx.MockTransport(handler)


def result_to_json(res: IngestionResult, include_text: bool = False) -> dict:
    clusters = []
    for c in res.clusters:
        d = c.model_dump(mode="json", exclude={"articles"})
        d["articles"] = []
        for a in c.articles:
            ad = a.model_dump(mode="json", exclude={"clean_text"})
            ad["text_chars"] = len(a.clean_text)
            ad["text_preview"] = a.clean_text[:240]
            if include_text:
                ad["clean_text"] = a.clean_text
            d["articles"].append(ad)
        clusters.append(d)
    return {"run": res.stats.as_dict(), "clusters": clusters, "blocked_merges": res.blocked_merges}


def print_summary(res: IngestionResult) -> None:
    s, c = res.stats, res.stats.counters
    out = sys.stdout
    out.write(f"\nRun {s.run_id}  ({s.total_seconds:.2f}s)\n")
    out.write("Sources:\n")
    for st in s.sources:
        flag = "OK  " if st["ok"] else "FAIL"
        extra = f" error={st['error']}" if st["error"] else ""
        out.write(f"  [{flag}] {st['name']:<24} articles={st['articles_kept']:<3} full_text={st['articles_full_text']:<3}"
                  f" page_failures={st['article_fetch_failures']} {st['duration_s']}s{extra}\n")
    out.write(f"Articles fetched: {c.get('articles_fetched', 0)}  (full text: {c.get('articles_full_text', 0)}, "
              f"feed summary only: {c.get('articles_feed_text_only', 0)}, no text: {c.get('articles_without_text', 0)}, "
              f"no date: {c.get('articles_without_date', 0)})\n")
    out.write(f"Exact duplicates removed: {c.get('exact_duplicates_removed', 0)} | similarity comparisons: {c.get('similarity_comparisons', 0)}"
              f" | story clusters: {c.get('story_clusters', 0)} (multi-article: {c.get('multi_article_clusters', 0)})\n")
    out.write(f"HTTP: {s.http}\nStage seconds: {s.stage_seconds}\n")
    multi = [cl for cl in res.clusters if cl.n_articles > 1 or cl.n_exact_duplicates_merged]
    if multi:
        out.write("Multi-source stories:\n")
        for cl in multi:
            out.write(f"  {cl.cluster_id} [{cl.matching_method}, score={cl.similarity_score}] {cl.canonical_title!r} "
                      f"<- {', '.join(cl.source_names)}\n")


def load_ingestion_clusters(path: str) -> tuple[list[dict], str | None]:
    """Read Day 1 output. Day 2 needs article text, which Day 1 only writes with `ingest --include-text`."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CLIError(f"input file not found: {path} (run `python -m app.cli ingest --include-text` first)") from None
    except (OSError, ValueError) as exc:
        raise CLIError(f"cannot read {path} as JSON: {type(exc).__name__}") from None
    clusters = data.get("clusters") if isinstance(data, dict) else None
    if not isinstance(clusters, list):
        raise CLIError(f"{path} has no 'clusters' list; is it a Day 1 ingestion file?")
    arts = [a for c in clusters if isinstance(c, dict) for a in c.get("articles", []) if isinstance(a, dict)]
    if arts and not any("clean_text" in a for a in arts) and any(a.get("text_chars", 0) > 0 for a in arts):
        raise CLIError(f"{path} was written without article text. Re-run ingestion with --include-text "
                       "(`python -m app.cli ingest --include-text --out ...`); extraction needs the text as evidence.")
    run_id = data.get("run", {}).get("run_id") if isinstance(data.get("run"), dict) else None
    return clusters, run_id


def print_day2_summary(res) -> None:
    out, c = sys.stdout, res.stats.counters
    llm = res.stats.sections.get("llm", {})
    out.write(f"\nDay 2 run {res.run_id}  ({res.stats.total_seconds:.2f}s)  ranking reference time {res.reference_time.isoformat()}\n")
    out.write(f"Clusters: {c.get('clusters_total', 0)} | extracted: {c.get('clusters_extracted', 0)} | failed: {c.get('clusters_failed', 0)} | "
              f"skipped: {c.get('clusters_skipped', 0)} | filtered out: {c.get('stories_filtered_out', 0)} | duplicates merged: {c.get('duplicates_merged', 0)}\n")
    out.write(f"Stories ranked: {c.get('stories_ranked', 0)} (needs review: {c.get('stories_needs_review', 0)}, conflicts flagged: {c.get('conflicts_flagged', 0)})\n")
    toks = f"{llm.get('input_tokens')} in / {llm.get('output_tokens')} out" if llm.get("input_tokens") is not None else "unavailable"
    cost = llm.get("estimated_cost_usd")
    out.write(f"LLM: {llm.get('provider')}/{llm.get('model')} requests={llm.get('requests')} retries={llm.get('retries')} "
              f"repairs={llm.get('repair_attempts')} tokens={toks} cost={'$' + format(cost, '.4f') if cost is not None else 'unavailable'}\n")
    for st in res.stories:
        flag = " [REVIEW: " + ", ".join(st.review_reasons) + "]" if st.needs_review else ""
        out.write(f"  #{st.rank:<2} {st.ranking.score:.3f} {st.category_label:<26} {st.headline or st.source_title}{flag}\n")
    for f in res.failures:
        out.write(f"  FAILED  {f.cluster_id} {f.canonical_title!r}: {f.stage}/{f.code}\n")
    for f in res.skipped:
        out.write(f"  SKIPPED {f.cluster_id} {f.canonical_title!r}: {f.code}\n")
    for f in res.filtered_out:
        out.write(f"  FILTERED {f['cluster_id']} {f['source_title']!r}: {f['reason']}\n")


def run_extract(args) -> int:
    from app.intelligence.llm_client import LLMConfig, LLMConfigError, MockLLMClient, build_llm_client
    from app.intelligence.mock_script import scripted_handler
    from app.intelligence.pipeline import result_to_json as day2_to_json, run_intelligence

    settings = Settings.from_env()
    configure_logging(settings.log_level)
    clusters, ingestion_run_id = load_ingestion_clusters(args.input)
    if args.max_clusters:
        clusters = clusters[: args.max_clusters]
    now = datetime.now(timezone.utc)
    if args.now:
        try:
            now = datetime.fromisoformat(args.now.replace("Z", "+00:00"))
        except ValueError:
            raise CLIError("--now must be an ISO timestamp, e.g. 2026-12-09T08:00:00Z") from None
    llm_cfg = None
    if args.mock_llm:
        try:
            script = json.loads(Path(args.mock_llm).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CLIError(f"cannot read mock LLM script {args.mock_llm}: {type(exc).__name__}") from None
        client = MockLLMClient(scripted_handler(script))
    else:
        try:
            llm_cfg = LLMConfig.from_env()
        except LLMConfigError as exc:
            raise CLIError(str(exc)) from None
        client = build_llm_client(llm_cfg, settings.llm_timeout)

    async def go():
        async with client:
            return await run_intelligence(clusters, settings, client, now=now, ingestion_run_id=ingestion_run_id, llm_config=llm_cfg)

    try:
        res = asyncio.run(go())
    except ValueError as exc:  # e.g. invalid ranking weights
        raise CLIError(str(exc)) from None
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(day2_to_json(res), indent=2, ensure_ascii=False), encoding="utf-8")
    print_day2_summary(res)
    sys.stdout.write(f"\nWrote {out}\n")
    return 0 if (res.stories or res.filtered_out or not clusters) else 2


def run_edition(args) -> int:
    from app.publishing.service import PublishError, generate_from_day2
    from app.publishing.store import EditionStore, StoreError

    settings = Settings.from_env()
    path = Path(args.input)
    try:
        day2 = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        raise CLIError(f"input file not found or unreadable: {path} (run `python -m app.cli extract` first)") from None
    except ValueError:
        raise CLIError(f"{path} is not valid JSON") from None
    generated_at = None
    if args.generated_at:
        try:
            generated_at = datetime.fromisoformat(args.generated_at.replace("Z", "+00:00"))
        except ValueError:
            raise CLIError("--generated-at must be an ISO timestamp, e.g. 2026-12-09T09:00:00Z") from None
    try:
        store = None if args.no_store else EditionStore(args.db or settings.db_path)
        gen = generate_from_day2(day2, store, generated_at=generated_at, edition_id=args.edition_id)
    except (PublishError, StoreError) as exc:
        raise CLIError(getattr(exc, "message", str(exc))) from None
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "edition.md").write_text(gen.markdown, encoding="utf-8")
    (out / "edition.json").write_text(gen.edition.model_dump_json(indent=2), encoding="utf-8")
    st = gen.edition.stats
    sys.stdout.write(f"Edition {gen.edition.edition_id}: {st.stories_published} stories "
                     f"({', '.join(f'{k}={v}' for k, v in gen.edition.counts.items())}), {st.stories_needs_review} need review\n")
    sys.stdout.write(f"Wrote {out / 'edition.md'}\nWrote {out / 'edition.json'}\n")
    sys.stdout.write(f"Stored in {store.path}\n" if store else "Not stored (--no-store)\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="news-digest")
    sub = p.add_subparsers(dest="cmd", required=True)
    ing = sub.add_parser("ingest", help="fetch sources, extract, dedupe and cluster")
    ing.add_argument("--sources", default="sources.toml")
    ing.add_argument("--out", default="data/ingestion.json")
    ing.add_argument("--include-text", action="store_true", help="include full clean_text in the JSON output")
    ing.add_argument("--demo", action="store_true", help="offline demo: serve tests/fixtures (use with examples/sources.demo.toml)")
    ing.add_argument("--max-items", type=int, help="override max_items for every source")
    ext = sub.add_parser("extract", help="Day 2: LLM extraction, grounding, filtering and ranking of ingestion clusters")
    ext.add_argument("--input", default="data/ingestion.json", help="Day 1 JSON written with `ingest --include-text`")
    ext.add_argument("--out", default="data/day2.json")
    ext.add_argument("--mock-llm", metavar="SCRIPT.json", help="offline demo: replay scripted LLM responses instead of calling a provider")
    ext.add_argument("--now", help="ISO timestamp used as the ranking reference time (default: current time)")
    ext.add_argument("--max-clusters", type=int, help="process only the first N clusters")
    edn = sub.add_parser("edition", help="Day 3: build edition.md / edition.json from a Day 2 JSON file and store it in SQLite")
    edn.add_argument("--input", default="data/day2.json", help="Day 2 JSON written by `extract`")
    edn.add_argument("--out-dir", default="data/edition", help="folder for edition.md and edition.json")
    edn.add_argument("--db", help="SQLite file (default: DIGEST_DB_PATH or data/digest.db)")
    edn.add_argument("--no-store", action="store_true", help="write the files only; do not save to SQLite")
    edn.add_argument("--generated-at", help="ISO timestamp to record as generation time (default: now; fixed value gives reproducible samples)")
    edn.add_argument("--edition-id", help="explicit edition id (default: generated)")
    args = p.parse_args(argv)

    if args.cmd in ("extract", "edition"):
        try:
            return run_extract(args) if args.cmd == "extract" else run_edition(args)
        except CLIError as exc:
            sys.stderr.write(f"error: {exc}\n")
            return 2

    settings = Settings.from_env()
    configure_logging(settings.log_level)
    sources = load_sources(args.sources)
    if args.max_items:
        sources = [s.model_copy(update={"max_items": args.max_items}) for s in sources]

    res = asyncio.run(run_ingestion(sources, settings, transport=demo_transport() if args.demo else None))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result_to_json(res, args.include_text), indent=2, ensure_ascii=False), encoding="utf-8")
    print_summary(res)
    sys.stdout.write(f"\nWrote {out}\n")
    return 0 if res.stats.counters.get("sources_succeeded", 0) > 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
