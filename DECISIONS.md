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

### Steps 3–7: tools, store, rules, Freshdesk, console, deploy

- **Store backends.** `STORE_BACKEND=firestore` in the cloud; `memory` (a JSON file in
  `backend/.data/`) for local dev and tests, so the demo runs without GCP. Queries are equality
  filters with sorting in Python, so Firestore needs no composite indexes. The app seeds the 5
  synthetic elders and 1 care manager on startup whenever the store is empty.
- **Read-back is enforced in code too.** `log_dose` / `log_symptom` / `log_mood` take a required
  `elder_confirmed` boolean (an addition to the brief's argument lists). The tool refuses with
  "read it back first" when it is false. The prompt still carries the read-back script; the flag
  makes the confirmation visible in the audit row.
- **Alert levels are the rules engine's, not the model's.** `raise_alert(level, reason)` re-runs
  the rules and stores the rules' level, rule id and reason; the model's level and reason are
  kept as `agent_level` / `agent_reason`. If the rules are green it refuses. Emergencies work
  because the agent logs the symptom first, and R-01 then fires red.
- **Rule matching.** R-07's dose condition does not require `taken=true` (the JSON shape doesn't
  say), so a missed BP dose plus dizziness also fires. `any_of` is a case-insensitive substring
  match on the symptom text, so "dizziness (chakkar)" matches. "Today" is the date in
  `TIMEZONE` (Asia/Kolkata).
- **Medicine matching.** The spoken medicine is mapped to the care plan by name; "BP tablet"
  wording maps to the elder's antihypertensive. That match supplies `medicine_class` for the
  rules.
- **Callback time.** Red: now + 30 min; amber: now + 120 min (env), rounded up to the quarter
  hour, in IST. The agent is told to say exactly that and nothing more.
- **Freshdesk.** The requester is the (synthetic) elder by name and phone. Priority: red=4,
  amber=3; status Open. A visit request adds a private note and sets the ticket to Pending (3).
  A visit decision adds a note and sets it back to Open (2). Closing an alert as not needed
  resolves the ticket (4). 3 tries with exponential backoff on 429/5xx/network errors; 4xx is
  not retried. On failure the alert is marked `sync_failed`, and the console shows it with a
  retry link. A visit note waits for its alert's ticket creation to finish.
- **Console approvals.** Alert-queue cards have "Approve visit / Reject" for a pending visit and
  "Acknowledge / Close as not needed" for the alert. If the call is still live, an approval is
  pushed into the conversation as a text update so the agent tells the elder.
- **Ending a call.** `end_call` saves the summary and sets a flag. After the next agent
  `turn_complete` the browser gets `agent_hangup`, and it hangs up once its playback queue
  drains. The server closes anyway after 20 s.
- **Latency scope.** Turns triggered by the greeting cue or a pushed update are measured from that
  push and labelled `kickoff` / `update`; only replies to the elder (`rms` / `vad`) count in
  median and p90.
- **Cost estimate.** `cost_inr = (in_min × RATE_AUDIO_IN + out_min × RATE_AUDIO_OUT) × INR_PER_USD
  + tel_min × RATE_TELEPHONY_INR_PER_MIN`. Telephony is already in INR, so it is not multiplied by
  INR_PER_USD (a deviation from the brief's formula, matching the env var's unit). Web calls have
  zero telephony minutes. It is labelled an estimate in the UI.
- **Family summary.** After a completed call, Gemini Flash (`GEMINI_TEXT_MODEL`) writes 2–3
  sentences for the first family contact; the result is stored as a console notification
  (`channel: console`). No SMS in this build. If the model is unset or fails, a template is used.
- **Live updates.** One in-process event bus feeds `/api/events` (SSE). The console refetches on
  events (debounced 250 ms) rather than patching state. A call going live is auto-selected.
- **Deploy shape.** One Cloud Run service serves FastAPI, the WebSockets, SSE and the built
  frontend, so everything is same-origin. `max-instances=1`: live sessions and the SSE bus are
  in process memory, which is fine for a demo; scaling out needs a shared bus (Pub/Sub) and
  sticky calls. Min 1 instance, session affinity, 3600 s timeout, CPU always allocated.
- **Test page (P1).** The 12 scenarios live in `backend/app/test_scenarios.json`. Results are
  stored in the `test_runs` collection; latency, alerts, doses and ticket are read from the linked
  call.
- **Not built (P1).** Exotel AgentStream phone calls, Cloud Scheduler `/calls/schedule-run` and
  SMS. They need telephony credentials and their protocol docs; the web call covers the demo.
  `CallSession` is transport-agnostic, so an Exotel adapter can be added later.

### 2026-12-05: first real Gemini runs

- **Vertex AI with the developer's gcloud login (ADC)** in project `<GCP_PROJECT>`,
  `us-central1`; no API key. The ADC quota project is the same project, so usage bills to its
  credit. `gemini-3.8-live` is accepted on Vertex.
- Smoke (plain session, Hindi): greeting in Hindi, 781 ms to first audio.
- Smoke (`--elder kamla`, full prompt + 10 tools): the agent called `get_care_plan`, then greeted
  "Namaste Kamla ji… daily check-in call"; 1,384 ms to first audio including the tool round trip.

### 2026-12-05: autonomous end-to-end calls and what they fixed

Ten full calls against real Gemini, driven by a scripted TTS "Kamla" over the browser WebSocket,
with the console approving the visit. Each run surfaced something; all fixes have unit tests.

- **Read-back is enforced by the server, not the prompt.** Run 1: the model logged a dose and
  only then asked "Sahi hai?", and logged a mood and a severity the elder never gave. Write tools
  are now two-step (stage, then commit), and a commit needs agent speech after staging plus a
  clear yes as the elder's *latest* answer in the live transcript (first yes/no word decides; a
  bare "ji"/"hmm" is yes; anything else is unclear and stays staged). A read-back spoken just
  before the staging call counts. Severe emergency symptoms skip the gate.
- **The model sometimes skips the commit call** (run 5: Amlodipine confirmed but never saved, so
  R-07 stayed green and the agent told the elder both doses were noted). Confirmed staged
  entries are now saved by the server before any other tool runs and at hang-up, with an
  `server_settle` audit row.
- **Alerts no longer depend on the model calling `raise_alert`.** Rules run after every saved
  entry; a new amber/red result creates the alert and ticket, and the save's reply tells the
  agent what to say.
- **Input transcripts lag the audio by ~2–2.5 s.** The commit waits up to 4 s for the elder's
  answer to appear; in practice it now arrives before the model's commit call.
- **The model sometimes says goodbye without `end_call`** (2 of 4 runs before the prompt fix).
  The gateway ends the call after a turn containing a clear farewell (alvida / goodbye / khuda
  hafiz / "call rakhti hoon"), only after the first 20 s.
- **Hang-up waits for the goodbye.** `agent_hangup` used to fire on the `turn_complete` of the
  segment before the `end_call` tool, cutting the goodbye off; it now waits for model audio after
  the tool response.
- **Care-manager updates wait for the agent to pause.** Pushing the approval text mid-sentence
  cut the agent off (and counted as a barge-in); updates are queued until `turn_complete`.
- **Latency honesty.** A `turn_complete` that carried only a tool call no longer resets the
  clock, so tool round trips count (the slowest turn had been missing). Replies starting within
  200 ms of the elder's last voiced frame are "overlap", not replies, and are excluded (a 3 ms
  "reply" had been pulling the median down). Each turn records how many tool calls it waited on.
- **Mic frames before Gemini connects are ignored** (they were counted as dropped frames).
- **Prompt:** one question per turn; read back first then stage; commit before speaking (speaking
  before the commit made the model repeat itself three times in run 4); call `request_visit`
  right away when asked; never say tool names; the call's chosen language overrides the elder's
  record (run 8 stayed in Hindi while the elder spoke English).
- **VAD silence kept at Gemini's default.** 500 ms shaved ~0.2 s off plain turns but lost the
  "nahi nahi, shaam wali" correction from the transcript; elders pause mid-sentence.
- **Not done: `NON_BLOCKING` function calls.** They could let the agent speak while saving
  (write turns ~2.2 s → ~1.4 s) but change the read-back protocol that now works, and Vertex
  support for this model is unverified. Candidate after the deadline.
- Stripped transcript junk the model emits ("---" lines, `<speaker:default>`, `{{pause}}`).

## 2026-12-05 — Debug logging and call traces

- **Per-call trace files** (`backend/logs/calls/<call_id>/`): `trace.jsonl` holds every message
  in and out of the call (Live config, raw Live messages with audio replaced by its size, tool
  args/results/durations, caller events and control messages, errors with tracebacks) plus
  `caller.wav` / `agent.wav`. Mic audio is summarised per second, not per 20 ms frame. Tracing is
  best effort: a failed write stops tracing and never the call. On by default because all data
  is synthetic; recording real elders would need consent and should default to off.
- **`backend.log`** mirrors the console (rotated) and adds API request bodies, Freshdesk
  request/response bodies and Gemini Flash summary prompts/replies.
- **Plain-language call errors.** A Vertex permission error now tells the caller which project
  was refused and to rerun `gcloud auth application-default login` with the owning account
  (it happened when the ADC login was switched to a work account without access).

## 2026-12-06 — Fixes from the traced end-to-end calls (runs 11–13)

- **Alert levels in the saved summary come from the rules engine.** The model wrote "raised an
  amber alert" for a red R-07 although the tool result said red. `end_call` now replaces any
  "red/amber/green alert" wording in the model's summary with "an alert" and appends the rules
  engine's alerts (level, rule, reason, callback time).
- **One reminder before ending without mood.** `end_call` answers `not_yet` once per call when no
  mood was logged, unless the elder's last words are a goodbye ("bas", "rakhti hoon", "bye"...)
  or the call raised an R-01 emergency. The second `end_call` always ends the call.
- **One open alert per rule per day.** A second call the same day re-matched R-07 (evening BP
  dose plus the afternoon's dizziness) and raised a twin alert and ticket. `ensure_alert` now
  reuses the elder's alert for that rule still open from today; a visit requested in a later
  call attaches to it, so its note lands on the existing ticket.
- **Entries and alerts are stamped with the tool clock** (`ctx.now()`), the same clock the rules
  use to pick "today". Six tests had started failing after midnight because the store used the
  wall clock while the tests pin theirs; in production both are the wall clock.
- **Gemini stalls are logged** as `gemini_stream_gap` (more than 1.5 s between audio chunks of one
  reply) and counted in the call summary as `stream_gaps`. Run 11 had a 9.3 s stall mid-sentence
  on Gemini's side (our loop kept running, the uplink backed up and dropped 29 mic frames); runs
  12 and 13 had none.
- **The greeting ends with a question** (the first medicine question, or the next topic when no
  medicine is due); two greetings had ended with no question, leaving the elder waiting.

## 2026-12-06 — UI restyled after the enyihealth frontend (user-approved exception)

- **Exception to the clean-room rule, approved by the user for the visual style only.** The user
  asked for RozCare's UI to look like their enyihealth frontend and gave access to that repo. Its
  design language was read (Tailwind tokens, layout shell, dashboard and call-screen components);
  no files, assets, logos or code were copied. RozCare's components were rewritten by hand.
- **Palette changed from the Techjays colours** in the brief to that style: near-white page
  (#fafafa), white rounded-xl cards with soft shadows, a deep blue-teal primary (#155e80), warm
  yellow for the one suggestion needing attention, standard status colours. Requested by the user.
- **Layout:** white left sidebar (nav with descriptions, status chips, care manager), page header
  card, a "needs attention" suggestion card, "Today's snapshot" metric cards, today's calls as a
  table, alerts beside it, then the call timeline and call quality, then recent calls. The elder
  call page is a dark call screen with a status badge, large captions and round controls.

