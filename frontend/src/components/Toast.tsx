import { useEffect } from "react";
import { CheckCircle2, X, XCircle } from "lucide-react";
import { useEdition } from "../context/EditionContext";

export default function Toast() {
  const { notice, dismissNotice } = useEdition();
  useEffect(() => {
    if (!notice || notice.kind === "error") return; // errors stay until dismissed
    const t = window.setTimeout(dismissNotice, 6000);
    return () => window.clearTimeout(t);
  }, [notice, dismissNotice]);
  if (!notice) return null;
  const ok = notice.kind === "success";
  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-4 z-50 flex justify-center px-4">
      <div role={ok ? "status" : "alert"} className={`toast-in pointer-events-auto flex max-w-md items-start gap-3 rounded-xl border bg-paper px-4 py-3 text-sm shadow-soft ${ok ? "border-accent/30" : "border-danger/30"}`}>
        {ok ? <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-accent" aria-hidden="true" /> : <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden="true" />}
        <p className="text-ink">{notice.message}</p>
        <button type="button" onClick={dismissNotice} aria-label="Dismiss message" className="-mr-1 rounded p-0.5 text-muted hover:text-ink"><X className="h-4 w-4" /></button>
      </div>
    </div>
  );
}
