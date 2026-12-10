import { useEffect, useRef } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { AlertCircle, Info, X } from "lucide-react";
import type { Edition, Story } from "../api/types";
import { CATEGORY_META, entityName, formatDate, isSafeUrl, str, strList } from "../lib/format";
import { CategoryTag, ReviewBadge, SupportBadge } from "./Badges";
import SourceLink from "./SourceLink";

interface Field { key: string; label: string; value: string | string[] }

/** Extracted fields in display order for each category. Missing values are skipped, never filled in. */
function fieldsFor(s: Story): Field[] {
  const d = s.data;
  const out: Field[] = [];
  const add = (key: string, label: string, v: unknown) => {
    const list = Array.isArray(v) ? strList(v) : null;
    if (list) { if (list.length) out.push({ key, label, value: list }); return; }
    const t = str(v);
    if (t) out.push({ key, label, value: t });
  };
  switch (s.category) {
    case "fundraising":
      add("company", "Company", d.company); add("round", "Round", d.round); add("amount", "Amount", d.amount); add("investors", "Investors", d.investors);
      if (s.summary === null) add("summary", "Summary (extracted)", d.summary);
      break;
    case "talent_move":
      add("person", "Person", d.person); add("previous_role", "Previous role", d.previous_role); add("new_role", "New role", d.new_role);
      if (s.summary === null) add("summary", "Summary (extracted)", d.summary);
      break;
    case "startup_hiring":
      add("company", "Company", d.company); add("stage", "Stage", d.stage); add("notable_roles", "Notable roles", d.notable_roles); add("apply_or_source_url", "Apply / source", d.apply_or_source_url);
      break;
    case "company_spotlight":
      add("company", "Company", d.company); add("what_they_do", "What they do", d.what_they_do); add("why_it_matters", "Why it matters", d.why_it_matters);
      break;
  }
  return out;
}

function FieldValue({ f }: { f: Field }) {
  if (Array.isArray(f.value)) return <>{f.value.join(", ")}</>;
  if (f.key === "apply_or_source_url" && isSafeUrl(f.value)) return <SourceLink url={f.value} />;
  return <>{f.value}</>;
}

export default function StoryDialog({ edition }: { edition: Edition }) {
  const [params, setParams] = useSearchParams();
  const id = params.get("story");
  const stories = edition.sections.flatMap((s) => s.stories);
  const story = id ? stories.find((s) => s.cluster_id === id) : undefined;
  const closeRef = useRef<HTMLButtonElement>(null);

  const close = () => { const p = new URLSearchParams(params); p.delete("story"); setParams(p, { replace: true }); };

  useEffect(() => {
    if (!story) return;
    const opener = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { const p = new URLSearchParams(window.location.search); p.delete("story"); setParams(p, { replace: true }); } };
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("keydown", onKey); document.body.style.overflow = prevOverflow; opener?.focus?.(); };
    // re-run only when a different story opens
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [story?.cluster_id]);

  if (id && !story) return null; // unknown id in the URL: render nothing rather than a broken panel
  if (!story) return null;

  const fields = fieldsFor(story);
  const entity = entityName(story);
  const date = formatDate(story.published_at);
  const flag = (key: string) => story.unverified_fields.includes(key) ? "unverified" : story.partial_fields.includes(key) ? "partial" : null;

  return (
    <div className="fixed inset-0 z-40 flex justify-end">
      <div className="absolute inset-0 bg-ink/30" onClick={close} aria-hidden="true" />
      <div role="dialog" aria-modal="true" aria-labelledby="story-title" className="relative flex h-full w-full max-w-2xl flex-col overflow-y-auto border-l border-line bg-paper shadow-soft">
        <div className="sticky top-0 z-10 flex items-center justify-between gap-3 border-b border-line bg-paper/95 px-6 py-3 backdrop-blur">
          <div className="flex flex-wrap items-center gap-3"><CategoryTag category={story.category} />{story.needs_review && <ReviewBadge />}</div>
          <button ref={closeRef} type="button" onClick={close} aria-label="Close details" className="rounded-md p-1.5 text-muted hover:bg-ivory hover:text-ink"><X className="h-5 w-5" /></button>
        </div>

        <div className="space-y-8 px-6 py-7">
          <header>
            <h2 id="story-title" className="font-display text-[1.7rem] font-semibold leading-tight">{story.headline}</h2>
            {story.headline_from_source_title && <p className="mt-2 text-xs text-muted">Headline taken from the article title because the generated headline was not supported by the article text.</p>}
            <p className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted">
              {entity && <span className="font-medium text-ink-soft">{entity}</span>}
              {date && <span>Reported {date}</span>}
              <span>Rank #{story.rank} overall · #{story.section_rank} in {CATEGORY_META[story.category].short}</span>
              {story.score !== null && <span>Score {story.score.toFixed(2)}</span>}
            </p>
          </header>

          {story.summary && <section><h3 className="text-xs font-semibold uppercase tracking-[0.08em] text-muted">Summary</h3><p className="mt-2 leading-relaxed text-ink-soft">{story.summary}</p></section>}

          {fields.length > 0 && (
            <section>
              <h3 className="text-xs font-semibold uppercase tracking-[0.08em] text-muted">Extracted details</h3>
              <dl className="mt-3 divide-y divide-line rounded-lg border border-line">
                {fields.map((f) => {
                  const fl = flag(f.key);
                  return (
                    <div key={f.key} className="grid gap-1 px-4 py-3 sm:grid-cols-[9rem_1fr] sm:gap-4">
                      <dt className="text-sm text-muted">{f.label}</dt>
                      <dd className={`text-sm ${fl === "unverified" ? "text-muted" : "text-ink"}`}>
                        <FieldValue f={f} />
                        {fl === "unverified" && <span className="ml-2 inline-block rounded bg-amber-soft px-1.5 py-0.5 text-xs font-medium text-amber">Not found in source text</span>}
                        {fl === "partial" && <span className="ml-2 inline-block rounded bg-amber-soft px-1.5 py-0.5 text-xs font-medium text-amber">Partly confirmed</span>}
                      </dd>
                    </div>
                  );
                })}
              </dl>
            </section>
          )}

          {story.needs_review && (
            <section className="rounded-lg border border-amber/25 bg-amber-soft/60 p-4">
              <h3 className="flex items-center gap-2 text-sm font-semibold text-amber"><AlertCircle className="h-4 w-4" aria-hidden="true" /> Review notes</h3>
              <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-ink-soft">
                {story.review_notes.map((n, i) => <li key={i}>{n}</li>)}
                {story.uncertain_claims.map((c, i) => <li key={`u${i}`}>Model-flagged uncertain claim: {c}</li>)}
              </ul>
            </section>
          )}

          {story.conflicts_with.length > 0 && (
            <section>
              <h3 className="text-xs font-semibold uppercase tracking-[0.08em] text-muted">Conflicting records</h3>
              <p className="mt-2 text-sm text-ink-soft">Another story about the same company reports different details. Check the sources before relying on either.</p>
              <ul className="mt-2 space-y-1 text-sm">
                {story.conflicts_with.map((c) => (
                  <li key={c.cluster_id}>
                    <Link to={{ search: `?story=${encodeURIComponent(c.cluster_id)}` }} replace className="text-accent underline-offset-2 hover:underline">{c.headline ?? c.cluster_id}</Link>
                  </li>
                ))}
              </ul>
            </section>
          )}

          <section>
            <h3 className="text-xs font-semibold uppercase tracking-[0.08em] text-muted">Sources</h3>
            <ul className="mt-2 space-y-1.5 text-sm">
              {story.source_urls.map((u) => <li key={u} className="break-all"><SourceLink url={u} className="mr-2" /><span className="text-xs text-muted">{u}</span></li>)}
            </ul>
          </section>

          <section className="rounded-lg border border-line bg-ivory p-4">
            <div className="flex flex-wrap items-center gap-3"><h3 className="text-sm font-semibold">Verification</h3><SupportBadge level={story.support_level} />
              {story.verification_score !== null && <span className="text-xs text-muted">Support score {story.verification_score.toFixed(2)}</span>}</div>
            <p className="mt-2 flex gap-2 text-xs leading-relaxed text-muted"><Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>{edition.scope_note}</span></p>
          </section>
        </div>
      </div>
    </div>
  );
}
