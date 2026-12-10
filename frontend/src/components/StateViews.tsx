import { Inbox, Loader2, ServerCrash } from "lucide-react";
import { useEdition } from "../context/EditionContext";
import GenerateButton from "./GenerateButton";

export function LoadingState({ label = "Loading the latest edition…" }: { label?: string }) {
  return (
    <div role="status" className="flex items-center justify-center gap-3 py-24 text-muted">
      <Loader2 className="h-5 w-5 animate-spin motion-reduce:animate-none" aria-hidden="true" /> {label}
    </div>
  );
}

export function ErrorState() {
  const { error, refresh } = useEdition();
  return (
    <div role="alert" className="mx-auto max-w-md rounded-xl border border-line bg-paper px-6 py-10 text-center shadow-soft">
      <ServerCrash className="mx-auto h-8 w-8 text-danger" aria-hidden="true" />
      <h2 className="mt-4 font-display text-xl font-semibold">Couldn't load the edition</h2>
      <p className="mt-2 text-sm text-muted">{error}</p>
      <button type="button" onClick={() => void refresh()} className="mt-5 rounded-lg border border-line-strong px-4 py-2 text-sm font-medium hover:border-ink">Try again</button>
    </div>
  );
}

export function NoEditionState() {
  return (
    <div className="mx-auto max-w-md rounded-xl border border-dashed border-line-strong bg-paper px-6 py-12 text-center">
      <Inbox className="mx-auto h-8 w-8 text-muted" aria-hidden="true" />
      <h2 className="mt-4 font-display text-xl font-semibold">No edition yet</h2>
      <p className="mt-2 text-sm text-muted">Nothing has been published. Generate the first edition to see stories here.</p>
      <GenerateButton className="mt-5" />
    </div>
  );
}

export function EmptyList({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="rounded-xl border border-dashed border-line-strong px-6 py-12 text-center">
      <Inbox className="mx-auto h-7 w-7 text-muted" aria-hidden="true" />
      <p className="mt-3 font-medium">{title}</p>
      {hint && <p className="mt-1 text-sm text-muted">{hint}</p>}
    </div>
  );
}

/** Renders loading / error / empty states, otherwise the page content. */
export function EditionGate({ children }: { children: (edition: NonNullable<ReturnType<typeof useEdition>["edition"]>) => React.ReactNode }) {
  const { status, edition } = useEdition();
  if (status === "loading") return <LoadingState />;
  if (status === "error") return <ErrorState />;
  if (!edition) return <NoEditionState />;
  return <>{children(edition)}</>;
}
