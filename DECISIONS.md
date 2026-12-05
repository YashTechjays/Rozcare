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

### Step 2: live voice loop

- **SDK receive loop.** In google-genai 3.7.0, `session.receive()` stops after each completed turn,
  so `CallSession` loops around it. A `receive()` that yields nothing means the server closed.
- **Speaking first.** Right after connect, the gateway sends a short text cue with
  `send_realtime_input(text=...)` so the agent greets first, like an answered phone call.
- **Time to first audio (TTFA).** Measured at the gateway per turn (`app/metrics.py`). The end of
  user speech is estimated two ways: the last uplink frame with PCM16 RMS ≥ `VAD_RMS_THRESHOLD`, and
  the arrival of the Live API's `voice_activity` ACTIVITY_END message if the server sends one. Both
  can only under-estimate, so TTFA is the larger of the two; the source is stored with each
  turn. The greeting is measured from the text cue and kept out of median/p90. Not included: the
  browser→server network leg (the telephony leg gets added in P1).
- **Barge-in.** Driven by the Live API's own VAD: on `server_content.interrupted` the gateway sends
  `{"type":"interrupted"}` and the browser flushes its playback queue. No local VAD in the browser.
- **Language.** `speech_config.language_code` is off by default (`LIVE_SET_LANGUAGE_CODE=false`)
  so a fixed code does not fight Hinglish code-switching; the system prompt picks the opening
  language. When it is on: `hi`→`hi-IN`, `en`→`en-US` (`en-IN` is not confirmed in the docs).
- **Developer API version.** With an API key the client pins `api_version="v1beta"`, as the Live
  docs do (SDK 3.x defaults to `v1`). Vertex uses the SDK default.
- **Session limits.** A Live connection lasts about 10 minutes and an audio session about 15. Daily
  check-ins are shorter, so step 2 turns on sliding-window context compression and logs `go_away`.
  Session resumption is deferred.
- **Mic uplink.** A bounded queue (~1 s) that drops the oldest frames, so a slow uplink never
  builds up latency; a backlog is sent in batches of up to 100 ms. Mute sends `audio_stream_end`.
- **Browser audio.** AudioWorklets in `frontend/public/worklets/` as plain JS, which Vite serves
  without transforming. Capture downsamples the native rate (48 kHz) to 16 kHz with a box-filter
  average. Playback runs in a 24 kHz `AudioContext`, through a `MediaStreamDestination` into an
  `<audio>` element so the agent's voice stays in the browser's echo-cancellation reference; if
  that element refuses to play, it falls back to the context output.
