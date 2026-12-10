import { Link } from "react-router-dom";
import { ArrowRight } from "lucide-react";
import { EditionGate, EmptyList } from "../components/StateViews";
import GenerateButton from "../components/GenerateButton";
import Stat from "../components/Stat";
import StoryRow from "../components/StoryRow";
import { CATEGORY_META, CATEGORY_ORDER, formatDate } from "../lib/format";
import type { Edition } from "../api/types";

function Overview({ edition }: { edition: Edition }) {
  const stories = edition.sections.flatMap((s) => s.stories).sort((a, b) => a.rank - b.rank);
  const top = stories.slice(0, 5);
  const represented = edition.sections.filter((s) => s.story_count > 0).length;
  const total = edition.stats.stories_published;
  const s = edition.stats;
  const llm = s.llm;

  return (
    <div className="space-y-12">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-xs font-semibold uppercase tracking-[0.12em] text-accent">Overview</p>
          <h1 className="font-display mt-1 text-3xl font-semibold sm:text-[2.2rem]">Latest edition</h1>
          <p className="mt-2 text-sm text-muted">Generated {formatDate(edition.generated_at, true)} · <span className="break-all">{edition.edition_id}</span></p>
        </div>
        <GenerateButton variant="outline" className="lg:hidden" />
      </header>

      <section aria-label="Edition summary" className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat label="Stories published" value={total} />
        <Stat label="Need review" value={s.stories_needs_review} tone="amber" hint={total ? `of ${total} stories` : undefined} />
        <Stat label="Categories represented" value={represented} hint="of 4 sections" />
        <Stat label="Source sites" value={s.distinct_source_domains} hint={`${s.source_urls_in_published_stories} source links`} />
      </section>

      <section>
        <h2 className="font-display text-xl font-semibold">Category distribution</h2>
        {total === 0 ? <div className="mt-4"><EmptyList title="This edition has no stories" /></div> : (
          <ul className="mt-5 space-y-3">
            {CATEGORY_ORDER.map((key) => {
              const count = edition.counts[key] ?? 0;
              return (
                <li key={key}>
                  <Link to={`/feed?category=${key}`} className="group grid grid-cols-[minmax(0,9rem)_1fr_2rem] items-center gap-3 text-sm sm:grid-cols-[12rem_1fr_2rem]">
                    <span className="truncate text-ink-soft group-hover:text-ink">{CATEGORY_META[key].short}</span>
                    <span className="h-2 rounded-full bg-line" aria-hidden="true"><span className="block h-2 rounded-full bg-accent" style={{ width: `${(count / total) * 100}%` }} /></span>
                    <span className="text-right tabular-nums text-ink">{count}</span>
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section>
        <div className="flex items-baseline justify-between gap-4">
          <h2 className="font-display text-xl font-semibold">Top stories</h2>
          <Link to="/feed" className="inline-flex items-center gap-1 text-sm text-accent hover:text-accent-strong">Full feed <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" /></Link>
        </div>
        <div className="mt-5">{top.length ? top.map((st) => <StoryRow key={st.cluster_id} story={st} />) : <EmptyList title="No stories to show" />}</div>
      </section>

      <section aria-label="Run summary">
        <h2 className="font-display text-xl font-semibold">How this edition was made</h2>
        <dl className="mt-4 grid grid-cols-2 gap-x-6 gap-y-3 rounded-xl border border-line bg-paper p-5 text-sm sm:grid-cols-3">
          {([
            ["Clusters processed", s.clusters_processed], ["Stories filtered out", s.stories_filtered], ["Duplicates merged", s.duplicates_merged],
            ["Conflicts flagged", s.conflicts_flagged], ["Extractions failed", s.extractions_failed], ["Extractions skipped", s.extractions_skipped],
            ["LLM requests", llm.requests], ["Retries / repairs", llm.retries === null && llm.repair_attempts === null ? null : `${llm.retries ?? 0} / ${llm.repair_attempts ?? 0}`],
            ["Extraction model", llm.provider || llm.model ? `${llm.provider ?? "?"} / ${llm.model ?? "?"}` : null],
          ] as [string, number | string | null][]).map(([k, v]) => (
            <div key={k}><dt className="text-muted">{k}</dt><dd className="mt-0.5 font-medium text-ink">{v ?? "Not available"}</dd></div>
          ))}
          <div><dt className="text-muted">Tokens</dt><dd className="mt-0.5 font-medium text-ink">{llm.input_tokens === null ? "Not reported by provider" : `${llm.input_tokens} in / ${llm.output_tokens ?? "?"} out`}</dd></div>
          <div><dt className="text-muted">Estimated cost</dt><dd className="mt-0.5 font-medium text-ink">{llm.estimated_cost_usd === null ? "Not available" : `$${llm.estimated_cost_usd.toFixed(4)}`}</dd></div>
        </dl>
      </section>
    </div>
  );
}

export default function OverviewPage() {
  return <EditionGate>{(ed) => <Overview edition={ed} />}</EditionGate>;
}
