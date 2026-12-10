import { EditionGate, EmptyList } from "../components/StateViews";
import StoryRow from "../components/StoryRow";
import { CATEGORY_META } from "../lib/format";
import { ReviewBadge } from "../components/Badges";
import type { Edition } from "../api/types";

function Categories({ edition }: { edition: Edition }) {
  return (
    <div>
      <header>
        <p className="text-xs font-semibold uppercase tracking-[0.12em] text-accent">Categories</p>
        <h1 className="font-display mt-1 text-3xl font-semibold sm:text-[2.2rem]">The edition by section</h1>
        <nav aria-label="Sections" className="mt-4 flex flex-wrap gap-x-5 gap-y-1 text-sm">
          {edition.sections.map((s) => <a key={s.category} href={`#${s.category}`} className="text-accent hover:underline">{CATEGORY_META[s.category].short} ({s.story_count})</a>)}
        </nav>
      </header>
      <div className="mt-10 space-y-14">
        {edition.sections.map((sec) => (
          <section key={sec.category} id={sec.category} className="scroll-mt-20">
            <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line-strong pb-3">
              <h2 className="font-display text-2xl font-semibold">{sec.label}</h2>
              <p className="flex items-center gap-3 text-sm text-muted">{sec.story_count} {sec.story_count === 1 ? "story" : "stories"}{sec.needs_review_count > 0 && <ReviewBadge className="ml-1" />}</p>
            </div>
            <p className="mt-3 text-sm text-ink-soft">{CATEGORY_META[sec.category].blurb}</p>
            <div className="mt-6">{sec.stories.length ? sec.stories.map((s) => <StoryRow key={s.cluster_id} story={s} showCategory={false} rankLabel={String(s.section_rank)} />)
              : <EmptyList title="No stories in this section" hint="Nothing in this edition fit here." />}</div>
          </section>
        ))}
      </div>
    </div>
  );
}

export default function CategoriesPage() {
  return <EditionGate>{(ed) => <Categories edition={ed} />}</EditionGate>;
}
