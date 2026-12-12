import { Loader2, Sparkles } from "lucide-react";
import { useEdition } from "../context/EditionContext";
import type { GenerateMode } from "../api/types";

const MODES: { value: GenerateMode; label: string; hint: string }[] = [
  { value: "live", label: "Live", hint: "Fetches real news and calls the LLM. Takes a few minutes." },
  { value: "fixture", label: "Fixture demo", hint: "Synthetic data, no network, no LLM." },
];

export function ModeSelect({ className = "" }: { className?: string }) {
  const { mode, setMode, generating } = useEdition();
  return (
    <fieldset disabled={generating} className={className}>
      <legend className="sr-only">Edition source</legend>
      <div className="grid grid-cols-2 gap-1 rounded-lg border border-line bg-ivory p-1" role="radiogroup" aria-label="Edition source">
        {MODES.map((m) => (
          <label key={m.value} className={`cursor-pointer rounded-md px-2 py-1.5 text-center text-xs font-medium transition-colors has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-accent ${mode === m.value ? "bg-paper text-ink shadow-soft" : "text-muted hover:text-ink"}`}>
            <input type="radio" name="edition-mode" value={m.value} checked={mode === m.value} onChange={() => setMode(m.value)} className="sr-only" />
            {m.label}
          </label>
        ))}
      </div>
      <p className="mt-1.5 text-[0.7rem] leading-snug text-muted">{MODES.find((m) => m.value === mode)?.hint}</p>
    </fieldset>
  );
}

/** Truthful loading text: the backend's real stage when it reports one, otherwise a plain overall message. No percentages. */
export function ProgressLine() {
  const { generating, progress, mode } = useEdition();
  if (!generating) return null;
  const detail = progress?.stage_label
    ? `${progress.stage_label}${progress.stage === "extracting" && progress.clusters_total ? ` (${progress.clusters_total} stories)` : ""}`
    : mode === "live" ? "Working… live generation can take a few minutes." : "Working…";
  return <p role="status" aria-live="polite" className="text-xs leading-snug text-muted">{detail}{progress?.elapsed_s !== undefined ? ` · ${Math.round(progress.elapsed_s)}s` : ""}</p>;
}

export default function GenerateButton({ className = "", variant = "solid", showMode = true }: { className?: string; variant?: "solid" | "outline"; showMode?: boolean }) {
  const { generate, generating } = useEdition();
  const base = "inline-flex items-center justify-center gap-2 rounded-lg px-4 py-2.5 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-70";
  const look = variant === "solid" ? "bg-ink text-paper hover:bg-ink-soft" : "border border-line-strong bg-paper text-ink hover:border-ink";
  return (
    <div className={`space-y-2 ${className}`}>
      {showMode && <ModeSelect />}
      <button type="button" onClick={() => void generate()} disabled={generating} aria-busy={generating} className={`${base} ${look} w-full`}>
        {generating ? <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden="true" /> : <Sparkles className="h-4 w-4" aria-hidden="true" />}
        {generating ? "Generating…" : "Generate Edition"}
      </button>
      <ProgressLine />
    </div>
  );
}
