import { AlertCircle, CheckCircle2, CircleDot, FlaskConical, Radio } from "lucide-react";
import type { CategoryKey, EditionMode, Story } from "../api/types";
import { CATEGORY_META } from "../lib/format";

export function CategoryTag({ category }: { category: CategoryKey }) {
  return <span className="text-[0.7rem] font-semibold uppercase tracking-[0.08em] text-accent">{CATEGORY_META[category].short}</span>;
}

export function ReviewBadge({ className = "" }: { className?: string }) {
  return (
    <span className={`inline-flex items-center gap-1 rounded-md bg-amber-soft px-2 py-0.5 text-xs font-medium text-amber ${className}`}>
      <AlertCircle className="h-3.5 w-3.5" aria-hidden="true" /> Needs review
    </span>
  );
}

/** Mirrors the backend's grounding `support_level`. "supported" means found in the article text, not proven true. */
export function SupportBadge({ level }: { level: Story["support_level"] }) {
  if (!level) return null;
  const supported = level === "supported";
  const Icon = supported ? CheckCircle2 : CircleDot;
  const label = supported ? "Supported by article text" : level === "partial" ? "Partly supported" : `Support: ${level}`;
  return (
    <span className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-xs font-medium ${supported ? "bg-accent-soft text-accent-strong" : "bg-amber-soft text-amber"}`}>
      <Icon className="h-3.5 w-3.5" aria-hidden="true" /> {label}
    </span>
  );
}

/** Always shows where an edition came from, so synthetic data can never pass as live news. */
export function ModeBadge({ mode, className = "" }: { mode: EditionMode; className?: string }) {
  const live = mode === "live";
  const Icon = live ? Radio : FlaskConical;
  const label = live ? "Live edition" : mode === "fixture" ? "Fixture demo (synthetic)" : "Imported file";
  return (
    <span className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-xs font-medium ${live ? "bg-accent-soft text-accent-strong" : "bg-amber-soft text-amber"} ${className}`}>
      <Icon className="h-3.5 w-3.5" aria-hidden="true" /> {label}
    </span>
  );
}
