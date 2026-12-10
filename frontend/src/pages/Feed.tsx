import { useMemo } from "react";
import { useSearchParams } from "react-router-dom";
import { Search } from "lucide-react";
import { EditionGate, EmptyList } from "../components/StateViews";
import StoryRow from "../components/StoryRow";
import { CATEGORY_META, CATEGORY_ORDER, entityName } from "../lib/format";
import type { CategoryKey, Edition } from "../api/types";

function Feed({ edition }: { edition: Edition }) {
  const [params, setParams] = useSearchParams();
  const catParam = params.get("category");
  const category = CATEGORY_ORDER.includes(catParam as CategoryKey) ? (catParam as CategoryKey) : null;
  const q = params.get("q") ?? "";
  const reviewOnly = params.get("review") === "1";

  const update = (changes: Record<string, string | null>) => {
    const p = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) { if (v) p.set(k, v); else p.delete(k); }
    setParams(p, { replace: true });
  };

  const all = useMemo(() => edition.sections.flatMap((s) => s.stories).sort((a, b) => a.rank - b.rank), [edition]);
  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return all.filter((s) => (!category || s.category === category) && (!reviewOnly || s.needs_review)
      && (!needle || s.headline.toLowerCase().includes(needle) || (entityName(s) ?? "").toLowerCase().includes(needle)));
  }, [all, category, q, reviewOnly]);
  const filtered = category !== null || q.trim() !== "" || reviewOnly;

  return (
    <div>
      <header>
        <p className="text-xs font-semibold uppercase tracking-[0.12em] text-accent">News Feed</p>
        <h1 className="font-display mt-1 text-3xl font-semibold sm:text-[2.2rem]">Ranked stories</h1>
        <p className="mt-2 text-sm text-muted">In ranking order, best first. Open a story for extracted details and sources.</p>
      </header>

      <div className="mt-7 space-y-4">
        <label className="relative block">
          <span className="sr-only">Search by headline or company or person name</span>
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" aria-hidden="true" />
          <input type="search" value={q} onChange={(e) => update({ q: e.target.value || null })} placeholder="Search headline, company or person"
            className="w-full rounded-lg border border-line-strong bg-paper py-2.5 pl-9 pr-3 text-sm placeholder:text-muted focus:border-accent focus:outline-none" />
        </label>
        <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Filter by category">
          {[null, ...CATEGORY_ORDER].map((key) => {
            const active = key === category;
            const count = key ? edition.counts[key] ?? 0 : all.length;
            return (
              <button key={key ?? "all"} type="button" onClick={() => update({ category: key })} aria-pressed={active}
                className={`rounded-lg border px-3 py-1.5 text-sm transition-colors ${active ? "border-ink bg-ink text-paper" : "border-line-strong bg-paper text-ink-soft hover:border-ink"}`}>
                {key ? CATEGORY_META[key].short : "All"} <span className={active ? "text-paper/70" : "text-muted"}>{count}</span>
              </button>
            );
          })}
          <label className="ml-auto inline-flex cursor-pointer items-center gap-2 text-sm text-ink-soft">
            <input type="checkbox" checked={reviewOnly} onChange={(e) => update({ review: e.target.checked ? "1" : null })} className="h-4 w-4 accent-[#0f766e]" /> Needs review only
          </label>
        </div>
      </div>

      <p className="mt-6 text-sm text-muted" aria-live="polite">{shown.length} {shown.length === 1 ? "story" : "stories"}{filtered ? " match your filters" : ""}</p>
      <div className="mt-4">
        {shown.length > 0 ? shown.map((s) => <StoryRow key={s.cluster_id} story={s} />)
          : all.length === 0 ? <EmptyList title="This edition has no stories" hint="The latest run produced nothing to publish." />
          : <div><EmptyList title="No stories match your filters" hint="Try a different search or category." />
              <div className="mt-4 text-center"><button type="button" onClick={() => setParams(params.get("story") ? { story: params.get("story")! } : {}, { replace: true })} className="text-sm text-accent hover:underline">Clear filters</button></div></div>}
      </div>
    </div>
  );
}

export default function FeedPage() {
  return <EditionGate>{(ed) => <Feed edition={ed} />}</EditionGate>;
}
