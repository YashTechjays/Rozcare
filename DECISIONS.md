# DECISIONS

Short log of choices made while building. Newest at the bottom of each day.

## 2026-12-05

- **Repo location.** The RozCare repo lives in its own `rozcare/` folder with its own git history.
  Other folders next to it are not opened or referenced (clean-room rule).
- **Tooling.** Python 3.12 via `uv` (pinned `>=3.12,<3.13`); frontend uses npm + Vite (create-vite
  react-ts template, which ships `oxlint` as the linter) + Tailwind v4 via `@tailwindcss/vite`.
  Routing with `react-router` v8.
- **Dev networking.** Vite proxies `/api` and `/ws` to FastAPI on :8000, so the browser stays
  same-origin in dev. CORS is still configured for `FRONTEND_ORIGIN`.
- **Live model id.** Docs checked on 5 Dec 2026: `gemini-3.8-live` is GA on Vertex AI
  (incl. `us-central1`, `asia-south1`) and Stable on the Gemini Developer API. `gemini-4-live` is
  newer but only on the Developer API as of today, so the default stays `gemini-3.8-live`
  (env `GEMINI_LIVE_MODEL`). Audio in: PCM16 LE 16 kHz (`audio/pcm;rate=16000`); out: PCM16 LE 24 kHz.
- **Vertex env var.** google-genai 3.7.0 accepts both `GOOGLE_GENAI_USE_ENTERPRISE` (new name) and
  `GOOGLE_GENAI_USE_VERTEXAI` (brief's name). We keep the brief's name in `.env` and pass
  `vertexai=True, project, location` to `genai.Client` explicitly, so the env-name change can't bite.
