import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, generateEdition, getGenerateStatus, getLatestEdition } from "./client";

function mockFetch(impl: (url: string, init?: RequestInit) => Response | Promise<Response>) {
  const fn = vi.fn(async (url: string, init?: RequestInit) => impl(url, init));
  vi.stubGlobal("fetch", fn);
  return fn;
}
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

afterEach(() => vi.unstubAllGlobals());

describe("generateEdition", () => {
  it("sends only the mode, never a file path, and defaults to live", async () => {
    const f = mockFetch(() => json(201, { mode: "live" }));
    await generateEdition();
    await generateEdition("fixture");
    const bodies = f.mock.calls.map(([, init]) => JSON.parse(String(init?.body)));
    expect(bodies).toEqual([{ mode: "live" }, { mode: "fixture" }]);
    expect(f.mock.calls[0][0]).toBe("/api/editions/generate");
    expect(f.mock.calls[0][1]?.method).toBe("POST");
  });

  it("surfaces the server's actionable message for a missing LLM key", async () => {
    mockFetch(() => json(503, { error: { code: "llm_not_configured", message: "Live mode needs an LLM key on the server: GEMINI_API_KEY is not set." } }));
    const err = await generateEdition("live").catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(503);
    expect(err.code).toBe("llm_not_configured");
    expect(err.message).toContain("GEMINI_API_KEY");
  });

  it("maps a busy backend (409) to a friendly message", async () => {
    mockFetch(() => json(409, { error: { code: "generation_in_progress", message: "x" } }));
    const err = await generateEdition().catch((e) => e);
    expect(err.code).toBe("generation_in_progress");
    expect(err.message).toMatch(/already being generated/);
  });

  it("reports an unreachable backend for network errors and un-enveloped 5xx", async () => {
    mockFetch(() => { throw new TypeError("fetch failed"); });
    expect(await generateEdition().catch((e) => e)).toMatchObject({ code: "network_error", status: 0 });
    mockFetch(() => new Response("Bad gateway", { status: 502 }));
    expect(await generateEdition().catch((e) => e)).toMatchObject({ code: "backend_unreachable" });
  });

  it("passes through provider failures reported by the backend", async () => {
    mockFetch(() => json(502, { error: { code: "llm_auth_failed", message: "Gemini rejected the API key." } }));
    expect(await generateEdition().catch((e) => e)).toMatchObject({ status: 502, code: "llm_auth_failed", message: "Gemini rejected the API key." });
  });
});

describe("other endpoints", () => {
  it("getLatestEdition returns null on 404 no_edition and throws otherwise", async () => {
    mockFetch(() => json(404, { error: { code: "no_edition", message: "none" } }));
    expect(await getLatestEdition()).toBeNull();
    mockFetch(() => json(500, { error: { code: "storage_error", message: "db" } }));
    await expect(getLatestEdition()).rejects.toBeInstanceOf(ApiError);
  });

  it("getGenerateStatus returns the backend's status unchanged", async () => {
    const st = { state: "running", stage: "extracting", clusters_total: 7 };
    mockFetch(() => json(200, st));
    expect(await getGenerateStatus()).toEqual(st);
  });
});
