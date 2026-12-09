"""Repeatable deduplication benchmark: optimized (blocking) vs naive all-pairs, on synthetic labelled data.

    python -m benchmarks.bench_dedup --sizes 100 500 1000 5000

Both modes run the SAME pair evaluator and the SAME guarded clustering; the only difference is candidate
generation (token-index blocking vs every pair). That isolates the effect of blocking and keeps accuracy comparable.
Ground truth comes from the generator (story ids), so precision/recall are real, not assumed.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import random
import statistics
import sys
import time
import tracemalloc
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import Settings
from app.deduplication.clusterer import cluster_articles
from app.deduplication.url_normalizer import normalize_url
from app.ingestion.normalizer import build_article

SYL = "ac me zen ith nor wind or bit pix el for ge quar tz riv et sa ble lum en vex ta ko mi ra lo ve dyn ar".split()
SUFFIX = ["Robotics", "Labs", "Bio", "Health", "Energy", "AI", "Systems", "Freight", "Pay", "Cloud", "Security", "Data"]
FIRST = ["Priya", "Tom", "Alex", "Wei", "Sara", "Diego", "Amara", "Ken", "Lena", "Omar", "Nina", "Raj"]
ROLES = ["technology", "product", "financial", "operating", "revenue"]
ROUNDS = ["seed", "Series A", "Series B", "Series C"]
AMOUNTS = [3, 5, 8, 10, 12, 15, 20, 25, 30, 40, 50, 75, 100]
PRODUCTS = ["Atlas", "Beacon", "Cascade", "Dynamo", "Ember", "Falcon", "Granite"]
CITIES = ["Berlin", "Lisbon", "Austin", "Pune", "Toronto", "Lagos"]
SOURCES = [f"Source{i}" for i in range(12)]
NOW = datetime(2026, 12, 8, tzinfo=timezone.utc)


class Gen:
    def __init__(self, seed: int):
        self.r = random.Random(seed)
        self.used: set[str] = set()

    def word(self) -> str:
        while True:
            w = "".join(self.r.choice(SYL) for _ in range(self.r.choice((2, 3)))).capitalize()
            if w not in self.used:
                self.used.add(w)
                return w

    def company(self, share_first: str | None = None) -> str:
        return f"{share_first or self.word()} {self.r.choice(SUFFIX)}"

    def person(self) -> str:
        return f"{self.r.choice(FIRST)} {self.word()}"

    def story(self, kind: str, company: str, avoid: dict | None = None) -> dict:
        r = self.r
        s = {"kind": kind, "c": company}
        if kind == "funding":
            while True:
                s.update(a=r.choice(AMOUNTS), r=r.choice(ROUNDS))
                if not avoid or (s["a"], s["r"]) != (avoid.get("a"), avoid.get("r")):
                    break
            s["inv"] = f"{self.word()} {r.choice(['Ventures', 'Capital', 'Partners'])}"
        elif kind == "leadership":
            s.update(p=self.person(), role=r.choice(ROLES))
        elif kind == "launch":
            s.update(pn=f"{r.choice(PRODUCTS)} {self.word()}")
        elif kind == "acquisition":
            s.update(o=self.company())
        else:
            c1, c2 = r.sample(CITIES, 2)
            s.update(c1=c1, c2=c2)
        return s

    TITLES = {
        "funding": ["{c} raises ${a}M in {r} funding", "{c} raises ${a} million {r}", "{inv} leads ${a}M {r} round in {c}",
                    "{c} secures ${a}M {r} led by {inv}", "{c} closes ${a}M {r} to expand platform", "{c} lands ${a} million in {r} funding"],
        "leadership": ["{c} hires {p} as chief {role} officer", "{p} joins {c} as chief {role} officer",
                       "{c} appoints {p} chief {role} officer", "{c} names {p} as new chief {role} officer"],
        "launch": ["{c} launches {pn}", "{c} unveils {pn}", "{c} debuts {pn} for enterprises"],
        "acquisition": ["{c} acquires {o}", "{c} buys {o} in all-stock deal", "{o} acquired by {c}"],
        "hiring": ["{c} is hiring engineers as it nears launch", "{c} opens roles in {c1} and {c2}", "{c} is recruiting founding engineers"],
    }
    LEADS = {
        "funding": ["{c}, a startup building software for its industry, said on Tuesday that it has raised ${a} million in a {r} round led by {inv}.",
                    "{inv} has led a ${a} million {r} round in {c}, the startup said on Tuesday, as it expands its platform."],
        "leadership": ["{c} has appointed {p} as chief {role} officer, the company confirmed on Monday.",
                       "{p} is joining {c} as its new chief {role} officer, according to a company statement released on Monday."],
        "launch": ["{c} announced {pn} on Wednesday, a new product aimed at enterprise customers.", "The company unveiled {pn} this week, according to {c}."],
        "acquisition": ["{c} said on Thursday it will acquire {o} in a deal that closes next quarter.", "{o} is being acquired by {c}, the companies said on Thursday."],
        "hiring": ["{c} is hiring across engineering and go-to-market as it prepares for launch, according to its careers page.",
                   "Open roles at {c} include backend engineers and a head of sales, with offices in {c1} and {c2}."],
    }
    FILL = " The team said the new capital and headcount will support customer pilots over the next two quarters, with further updates expected in the new year."

    def render(self, s: dict, variant: int) -> tuple[str, str]:
        t = self.TITLES[s["kind"]]
        l = self.LEADS[s["kind"]]
        fmt = {k: v for k, v in s.items() if k != "kind"}
        title = t[variant % len(t)].format(**fmt)
        lead = l[variant % len(l)].format(**fmt) + self.FILL
        return title, lead


def generate(n: int, seed: int = 42):
    """Returns (raw_records, truth) where raw_records is a list of dicts and truth maps normalized_url -> story id."""
    g = Gen(seed)
    r = g.r
    target_unique = int(n * 0.93)
    records, truth, story_id, urls = [], {}, 0, []
    while len(urls) < target_unique:
        kind = r.choices(["funding", "leadership", "launch", "acquisition", "hiring"], [40, 20, 15, 10, 15])[0]
        company = g.company(share_first=r.choice(list(g.used)) if g.used and r.random() < 0.10 else None)  # 10%: shares first word
        stories = [g.story(kind, company)]
        if r.random() < 0.20:  # sibling story, same company, different event (hard negative)
            sib_kind = kind if r.random() < 0.6 else r.choice(["funding", "leadership", "launch", "acquisition", "hiring"])
            if not (kind == "hiring" and sib_kind == "hiring"):  # two "hiring" posts by one company are not distinguishable events
                stories.append(g.story(sib_kind, company, avoid=stories[0]))
        base = NOW - timedelta(days=r.uniform(1, 14))
        for s in stories:
            story_id += 1
            k = r.choices([1, 2, 3, 4], [45, 30, 15, 10])[0]
            variants = r.sample(range(6), k) if k <= 6 else list(range(k))
            srcs = r.sample(SOURCES, k)
            sbase = base + timedelta(hours=r.uniform(-20, 20))
            for v, src in zip(variants, srcs):
                title, lead = g.render(s, v)
                if r.random() < 0.3:
                    title += f" - {src}"
                url = f"https://{src.lower()}.example.com/{sbase:%Y/%m}/{story_id}-{len(urls)}"
                records.append(dict(title=title, url=url, published_at=sbase + timedelta(hours=r.uniform(0, 30)),
                                    source_name=src, clean_text=lead if r.random() < 0.7 else ""))
                truth[normalize_url(url)] = story_id
                urls.append(url)
    records = records[:target_unique]
    while len(records) < n:  # exact-URL duplicates with cosmetic URL variants
        src = dict(r.choice(records[:target_unique]))
        u = src["url"]
        src["url"] = r.choice([u + "?utm_source=rss&utm_medium=feed", u.replace("https://", "http://www."), u + "/", u + "#comments", u + "?fbclid=abc123"])
        records.append(src)
    r.shuffle(records)
    return records, truth


def pairs_from_labels(ids_to_label: dict[str, int]) -> set[tuple[str, str]]:
    groups: dict[int, list[str]] = {}
    for i, lab in ids_to_label.items():
        groups.setdefault(lab, []).append(i)
    out = set()
    for ids in groups.values():
        ids.sort()
        out.update((ids[a], ids[b]) for a in range(len(ids)) for b in range(a + 1, len(ids)))
    return out


def run_once(articles, settings, blocking, memory=False):
    if memory:
        tracemalloc.start()
    t = time.perf_counter()
    res = cluster_articles(articles, settings, blocking=blocking)
    dt = time.perf_counter() - t
    peak = None
    if memory:
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    return res, dt, peak


def cpu_model() -> str:
    try:
        for line in open("/proc/cpuinfo"):
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sizes", type=int, nargs="+", default=[100, 500, 1000, 5000])
    ap.add_argument("--repeats", type=int, default=3, help="repeats for the optimized path (median reported)")
    ap.add_argument("--naive-max", type=int, default=5000, help="skip naive baseline above this size")
    ap.add_argument("--naive-mem-max", type=int, default=1000, help="measure naive peak memory only up to this size (tracemalloc is slow)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="benchmarks/results")
    args = ap.parse_args()

    settings = Settings()
    rows = []
    for n in args.sizes:
        records, truth = generate(n, args.seed)
        t = time.perf_counter()
        for rec in records:
            normalize_url(rec["url"])
        t_norm = time.perf_counter() - t
        articles = [build_article(text_source="full_article", **rec) for rec in records]
        label = {a.article_id: truth[a.normalized_url] for a in articles}
        truth_pairs = pairs_from_labels(label)

        def score(pairs):
            tp = len(pairs & truth_pairs)
            return dict(precision=round(tp / len(pairs), 4) if pairs else 1.0, recall=round(tp / len(truth_pairs), 4) if truth_pairs else 1.0,
                        tp=tp, fp=len(pairs - truth_pairs), fn=len(truth_pairs - pairs))

        times, opt = [], None
        for _ in range(args.repeats):
            opt, dt, _ = run_once(articles, settings, True)
            times.append(dt)
        _, _, opt_peak = run_once(articles, settings, True, memory=True)
        row = dict(n_articles=n, unique_articles=opt.stats.unique_articles, true_story_pairs=len(truth_pairs),
                   url_normalization_s=round(t_norm, 4),
                   optimized=dict(total_s_median=round(statistics.median(times), 4), total_s_all=[round(x, 4) for x in times],
                                  stages_s=dict(exact=round(opt.stats.seconds_exact, 4), features=round(opt.stats.seconds_features, 4),
                                                scoring=round(opt.stats.seconds_blocking_and_scoring, 4), clustering=round(opt.stats.seconds_clustering, 4)),
                                  candidate_pairs=opt.stats.candidate_pairs, pairs_evaluated=opt.stats.pairs_evaluated,
                                  fuzzy_comparisons=opt.stats.fuzzy_comparisons, lead_comparisons=opt.stats.lead_comparisons,
                                  merges_blocked_by_guard=opt.stats.merges_blocked_by_guard, clusters=opt.stats.clusters,
                                  peak_mem_mb=round(opt_peak / 1e6, 2), accuracy=score(opt.matched_pairs)))
        if n <= args.naive_max:
            nv, dt, _ = run_once(articles, settings, False)
            peak = run_once(articles, settings, False, memory=True)[2] if n <= args.naive_mem_max else None
            row["naive"] = dict(total_s=round(dt, 4), candidate_pairs=nv.stats.candidate_pairs, pairs_evaluated=nv.stats.pairs_evaluated,
                                fuzzy_comparisons=nv.stats.fuzzy_comparisons, lead_comparisons=nv.stats.lead_comparisons,
                                merges_blocked_by_guard=nv.stats.merges_blocked_by_guard, clusters=nv.stats.clusters,
                                peak_mem_mb=round(peak / 1e6, 2) if peak else None, accuracy=score(nv.matched_pairs))
            row["blocking_vs_naive"] = dict(pairs_found_by_naive_missed_by_blocking=len(nv.matched_pairs - opt.matched_pairs),
                                            pairs_found_only_by_blocking=len(opt.matched_pairs - nv.matched_pairs),
                                            speedup_x=round(dt / statistics.median(times), 1),
                                            candidate_pair_reduction_x=round(nv.stats.candidate_pairs / max(1, opt.stats.candidate_pairs), 1))
        rows.append(row)
        print(json.dumps({k: row[k] for k in ("n_articles", "optimized", "naive", "blocking_vs_naive") if k in row}, indent=None)[:900], flush=True)

    env = dict(python=sys.version.split()[0], platform=platform.platform(), cpu=cpu_model(), cpu_count=os.cpu_count(),
               rapidfuzz=__import__("rapidfuzz").__version__, seed=args.seed, repeats=args.repeats,
               settings={k: getattr(settings, k) for k in ("title_threshold", "borderline_low", "lead_threshold", "merge_min_score", "entity_overlap_min",
                                                            "time_window_hours", "max_posting_size", "min_shared_tokens")})
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "latest.json").write_text(json.dumps(dict(environment=env, results=rows), indent=2))
    write_markdown(out / "BENCHMARK.md", env, rows)
    print(f"\nwrote {out}/latest.json and {out}/BENCHMARK.md")
    return 0


def write_markdown(path: Path, env: dict, rows: list[dict]) -> None:
    L = ["# Deduplication benchmark (generated by `python -m benchmarks.bench_dedup`)", "",
         "## Environment", "", f"- CPU: {env['cpu']} ({env['cpu_count']} logical cores)", f"- Python {env['python']}, RapidFuzz {env['rapidfuzz']}",
         f"- Platform: {env['platform']}", f"- Dataset seed: {env['seed']}; optimized path = median of {env['repeats']} runs; naive = single run",
         f"- Thresholds: {env['settings']}", "",
         "## Methodology", "",
         "- Synthetic labelled articles (funding / leadership / launch / acquisition / hiring stories, 1-4 reworded articles per story from different sources). "
         "~20% of stories have a *sibling* story about the same company (different amount/round/person/event) as a hard negative; ~10% of companies share a first word; "
         "~7% of records are exact-URL duplicates with cosmetic URL differences; ~70% of articles have body text.",
         "- Both modes use the same pair evaluator, vetoes, and guarded union-find. Only candidate generation differs (token-index blocking vs all pairs).",
         "- Times are `cluster_articles()` wall time (exact dedup + features + scoring + clustering). URL normalization is timed separately over all raw URLs.",
         "- Peak memory is `tracemalloc` peak inside `cluster_articles()` (Python allocations only; measured in a separate run because tracemalloc slows execution). Naive memory is measured only up to the size shown.",
         "- Precision/recall are pairwise over unique articles against generator ground truth (same story = positive pair).", "",
         "## Results", "",
         "| articles | unique | URL norm (s) | optimized total (s) | naive total (s) | speedup | candidate pairs opt / naive | fuzzy cmp opt / naive | peak MB opt / naive |",
         "|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        o, nv = r["optimized"], r.get("naive")
        L.append(f"| {r['n_articles']} | {r['unique_articles']} | {r['url_normalization_s']} | {o['total_s_median']} | {nv['total_s'] if nv else 'n/a'} | "
                 f"{r['blocking_vs_naive']['speedup_x'] if nv else 'n/a'}x | {o['candidate_pairs']:,} / {f'{nv['candidate_pairs']:,}' if nv else 'n/a'} | "
                 f"{o['fuzzy_comparisons']:,} / {f'{nv['fuzzy_comparisons']:,}' if nv else 'n/a'} | {o['peak_mem_mb']} / {nv['peak_mem_mb'] if nv and nv['peak_mem_mb'] is not None else 'n/a'} |")
    L += ["", "## Accuracy (pairwise vs ground truth)", "", "| articles | mode | precision | recall | TP | FP | FN | pairs naive found that blocking missed |", "|---:|---|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        for mode in ("optimized", "naive"):
            m = r.get(mode)
            if not m:
                continue
            a = m["accuracy"]
            miss = r["blocking_vs_naive"]["pairs_found_by_naive_missed_by_blocking"] if (mode == "optimized" and "blocking_vs_naive" in r) else ""
            L.append(f"| {r['n_articles']} | {mode} | {a['precision']} | {a['recall']} | {a['tp']} | {a['fp']} | {a['fn']} | {miss} |")
    p = path
    p.write_text("\n".join(L) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
