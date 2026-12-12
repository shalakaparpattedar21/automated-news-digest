# Startup Signal — web frontend

A small React + TypeScript demo UI for the existing backend. It reads the latest edition from `GET /editions/latest` and can trigger `POST /editions/generate`. It adds no database and duplicates no backend logic.

**Two modes (selector above the Generate button):** **Live** (default) fetches real news and calls Gemini on the backend; **Fixture demo** rebuilds the synthetic Day 3 edition (invented companies, mock LLM, no network). Every edition shows a mode badge, and fixture editions show a banner "Synthetic demo data, not live news". Live setup, config and commands: [LIVE.md](LIVE.md). Live mode has only been verified with mocked HTTP and a mocked Gemini transport so far (see LIVE.md "What was verified").

## Stack

React 18, TypeScript (strict), Vite 7, Tailwind CSS 4, React Router 7, lucide-react. React Bits (from the provided zip, copied unmodified into `src/components/reactbits/`, with `.d.ts` typings): `SplitText` (hero headline), `AnimatedContent` (scroll reveals), `Counter` (overview numbers). These need `gsap` and `@gsap/react`. All three skip their motion under `prefers-reduced-motion`. React Bits is MIT + Commons Clause; see `src/components/reactbits/LICENSE.md`.

## Run on Windows PowerShell

Window 1, project root, venv active. Fixture mode needs nothing else; Live mode needs `GEMINI_API_KEY` and `GEMINI_MODEL` in `.env` (see LIVE.md):

```powershell
.\.venv\Scripts\Activate.ps1
python -m uvicorn app.api:create_app --factory --port 8000
```

Window 2:

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. The first visit to **Overview** shows "No edition yet" until you click **Generate Edition** (or you already generated one with the CLI/API into `data\digest.db`). Production check: `npm run build` then `npm run preview` (http://localhost:4173).

The dev/preview server forwards `/api/*` to `http://127.0.0.1:8000`, so no CORS setup is needed. To point elsewhere: `VITE_DEV_PROXY_TARGET` (proxy target), or `VITE_API_BASE_URL` (direct URL; then set `DIGEST_CORS_ORIGINS` on the backend). See `frontend/.env.example`.

## Structure

```
frontend/src/
  api/         client.ts (the only fetch code), types.ts (mirrors edition.v1)
  context/     EditionContext.tsx (latest edition, loading/error, generate)
  components/  AppShell, StoryRow, StoryDialog, Stat, GenerateButton, Toast, StateViews, Badges, ...
    reactbits/ SplitText, AnimatedContent, Counter (unmodified) + .d.ts
  pages/       Landing, Overview, Feed, Categories, Pipeline
  lib/         format.ts (labels, dates, safe URLs)
```

Routes: `/` landing; `/overview`, `/feed`, `/categories`, `/pipeline` inside the app shell. A story opens as a side panel via `?story=<cluster_id>`; feed filters live in the URL (`?category=`, `?q=`, `?review=1`), so views are linkable.

## API used

| Call | Used for |
|---|---|
| `GET /editions/latest` | all pages; a 404 `no_edition` becomes the "No edition yet" state |
| `POST /editions/generate` with body `{"mode": "live"\|"fixture"}` | Generate Edition; on success the page re-fetches latest |
| `GET /editions/generate/status` | polled every 1.5 s while generating; shows the backend's real stage (ingesting / extracting / publishing) and elapsed seconds, never a percentage |

`GET /editions/latest/markdown` is not used by the UI.

## Backend changes made for the UI

1. `POST /editions/generate` takes `{"mode"}` only; file paths from browsers are refused (LIVE.md). `DIGEST_DEFAULT_DAY2_PATH` now only affects fixture mode.
2. `DIGEST_CORS_ORIGINS` setting: optional, off by default.
3. Review notes for partly confirmed lists no longer show a Python list repr (also affects `edition.md`; sample files regenerated).

## Behaviour worth knowing

- Values the grounding layer could not find in the article text are still shown in the story panel, but tagged "Not found in source text"; "Supported" is explained as text support, not truth.
- Null fields are skipped, not filled in. A story's one-line summary is only shown when the backend provided one.
- Source links open in a new tab with `rel="noopener noreferrer nofollow"`; only http(s) URLs become links.
- Double submits are blocked (button disabled and a ref guard); the backend also returns 409 for concurrent generation.

## What was verified (Linux, headless Chromium, live FastAPI)

Build and type-check pass; Overview numbers and category counts equal the API response; feed order equals API rank order; category, search, and "needs review" filters return the API's counts; the story panel shows review notes, conflicts and source links; Generate Edition sends `POST {}` once, shows the loading state, then displays the new edition; error toasts and the backend-down state render; no horizontal overflow at 390 px width on any page; reduced-motion content is visible. Automated frontend tests: `npm test` (vitest) covers the API client only (request payload carries just the mode, error mapping for missing key, busy backend, unreachable backend, provider failures). Component/UI behaviour was checked by manual scripted runs that are not in the repository.

## Limitations

- Demo data only (see top). Fonts load from Google Fonts; offline they fall back to system fonts.
- No automated frontend tests are committed.
- Generation is a synchronous request; long LLM runs would hold the UI in "Generating…" with no progress detail.
- Only the latest edition is available; there is no edition history view.
- Not tested on Windows or in Safari/Firefox; tested in Chromium only.
- Counter digits are animated; the component provides screen-reader text, but I have not tested with a screen reader.
