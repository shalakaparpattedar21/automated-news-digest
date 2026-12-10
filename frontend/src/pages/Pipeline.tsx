import { AlertCircle, CheckCircle2, CircleDot, Info } from "lucide-react";

const STAGES = [
  { n: "1", name: "Ingestion", points: ["RSS/Atom feeds and HTML sources", "Article extraction and normalisation", "URL normalisation", "Deduplication and clustering of the same story across outlets"] },
  { n: "2", name: "Intelligence", points: ["Structured extraction using an LLM provider", "Pydantic schema validation", "Source-text grounding of every extracted value", "Conflict detection between stories", "Relevance filtering and ranking"] },
  { n: "3", name: "Publishing", points: ["Markdown and JSON edition generation", "SQLite persistence", "FastAPI endpoints (this app reads them)"] },
];

export default function PipelinePage() {
  return (
    <div className="space-y-14">
      <header>
        <p className="text-xs font-semibold uppercase tracking-[0.12em] text-accent">About the Pipeline</p>
        <h1 className="font-display mt-1 text-3xl font-semibold sm:text-[2.2rem]">From raw articles to a published edition</h1>
        <p className="mt-3 max-w-2xl text-ink-soft">Three stages, each handing structured data to the next. Failures are recorded rather than hidden, and every story keeps the exact links it came from.</p>
      </header>

      <ol className="relative space-y-10 border-l border-line-strong pl-8">
        {STAGES.map((s) => (
          <li key={s.name} className="relative">
            <span className="absolute -left-[2.9rem] top-0 flex h-8 w-8 items-center justify-center rounded-full border border-line-strong bg-paper font-display text-sm text-accent">{s.n}</span>
            <h2 className="font-display text-xl font-semibold">{s.name}</h2>
            <ul className="mt-3 space-y-1.5 text-ink-soft">
              {s.points.map((p) => <li key={p} className="flex gap-2.5"><span className="mt-2.5 h-1 w-1 shrink-0 rounded-full bg-accent" aria-hidden="true" />{p}</li>)}
            </ul>
          </li>
        ))}
      </ol>

      <section>
        <h2 className="font-display text-2xl font-semibold">What the labels mean</h2>
        <div className="mt-5 grid gap-4 md:grid-cols-3">
          <div className="rounded-xl border border-line bg-paper p-5"><CheckCircle2 className="h-5 w-5 text-accent" aria-hidden="true" /><h3 className="mt-3 font-semibold">Supported</h3><p className="mt-1.5 text-sm leading-relaxed text-ink-soft">The value was found in the cited article text.</p></div>
          <div className="rounded-xl border border-line bg-paper p-5"><CircleDot className="h-5 w-5 text-amber" aria-hidden="true" /><h3 className="mt-3 font-semibold">Partial</h3><p className="mt-1.5 text-sm leading-relaxed text-ink-soft">Only some of the extracted information is supported, for example one of two named investors.</p></div>
          <div className="rounded-xl border border-line bg-paper p-5"><AlertCircle className="h-5 w-5 text-amber" aria-hidden="true" /><h3 className="mt-3 font-semibold">Needs review</h3><p className="mt-1.5 text-sm leading-relaxed text-ink-soft">The story's claims need additional editorial attention, for instance an unsupported value, an uncertain claim or a conflict with another story.</p></div>
        </div>
        <p className="mt-5 flex max-w-3xl gap-2.5 rounded-lg border border-line bg-ivory p-4 text-sm leading-relaxed text-ink-soft"><Info className="mt-0.5 h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
          <span>Grounding checks the extracted values against the article text only. It is not independent fact verification: an article can be wrong, and a "supported" label does not make a claim true.</span></p>
      </section>
    </div>
  );
}
