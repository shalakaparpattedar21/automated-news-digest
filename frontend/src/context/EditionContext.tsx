import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ApiError, generateEdition, getGenerateStatus, getLatestEdition } from "../api/client";
import type { Edition, GenerateMode, GenerateResponse, GenerateStatus } from "../api/types";

type Status = "loading" | "ready" | "empty" | "error";
export interface Notice { id: number; kind: "success" | "error"; message: string }

interface EditionState {
  edition: Edition | null;
  status: Status;
  error: string | null;
  generating: boolean;
  mode: GenerateMode;
  setMode: (m: GenerateMode) => void;
  progress: GenerateStatus | null; // real backend stage while generating, otherwise null
  notice: Notice | null;
  refresh: () => Promise<void>;
  generate: () => Promise<void>; // uses the selected mode
  dismissNotice: () => void;
}

const Ctx = createContext<EditionState | null>(null);

export function EditionProvider({ children }: { children: ReactNode }) {
  const [edition, setEdition] = useState<Edition | null>(null);
  const [status, setStatus] = useState<Status>("loading");
  const [error, setError] = useState<string | null>(null);
  const [generating, setGenerating] = useState(false);
  const [mode, setMode] = useState<GenerateMode>("live"); // live is the default; fixture is an explicit demo choice
  const [progress, setProgress] = useState<GenerateStatus | null>(null);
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
    setProgress(null);
    let polling = true;
    const poll = async () => {
      while (polling) {
        await new Promise((r) => setTimeout(r, 1500));
        if (!polling) break;
        try { const st = await getGenerateStatus(); if (polling && st.state === "running") setProgress(st); } catch { /* status is best-effort */ }
      }
    };
    void poll();
    try {
      const res: GenerateResponse = await generateEdition(mode);
      await refresh(); // always display what the backend now reports as latest
      setNotice({ id: Date.now(), kind: "success", message: `${res.mode === "live" ? "Live" : "Fixture (synthetic demo)"} edition generated: ${res.story_count} stories, ${res.needs_review_count} need review.` });
    } catch (e) {
      const message = e instanceof ApiError || e instanceof Error ? e.message : "Generation failed.";
      setNotice({ id: Date.now(), kind: "error", message });
    } finally {
      polling = false;
      inFlight.current = false;
      setGenerating(false);
      setProgress(null);
    }
  }, [refresh, mode]);

  const dismissNotice = useCallback(() => setNotice(null), []);
  const value = useMemo(() => ({ edition, status, error, generating, mode, setMode, progress, notice, refresh, generate, dismissNotice }),
    [edition, status, error, generating, mode, progress, notice, refresh, generate, dismissNotice]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useEdition(): EditionState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useEdition must be used inside <EditionProvider>");
  return v;
}
