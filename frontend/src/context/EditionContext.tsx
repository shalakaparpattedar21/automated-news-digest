import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ApiError, generateEdition, getLatestEdition } from "../api/client";
import type { Edition, GenerateResponse } from "../api/types";

type Status = "loading" | "ready" | "empty" | "error";
export interface Notice { id: number; kind: "success" | "error"; message: string }

interface EditionState {
  edition: Edition | null;
  status: Status;
  error: string | null;
  generating: boolean;
  notice: Notice | null;
  refresh: () => Promise<void>;
  generate: () => Promise<void>;
  dismissNotice: () => void;
}

const Ctx = createContext<EditionState | null>(null);

export function EditionProvider({ children }: { children: ReactNode }) {
  const [edition, setEdition] = useState<Edition | null>(null);
  const [status, setStatus] = useState<Status>("loading");
  const [error, setError] = useState<string | null>(null);
  const [generating, setGenerating] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const inFlight = useRef(false); // guards double submits even before React re-renders

  const refresh = useCallback(async () => {
    setError(null);
    try {
      const ed = await getLatestEdition();
      setEdition(ed);
      setStatus(ed ? "ready" : "empty");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unexpected error");
      setStatus("error");
    }
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);

  const generate = useCallback(async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    setGenerating(true);
    try {
      const res: GenerateResponse = await generateEdition();
      await refresh(); // always display what the backend now reports as latest
      setNotice({ id: Date.now(), kind: "success", message: `Edition generated: ${res.story_count} stories, ${res.needs_review_count} need review.` });
    } catch (e) {
      const message = e instanceof ApiError || e instanceof Error ? e.message : "Generation failed.";
      setNotice({ id: Date.now(), kind: "error", message });
    } finally {
      inFlight.current = false;
      setGenerating(false);
    }
  }, [refresh]);

  const dismissNotice = useCallback(() => setNotice(null), []);
  const value = useMemo(() => ({ edition, status, error, generating, notice, refresh, generate, dismissNotice }),
    [edition, status, error, generating, notice, refresh, generate, dismissNotice]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useEdition(): EditionState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useEdition must be used inside <EditionProvider>");
  return v;
}
