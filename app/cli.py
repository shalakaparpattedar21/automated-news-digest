"""Command line entry point.  python -m app.cli ingest --sources sources.toml --out data/ingestion.json"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from app.config import Settings, load_sources
from app.monitoring.metrics import configure_logging
from app.pipeline import IngestionResult, run_ingestion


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


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="news-digest")
    sub = p.add_subparsers(dest="cmd", required=True)
    ing = sub.add_parser("ingest", help="fetch sources, extract, dedupe and cluster")
    ing.add_argument("--sources", default="sources.toml")
    ing.add_argument("--out", default="data/ingestion.json")
    ing.add_argument("--include-text", action="store_true", help="include full clean_text in the JSON output")
    ing.add_argument("--demo", action="store_true", help="offline demo: serve tests/fixtures (use with examples/sources.demo.toml)")
    ing.add_argument("--max-items", type=int, help="override max_items for every source")
    args = p.parse_args(argv)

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
