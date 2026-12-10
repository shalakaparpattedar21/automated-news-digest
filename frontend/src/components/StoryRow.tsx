import { Link, useSearchParams } from "react-router-dom";
import type { Story } from "../api/types";
import { entityName, formatDate, hostname, isSafeUrl } from "../lib/format";
import { CategoryTag, ReviewBadge } from "./Badges";
import SourceLink from "./SourceLink";

/** Summary text exactly as extracted; for spotlights the "what they do" field. Never invented. */
export function storySummary(s: Story): string | null {
  if (s.summary) return s.summary;
  const d = s.data;
  const what = typeof d.what_they_do === "string" && !s.unverified_fields.includes("what_they_do") ? d.what_they_do : null;
  return what;
}

export default function StoryRow({ story, showCategory = true, rankLabel }: { story: Story; showCategory?: boolean; rankLabel?: string }) {
  const [params] = useSearchParams();
  const next = new URLSearchParams(params);
  next.set("story", story.cluster_id);
  const entity = entityName(story);
  const date = formatDate(story.published_at);
  const summary = storySummary(story);
  const src = story.source_urls[0];
  return (
    <article className="group relative border-b border-line py-6 first:pt-0 last:border-b-0">
      <div className="flex items-start gap-4">
        <span className="mt-1 w-7 shrink-0 text-right font-display text-lg text-line-strong tabular-nums" aria-hidden="true">{rankLabel ?? story.rank}</span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            {showCategory && <CategoryTag category={story.category} />}
            {story.needs_review && <ReviewBadge />}
          </div>
          <h3 className="mt-1.5 font-display text-[1.2rem] font-semibold leading-snug text-ink">
            <Link to={{ search: next.toString() }} className="after:absolute after:inset-0 hover:text-accent-strong" aria-label={`Open details: ${story.headline}`}>
              {story.headline}
            </Link>
          </h3>
          {summary && <p className="mt-1.5 line-clamp-2 text-[0.95rem] leading-relaxed text-ink-soft">{summary}</p>}
          <div className="relative z-10 mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[0.8rem] text-muted">
            {entity && <span className="font-medium text-ink-soft">{entity}</span>}
            {date && <span>{date}</span>}
            {story.score !== null && <span title="Day 2 ranking score (0 to 1)">Score {story.score.toFixed(2)}</span>}
            {src && (isSafeUrl(src) ? <SourceLink url={src} /> : <span>{hostname(src)}</span>)}
            {story.source_urls.length > 1 && <span>+{story.source_urls.length - 1} more</span>}
          </div>
        </div>
      </div>
    </article>
  );
}
