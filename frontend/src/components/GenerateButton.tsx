import { Loader2, Sparkles } from "lucide-react";
import { useEdition } from "../context/EditionContext";

export default function GenerateButton({ className = "", variant = "solid" }: { className?: string; variant?: "solid" | "outline" }) {
  const { generate, generating } = useEdition();
  const base = "inline-flex items-center justify-center gap-2 rounded-lg px-4 py-2.5 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-70";
  const look = variant === "solid" ? "bg-ink text-paper hover:bg-ink-soft" : "border border-line-strong bg-paper text-ink hover:border-ink";
  return (
    <button type="button" onClick={() => void generate()} disabled={generating} aria-busy={generating} className={`${base} ${look} ${className}`}>
      {generating ? <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden="true" /> : <Sparkles className="h-4 w-4" aria-hidden="true" />}
      {generating ? "Generating…" : "Generate Edition"}
    </button>
  );
}
