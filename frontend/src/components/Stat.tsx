import Counter from "./reactbits/Counter/Counter";

/** Number tile. The animated digits (React Bits Counter) stay accessible: Counter renders a screen-reader value itself. */
export default function Stat({ label, value, hint, tone = "default" }: { label: string; value: number; hint?: string; tone?: "default" | "amber" }) {
  return (
    <div className="rounded-xl border border-line bg-paper px-5 py-4 shadow-soft">
      <p className="text-sm text-muted">{label}</p>
      <div className={`mt-2 font-display font-semibold ${tone === "amber" && value > 0 ? "text-amber" : "text-ink"}`}>
        <Counter value={value} fontSize={38} fontWeight={600} textColor="currentColor" />
      </div>
      {hint && <p className="mt-1.5 text-xs text-muted">{hint}</p>}
    </div>
  );
}
