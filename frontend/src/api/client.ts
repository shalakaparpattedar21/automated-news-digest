// The only place that talks to the backend. Components use the EditionContext, never fetch() directly.
import type { Edition, GenerateMode, GenerateResponse, GenerateStatus } from "./types";

// "/api" is proxied to FastAPI by Vite (dev + preview). Override with VITE_API_BASE_URL for a direct URL.
const BASE = (import.meta.env.VITE_API_BASE_URL ?? "/api").replace(/\/+$/, "");

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
    this.name = "ApiError";
  }
}

// Only codes whose server message is not already actionable get a rewrite. Server messages are otherwise shown as-is.
const FRIENDLY: Record<string, string> = {
  generation_in_progress: "An edition is already being generated. Try again in a moment.",
  storage_error: "The edition database could not be read or written.",
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, { ...init, headers: { Accept: "application/json", ...(init?.headers ?? {}) } });
  } catch {
    throw new ApiError(0, "network_error", "Cannot reach the backend. Is the FastAPI server running?");
  }
  if (res.ok) return (await res.json()) as T;
  let code = "http_error";
  let message = `The server responded with status ${res.status}.`;
  let enveloped = false;
  try {
    const body = await res.json();
    if (body?.error) { enveloped = true; code = body.error.code ?? code; message = body.error.message ?? message; }
  } catch { /* non-JSON error body (e.g. a proxy error page) */ }
  // A 5xx without the backend's {"error": ...} envelope comes from the proxy/gateway: the API itself is not answering.
  if (!enveloped && res.status >= 500) { code = "backend_unreachable"; message = "Cannot reach the backend. Is the FastAPI server running?"; }
  throw new ApiError(res.status, code, FRIENDLY[code] ?? message);
}

/** GET /editions/latest. Resolves to null when no edition exists yet (404 no_edition). */
export async function getLatestEdition(): Promise<Edition | null> {
  try {
    return await request<Edition>("/editions/latest");
  } catch (e) {
    if (e instanceof ApiError && e.status === 404 && e.code === "no_edition") return null;
    throw e;
  }
}

/** POST /editions/generate. The browser only ever sends a mode; the server decides files, sources and credentials. */
export function generateEdition(mode: GenerateMode = "live"): Promise<GenerateResponse> {
  return request<GenerateResponse>("/editions/generate", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode }),
  });
}

/** GET /editions/generate/status: real stage of the current/last generation. */
export function getGenerateStatus(): Promise<GenerateStatus> {
  return request<GenerateStatus>("/editions/generate/status");
}
