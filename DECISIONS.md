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

- **Vertex AI with the developer's gcloud login (ADC)** in the developer's GCP project (`GOOGLE_CLOUD_PROJECT`),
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


## 2026-12-06 — Phone-line latency, household noise, test matrix (judges' asks)

- **Phone audio is measured through a simulated carrier leg, not real PSTN.** A real Exotel number
  needs an account with KYC, which was not possible on deadline day. `/ws/call?line=pstn` makes
  the gateway take and return 8 kHz PCM16 (Exotel AgentStream's format) and resample 8k→16k in,
  24k→8k out (`adapters/telephony_audio.py`, numpy windowed-sinc FIR that keeps state across
  20 ms frames). The scripted caller puts its audio through a phone leg first: 16k→8 kHz,
  300–3400 Hz band-pass, G.711 μ-law. The carrier's own network delay is not included; the
  Exotel adapter itself (their JSON/base64 envelope) is still to be written on top of this.
- **Scripted caller moved into the repo** (`scripts/test_caller/`): macOS TTS elder lines
  (`clips.json`, Hindi for Kamla, code-switched Hinglish for Mary), a synthetic TV track
  (overlapping Hindi/English newsreader lines over a music bed, invented text), `run_matrix.sh`
  (each run against a fresh isolated backend on :8001, so runs never see each other's entries and
  the demo store on :8000 is untouched) and `report.py` (tables, and publishing to /tests).
  First-word latency is measured at the caller, which knows exactly when the elder stopped.
- **Mary's correction line changed** to fit her care plan (Losartan is a morning tablet):
  "Haan, maine afternoon wali calcium tablet li… no no, sorry, morning wali BP tablet, Losartan."
- **Finding: a TV in the room stopped the agent from ever speaking.** Gemini's VAD reported
  `ACTIVITY_START` on the TV within 0.24 s and never `ACTIVITY_END` (a TV never pauses), so the
  model waited for the "user" to finish: no greeting, no reply, for 4 minutes. Same at 10, 15
  and 20 dB below the elder's voice, and with start sensitivity LOW / end HIGH.
- **Fix: a gateway noise gate** (`live/noise_gate.py`). Each frame is compared with the
  background level, min(median, 5 × 10th percentile) of the last 10 s of frame levels (the
  TV's typical level; when the elder does most of the talking, the 10th percentile is their
  pauses, so they are never mistaken for background). Frames under 7× background are attenuated
  30 dB before Gemini; sustained sound (≥100 ms) holds the gate open 400 ms for word endings.
  Off when the background is below RMS 40 (a quiet room, or a browser with noise suppression).
  Tuned offline on the real clips and TV through the phone leg (TV let through ~1% of the time,
  1.5 short bursts a minute; elder speech kept 76% at 15 dB, 92% at 20 dB), then verified live.
  A first version used the plain median: a talkative elder in a quiet room raised it to their
  own level and the gate muted them (23% of frames kept in simulation; caught by a quiet run
  showing gated frames). Regression test added.
- **VAD defaults: start sensitivity LOW, prefix padding 300 ms.** Short TV bursts that get past
  the gate no longer count as the elder starting to talk. Quiet-room barge-in still stopped the
  agent in about 0.5 s with these settings.
- **Latency timer uses the same background level** (speech = above 5× background, floor RMS 500).
  With the old fixed threshold a TV kept every frame "voiced" and every reply became an
  unmeasured overlap.
- **`<no speech detected>` stripped from transcripts.** The model emits it in its output
  transcription; the markup filter now removes any short `<…>` tag.
- **/tests can show results for calls outside the store**: a test run may carry `measured`
  numbers (same shape as the auto-filled ones); edits from the page keep them.
- **10 dB is beyond what the gate handles**: the agent talks but mishears and is cut off. 10 dB
  is a TV right next to a speakerphone; on a handset held to the mouth a TV ~2 m away is about
  20 dB below the voice. Real phones and browsers also run their own noise suppression, which
  the scripted caller does not.

## 2026-12-06 — Salesforce as the live CRM (user request)

- **Salesforce Cases replace Freshdesk as the default ticketing target**, at the user's request
  (they supplied a Salesforce Developer Edition org; Freshdesk was never configured). Freshdesk
  stays as an option (`TICKETING_PROVIDER=freshdesk`). With no provider set, Salesforce is used
  when its client id and instance URL are present.
- **Auth: OAuth 2.0 client-credentials flow** of the org's Connected App. Only the instance URL,
  client id and client secret are used; the user password in the supplied env file is not
  needed and not copied. The token is cached and fetched again once on a 401.
- **Only the three Salesforce values were copied** from the user's general env file into
  RozCare's `.env` (git-ignored). That file holds keys for unrelated services; none of them are
  read by RozCare.
- **Mapping:** alert → Case (Subject "[RED] Name — reason", plain-text Description with the care
  log and rule, Priority High for red / Medium for amber, Status New, Origin Phone,
  SuppliedName/SuppliedPhone). Visit request → internal CaseComment + Status Escalated (waiting
  for the care manager). Approval → comment + Working. Alert closed as not needed → comment +
  Closed. The console shows the CaseNumber and links to the Case in Lightning.
- **Shared interface** (`integrations/ticketing.py`): both clients expose the same five members
  and raise `TicketingError`; `ticket_sync` works with either. The alert keeps the ticket id in
  `freshdesk_ticket_id` (field name predates Salesforce) and the display number in
  `ticket_number`.
- Tests blank all Salesforce settings, so the suite can never create real Cases.

## 2026-12-06 — Final test matrix and live Salesforce verification

- **Salesforce verified live** before the matrix: a scripted dizziness call on an isolated backend
  created Case 00001026 (High, Origin Phone), added the "visit requested" comment (status
  Escalated) and, after console approval, the "visit approved" comment (status Working). Read back
  with a read-only SOQL query.
- **The matrix was run twice with the same audio settings**: once with no CRM configured (Freshdesk
  key was empty, so every "ticket" check failed for that reason alone), then again with
  Salesforce on. The README table is the second run; the first is cited for the quiet-room
  barge-in figures and the TV totals (5/8 R-07, 4/8 barge-in across both).
- **TV results are reported as they came out, not tuned further on deadline day.** Quiet calls
  pass every check; at 15 dB TV the agent sometimes mishears short answers and corrections.
- **Test check renamed** "Freshdesk ticket created" → "CRM ticket created" (provider-neutral).

## 2026-12-06 — Noise gate v2 and VAD start sensitivity: TV calls now pass the story

- **Root cause of the TV failures: the v1 gate cut the elder, not too little TV.** Replaying the
  scripted clips + TV through TurnTimer + NoiseGate offline: at 15 dB the fixed 7× gate passed
  only 25–41% of the elder's speech frames in browser audio (60–79% through the phone line) and
  0% at 10 dB, so Gemini heard fragments ("haan, sahi hai" lost; TV lines transcribed as the
  elder). It had been tuned on the phone path only. TV leaked 1–3% of the time, which was fine.
- **Why one fixed margin cannot work:** relative to the background estimate, TV peaks (p99,
  100 ms smoothed) sit ~+5 dB in a browser (music bed) but ~+12 dB through the phone band-pass,
  while the elder's quieter quarter sits at +10 / +12 dB. So the gate now **learns the TV's own
  peaks**: p95 of the smoothed level of frames it kept closed; open at +3 dB for 80 ms, hold at
  −2 dB, ceiling bounded to 1.5–5× background (the cap stops a runaway where gated speech raises
  the ceiling), 100 ms smoothing, a clearly loud single frame passes at once (word onsets).
- **Call start:** the first 0.5 s is held back unless near-silent and the gate is strict until it
  has learned the TV. Before, 1–7 s of TV passed at call start; Gemini took it as the elder
  talking and held the greeting (6–11 s). Every TV-only gate opening in the replays was this.
- **VAD start sensitivity LOW → HIGH.** Cross-correlating the clips against the recorded mic
  audio showed Gemini committing to the elder's speech 0.6–2 s late in browser TV calls (0.25 s
  on the phone path), worst on the first answer, which starts with a short "haan,": the start
  of the correction ("subah wali... nahi nahi") was never heard. LOW had been chosen to ignore TV
  bursts; the new gate keeps those out instead.
- **Tried and rejected:** frame-level hysteresis (held open by TV on the phone path), a fixed
  envelope margin (same trade as v1), open +4 dB (collapsed at 10 dB).
- **Live result, full matrix at 15 dB (one run each, fresh backend, live Salesforce):** 8/8
  calls pass correction, R-07, Case, no unapproved promise and answering the interruption (v1:
  4/8). Quiet calls unchanged (median ~2.2 s, barge-in 480–537 ms). Still weak with TV: barge-in
  stops in 0.9–1.0 s in the browser (0.6 s phone); a short "haan, sahi hai" is sometimes missed,
  leaving a 6–15 s pause before the agent goes on (p90 4–9 s); one phone greeting took 7.4 s.
  Offline at 10 dB the Hinglish clips keep only 32–49% of speech frames: still not handled.
- Process note: intermediate gate versions were tested live (4 TV calls each) before this one;
  their results are not kept in the results JSONs, which all come from the final configuration.
- **Gated audio is now silenced: attenuation 30 dB → 60 dB.** The first TV call on Cloud Run
  had 4 cut-offs and a 5.4 s greeting. Replaying its recorded mic audio showed the gate *closed*
  at each one, yet Gemini, at HIGH start sensitivity, detected and transcribed the TV after it
  had been turned down 30 dB ("dheere chalaayen", vegetable prices). At 60 dB the gaps are
  effectively digital silence, as in the quiet runs. The 4 TV calls rerun locally at 60 dB
  (these are the results JSONs): all pass every story check; TTFA p90 3.0–3.6 s (30 dB:
  4.1–9.2 s; the 6–15 s pauses after a short "haan" are gone); median 2.3–2.6 s; no spurious
  cut-offs; barge-in 599–674 ms in the browser (was ~0.95 s) but 893–1,398 ms on the phone line
  (was ~0.6 s). The gate opened within 80–120 ms there; the delay is Gemini's VAD, single runs.
