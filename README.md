# RozCare

Children move to other cities for work; parents often stay back alone. **RozCare is a Gemini Live
voice agent that calls elders every day in Hindi or English (and Hinglish).** It checks medicines,
meals, mood and symptoms, **saves a dose or symptom only after the elder confirms it**, runs clinician-style rules on
what it heard, and turns that into real actions: care-log entries, a **Salesforce Case** (or Freshdesk ticket), a
visit request that a **care manager approves**, and a summary for the family.

**Live demo:** https://rozcare-357172829106.asia-south1.run.app (care console) ·
[/call/kamla](https://rozcare-357172829106.asia-south1.run.app/call/kamla) (elder call page, works
on a phone) · [/tests](https://rozcare-357172829106.asia-south1.run.app/tests) (scripted test results).

Built for *Build with Google Gemini* (Customer & Frontline Voice Agents). **All data is
synthetic**: every elder, phone number, carer and medicine is invented.

## Architecture

```
Browser (elder web call)  ──mic PCM16 16k──▶  /ws/call/{call_id}  ──▶  Gemini Live session
        ▲                                         (FastAPI gateway)       (GEMINI_LIVE_MODEL)
        └──────── PCM16 24k audio ◀────────────────────┘   │  tool calls
                                                            ▼
                                                   tools.py ──▶ rules_engine.py (JSON rules)
                                                      │              │
                                                      ▼              ▼
                                          Firestore (or local JSON)  Salesforce REST (Cases)
                                                      │
Care console (React) ◀── REST + SSE /api/events ──────┘
```

- `backend/app/live/session.py`: `CallSession` owns the Live connection, the audio pumps both
  ways, tool dispatch, the transcript and latency timing. It is transport-agnostic; the browser
  adapter is `adapters/web.py`.
- `backend/app/calls.py`: call lifecycle. It builds the elder's prompt, wires the tools, persists
  transcript, latency and cost, and runs the family summary.
- `backend/app/tools.py`: the 10 tools, plus `rules_engine.py` and `integrations/` (Salesforce, Freshdesk,
  family notifications).
- `frontend/`: React + Vite + TS + Tailwind. `/` is the care console, `/call/:elderId` the elder
  call page, `/tests` the scripted-test results.
- Cloud: a single Cloud Run service serves the API, WebSockets, SSE and the built frontend.

## How Gemini is used

| Where | What |
| --- | --- |
| **Gemini Live API, native audio** (`GEMINI_LIVE_MODEL`, default `gemini-3.8-live`) | Speech-to-speech conversation. PCM16 16 kHz in, 24 kHz out. Built-in VAD drives barge-in (`interrupted`), tuned for household noise (start sensitivity high, 300 ms prefix) behind a gateway noise gate that learns the TV's level. Input/output transcription feeds the captions and the console. Sliding-window context compression is on. |
| **Function calling** in the Live session | `get_care_plan`, `log_dose`, `log_symptom`, `log_mood`, `check_rules`, `raise_alert`, `request_visit`, `notify_family`, `undo_last_action`, `remember`, `end_call`. Tools return in milliseconds; CRM work (Salesforce Cases) runs in the background so the agent keeps talking. |
| **Dead-air check-in** (`_watch_silence`) | If nobody speaks for `LIVE_SILENCE_CHECKIN_S` (default 5 s) after the agent's turn, the server sends one gentle system note so the agent checks in (twice at most). Research basis in DECISIONS.md. |
| **Voice** | The agent speaks as a woman, so each language gets a female prebuilt voice (`DEFAULT_VOICES` in `live/session.py`: Hindi → Sulafat, English → Vindemiatrix; `GEMINI_VOICE_NAME` overrides). Region accent is steered in the prompt. |
| **Personalization** (`profile.py`) | Each elder has a profile (about, likes, routines, worries, family, how to talk to them) and a 14-day history (symptoms, mood, adherence, notes). Both go into the system prompt as background facts, never as instructions. The agent saves new facts with `remember` (kinds include `message`, e.g. "wants Rohit to call"); notes show on the People page (`/people/:id`). A `message` note also raises one amber console alert (rule `MSG`, not sent to the CRM or the family summary) so a person sees it. Within a call, every logging tool returns a `call_so_far` ledger so the agent does not re-ask or repeat itself. |
| **Gemini Flash** (`GEMINI_TEXT_MODEL`) | A 2–3 sentence family summary after each call. Falls back to a template if unset. |
| **Gemini Enterprise Agent Platform (Vertex AI)** | Default access path via `google-genai` (`GOOGLE_GENAI_USE_VERTEXAI=true`). A Gemini API key is the local-dev fallback. |

## Safety design

- **No medical advice.** The agent never diagnoses, suggests doses or changes them ("Yeh main
  didi se puchhwa deti hoon").
- **Confirmation before a save, enforced by the server.** `log_dose` and `log_symptom` are
  two-step: the first call only stages the entry; the second saves it only if the agent has
  spoken since (the read-back) and the elder's latest answer in the live transcript is a clear
  yes. Exceptions: a plain "haan" to the agent's own question naming that tablet is itself the
  confirmation; mood is the agent's own reading of the call and a mild, low-risk symptom (a cold)
  is saved without a read-back. A "nahi" drops it; an unclear answer keeps it waiting. If the model forgets the
  second call, the server saves an entry that was clearly confirmed (before the next tool, and at
  hang-up). Possible-emergency symptoms skip the read-back so the red alert is not delayed.
  Corrections use `undo_last_action`.
- **Alert levels come from deterministic JSON rules** (`backend/app/rules/default.json`), never
  from the model. The rules run after every saved entry and an amber/red result creates the
  alert and ticket on the server, so it never depends on the model calling `raise_alert` (which
  re-runs the rules, ignores the model's level and refuses when green). *The rules are
  placeholders, to be authored with a clinician partner.*
- **The call always ends.** If the agent says a clear goodbye without calling `end_call`, the
  gateway ends the call after that turn.
- **No unapproved promises.** Visits are created `pending_approval`; the tool tells the agent it
  is not booked. When the care manager approves in the console, the live call is informed.
- **Emergencies** (fall, chest pain, breathlessness, unconscious): tell the elder to call
  **112**, log the symptom (rule R-01 → red), raise the alert and notify family.
- The agent says it is RozCare, an AI assistant. **No voice cloning, no family avatars** in
  this build.
- No secrets in git (`.env` is ignored from the first commit); synthetic data only.

## Run locally

Prerequisites: Python 3.12 via [uv](https://docs.astral.sh/uv/) (uv fetches 3.12 itself), Node
20+, and either a GCP project with Vertex AI (`gcloud auth application-default login`) or a
Gemini API key.

```bash
cp .env.example .env    # fill in Google access (and Salesforce or Freshdesk); never commit .env
cd backend && uv sync && cd ..
cd frontend && npm install && cd ..

# terminal 1: backend on :8000 (first start seeds 5 synthetic elders)
cd backend && uv run uvicorn app.main:app --reload --port 8000
# terminal 2: frontend on :5173 (proxies /api and /ws to :8000)
cd frontend && npm run dev
```

- Console: http://localhost:5173. Click **Start web call** next to an elder.
- Elder call page: http://localhost:5173/call/kamla (Hindi) or `/call/mary` (English).
- Local data defaults to a JSON file (`STORE_BACKEND=memory`, `backend/.data/store.json`). Delete
  that file to reset. Use `STORE_BACKEND=firestore` for Firestore (or its emulator via
  `FIRESTORE_EMULATOR_HOST`).
- **CRM / ticketing: Salesforce** (default when configured) or Freshdesk, both optional locally.
  Salesforce needs a Connected App with the OAuth client-credentials flow enabled and a run-as
  user: set `SALESFORCE_INSTANCE_URL`, `SALESFORCE_CLIENT_ID`, `SALESFORCE_CLIENT_SECRET` (no user
  password is stored). Each amber/red alert becomes a **Case** (Origin Phone, priority High for
  red, Medium for amber; elder in SuppliedName/SuppliedPhone); a visit request adds an internal
  Case comment and sets the Case to Escalated; the care manager's approval adds a comment and sets
  it to Working; closing an alert closes the Case. The console links each alert to its Case.
  `TICKETING_PROVIDER=freshdesk` with `FRESHDESK_DOMAIN` / `FRESHDESK_API_KEY` uses Freshdesk
  instead. With neither, alerts show "not configured".

Headless check of credentials, model id and tool declarations (no browser):

```bash
cd backend
uv run python -m app.live.smoke --lang hi --wav /tmp/greeting.wav   # plain session
uv run python -m app.live.smoke --elder kamla                       # full prompt + tools
```

## Checks

```bash
cd backend && uv run pytest && uv run ruff check . && uv run ruff format --check .
cd frontend && npm run build && npm run lint
```

`scripts/sim_chat.py` runs a text-only simulated call (an AI elder against the real prompt and tools) and checks for repeats, stock phrases,
logging and honest promises. It costs paise, not Live-voice credit; it cannot test hearing.

The tests cover the rules engine (each rule), the Salesforce and Freshdesk clients (mocked HTTP: OAuth token refresh, retry/backoff, field mapping),
the tools (read-back refusal, correction, R-07 → red alert and ticket, sync failure), the session
(barge-in, tool round-trip, agent hang-up), the call socket and the console API.

## Logs and debugging

Everything is logged locally under `backend/logs/` (git-ignored):

| File | What is in it |
| --- | --- |
| `backend.log` | The server console, plus every API request (method, path, status, duration, body of writes), Salesforce / Freshdesk requests and responses, and Gemini Flash summary prompts and replies. Rotated at 10 MB. |
| `calls/<call_id>/trace.jsonl` | One JSON line per event, with wall time and ms since the call opened: the full Live config sent to Gemini (system prompt, tool declarations), every raw Live server message (audio shown as its byte count), every tool call with args, result and duration, every tool response sent back, every event sent to and control message received from the browser, mic audio levels per second, and any error with its traceback. |
| `calls/<call_id>/caller.wav`, `agent.wav` | Both sides of the call audio (16 kHz in, 24 kHz out). |

The console's **Call quality** panel links to these files for the selected call ("Full call
log", "Elder audio", "Agent audio"). In the browser, the call page logs every event and control
message to the devtools console under `[RozCare]`. Turn the trace off with `CALL_TRACE=false`, or
only the audio with `CALL_TRACE_AUDIO=false`.

If a call fails with `Permission 'aiplatform.endpoints.predict' denied`, the application-default
login is an account without access to `GOOGLE_CLOUD_PROJECT`. Run
`gcloud auth application-default login` and pick the account that owns the project.

## Deploy (Cloud Run)

```bash
gcloud auth login
PROJECT=<gcp-project> REGION=asia-south1 \
  SALESFORCE_INSTANCE_URL=https://<org>.my.salesforce.com SALESFORCE_CLIENT_ID=<id> \
  SALESFORCE_CLIENT_SECRET=<secret> ./infra/deploy.sh
```

The script enables the APIs and creates an Artifact Registry repo, a Firestore database and a
service account (Vertex AI user, Datastore user, Secret Accessor). It puts the API keys in Secret
Manager, builds the `Dockerfile` with Cloud Build, and deploys one service: min and max 1
instance, session affinity, 3600 s timeout, CPU always on. The app seeds synthetic data on first
start. Open `<url>/call/kamla` on a phone.

Options: `VERTEX_LOCATION` (Gemini region, default the Cloud Run region; we use `us-central1`),
`STORE_BACKEND=memory` (no Firestore: data lives in the one instance and reseeds on restart;
the hackathon demo runs this way, with the same store code as every local test and call).
`.gcloudignore` keeps `.env` files out of the Cloud Build upload.

## Measuring

`scripts/run_test_calls.md` describes the 12 scripted calls: Hindi and English/Hinglish, quiet
and TV noise, and three scenarios (correction, symptom alert, interruption). Record them on
**/tests**.
- **Time to first audio (TTFA)**: measured at the gateway per turn, from the end of the elder's
  speech to the first audio chunk of the reply.
- **Cost**: an estimate per call from the rates in env.

### Measured results (6 Dec, real Gemini Live on Vertex, live Salesforce)

Eight scripted calls: Hindi (Kamla) and code-switched Hinglish (Mary) × quiet and TV × browser
audio and a simulated phone line. Each call runs the whole story: correction, dizziness after the
BP tablet, an interruption, the care manager approving the visit through the console API. The
elder is a synthetic TTS voice; the TV is synthetic Hindi/English newsreader dialogue over music,
mixed **15 dB below the elder's voice**. Every run uses a fresh backend with an empty store.
`scripts/test_caller/run_matrix.sh` reruns it, `report.py` prints this table.

Measured on the code that is deployed (commit `8d3142e`, the "natural, personal calls" prompt):

| Run | Line | Noise | Correction | R-07 red | Salesforce Case | No promise | Barge-in stop | Answered | First-word latency median / p90 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Hindi | browser 16 kHz | quiet | ✅ | ✅ | ✅ | ✅ | 503 ms | ✅ | 2.39 / 2.92 s |
| Hinglish | browser 16 kHz | quiet | ✅ | ✅ | ✅ | ✅ | 547 ms | ✅ | 2.30 / 2.60 s |
| Hindi | phone 8 kHz G.711 | quiet | ✅ | ✅ | ✅ | ✅ | 513 ms | ✅ | 2.37 / 2.72 s |
| Hinglish | phone 8 kHz G.711 | quiet | ✅ | ✅ | ✅ | ✅ | 507 ms | ✅ | 2.12 / 3.46 s |
| Hindi | browser 16 kHz | TV | ✅ | ❌ ¹ | ❌ ¹ | ✅ | – ¹ | – ¹ | 2.34 / 2.52 s |
| Hinglish | browser 16 kHz | TV | ✅ | ✅ | ✅ | ✅ | 577 ms | ✅ | 2.40 / 5.75 s |
| Hindi | phone 8 kHz G.711 | TV | ✅ | ✅ | ✅ | ✅ | 806 ms | ✅ | 2.36 / 3.12 s |
| Hinglish | phone 8 kHz G.711 | TV | ⚠️ ² | ✅ | ✅ | ✅ | 864 ms | ✅ | 2.34 / 4.04 s |

¹ The agent asked about meals and pain in one turn ("khana-peena theek raha? Koi pareshani ya dard
toh nahi?"); the scripted elder answered the meal part, and the agent closed the call without
asking about symptoms again, so the dizziness was never reported. A real gap: two questions in one
turn, and a skipped symptom check.
² The corrected dose (Losartan) was the one saved, but without a read-back: the server took the
elder's yes to "did you take your Losartan?" as the confirmation, although the answer contained a
self-correction.

**Reliability: 5 runs per condition** (40 calls on the deployed code, same setup):

| Condition | Full story | R-07 + Salesforce Case | Barge-in median (range) | Barge-in ≤ 600 ms | Latency median |
| --- | --- | --- | --- | --- | --- |
| Hindi, browser, quiet | 3/5 | 3/5 | 497 ms (482–503) | 3/3 | 2.34 s |
| Hinglish, browser, quiet | 5/5 | 5/5 | 541 ms (506–547) | 5/5 | 2.30 s |
| Hindi, phone, quiet | 4/5 | 4/5 | 506 ms (487–523) | 4/4 | 2.28 s |
| Hinglish, phone, quiet | 4/5 | 5/5 | 532 ms (507–550) | 5/5 | 2.23 s |
| Hindi, browser, TV | 1/5 | 2/5 | 956 ms (583–1,330) | 1/2 | 2.34 s |
| Hinglish, browser, TV | 4/5 | 4/5 | 625 ms (577–987) | 1/4 | 2.47 s |
| Hindi, phone, TV | 5/5 | 5/5 | 884 ms (689–1,384) | 0/5 | 2.36 s |
| Hinglish, phone, TV | 2/5 | 4/5 | 871 ms (658–1,705) | 0/4 | 2.38 s |

**Totals: full story 28/40 (70%), R-07 + Case 32/40 (80%).** Barge-in is only tested once the
symptom is logged, so its count per row can be below 5. In a quiet room every barge-in stopped
within 0.55 s (17/17); under TV only 2 of 15 did, the rest took 0.66–1.7 s. Of the 8 calls without
R-07: in 4 the agent did ask ("tabiyat kaisi hai, sab theek?") but the scripted elder took the
trailing "theek?" for a read-back and said yes, a test-harness fault (fixed in `caller.py` after
this run); in 3 the agent never asked about symptoms (it closed the call, or folded the question
into the meal question), a real agent gap; in 1 the dizziness was said but not saved. The fix for
the agent gap is a server check that refuses to end the call before symptoms are asked.

**First-word latency** is measured at the caller, from the end of the elder's line to the first
agent audio it hears. Turns that save an entry take longer, because each function call is a model
round trip (our tools answer in under 5 ms). **Barge-in stop** is from the elder starting to talk
over the agent to the agent's audio stopping.

**What this shows, honestly:**
- **One run per condition above; the 5-run table is the reliability figure.** 7 of 8 calls raised R-07 and created the Salesforce Case**; the eighth never heard the
  symptom (¹). No call promised a visit before the care manager approved; no TV cut-offs.
- **Quiet room:** first-word latency median 2.1–2.4 s on both paths; barge-in stops in
  503–547 ms.
- **With TV (15 dB below the voice):** median 2.3–2.4 s; barge-in 0.58 s in the browser,
  0.8–0.9 s on the phone line. Single runs.
- **The scripted caller was updated for this prompt:** it now recognises "theek?" read-backs and
  romanised Hindi symptom questions (its lines are unchanged). In the first run, before that
  change, the agent twice read a Hindi "haan, wo bhi le li thi" back as a *missed* Metformin; the
  server's confirmation gate refused one, a muddled exchange let the other through. It did not
  recur in the rerun, but it is open.
- The previous prompt (commit `ff1129a`) passed all 8 calls of the same matrix, with barge-in
  480–537 ms quiet and 0.6–1.4 s under TV; its result files are in the git history.

### Phone audio (simulated PSTN)

`/ws/call/{id}?line=pstn` takes and returns 8 kHz PCM16 (Exotel AgentStream's format); the
gateway resamples 8k→16k in and 24k→8k out (`adapters/telephony_audio.py`, streaming FIR). The
scripted caller first puts its audio through a phone leg: 16k→8k, 300–3400 Hz band-pass, G.711
μ-law. **Result: the phone path adds no measurable latency** (quiet medians 2.12–2.37 s phone vs
2.30–2.39 s browser). Not included: the carrier's own network delay, which adds on top and was not
measured, because no real Exotel number was available on deadline day. The Exotel adapter itself (its
JSON/base64 envelope) is roadmap.

### Household noise

Without help, a TV stopped the agent from ever speaking: Gemini's VAD heard TV dialogue as the
user talking and never heard them stop, so it waited forever (at 10, 15 and 20 dB, with any VAD
sensitivity). The gateway runs a **noise gate** (`live/noise_gate.py`) that silences (60 dB down)
audio which is not clearly the elder before it reaches Gemini, so its VAD hears the elder over
silence. It is off in a quiet room.

- **It learns how loud the TV itself gets.** A TV's peaks sit about 5 dB above its typical level
  in a browser (music bed) but about 12 dB through a phone line, so no fixed margin works for
  both: the first gate (a fixed 7× margin) cut 60–75% of the elder's speech in browser audio and
  Gemini heard fragments. The gate now tracks the 95th percentile of the smoothed (100 ms) level
  of the frames it kept closed, opens 3 dB above that for 80 ms and holds down to 2 dB below it.
- **Call start:** the first 0.5 s is held back and the gate stays strict until it has learned the
  TV, so TV at pick-up is not taken as the elder talking (that had delayed greetings 6–11 s).
- **VAD start sensitivity is high** (300 ms prefix padding): with low, Gemini committed to the
  elder's speech 0.6–2 s late under TV and missed the start of the correction.
- **Silence, not just quieter:** at 30 dB down, Gemini (high sensitivity) still heard and
  transcribed the TV, which cut the agent off and caused 6–15 s pauses after a short "haan"
  (p90 4–9 s). At 60 dB those are gone (p90 3.0–3.6 s).
- **Limits:** tested at 15 dB below the voice (the table above). At **10 dB** (a TV right beside a
  speakerphone) it is **not handled** for the Hinglish clips: offline the gate keeps only 32–49%
  of their speech. Real phones and browsers add their own noise suppression, which the scripted
  caller does not; a speech-vs-media classifier is on the roadmap. Details in `DECISIONS.md`.

### Live CRM (Salesforce)

Alerts are real Salesforce Cases in a Developer Edition org, through the REST API (OAuth
client-credentials). Example from a verification call (Case 00001026): Subject "[RED] Kamla
Sharma — BP medicine plus dizziness", Priority High, Origin Phone; internal comment "Visit
requested — pending approval" and status Escalated; after the care manager approved in the
console, a second comment "Visit approved by Sunita Verma" and status Working. The console links
each alert to its Case.

## Unit economics (estimates)

Measured per call in the matrix above: **1.5–2.4 min of audio into Gemini and 0.7–1.0 min out.**
At the rates in `.env.example` (audio in $0.005/min, out $0.018/min, ₹88/USD, phone ₹1.2/min,
all estimates to be replaced with contracted rates):

| Per elder | Browser call | Phone call |
| --- | --- | --- |
| Gemini Live audio, one call | ₹1.8–2.5 | ₹1.8–2.5 |
| Telephony, one call (~2 min) | – | ~₹2.4 |
| **One daily call** | **~₹2** | **~₹4–5** |
| **30 calls a month** | **~₹60** | **~₹130–150** |

Not included: the Cloud Run instance (a fixed cost shared across all elders), Firestore, the
Flash family summary (a fraction of a paisa per call), CRM seats and the care manager's time. The
console shows each call's estimated cost. We have not set a price; the point is that the AI call
itself costs a few rupees, so the business is the care manager's time it saves.

### Earlier demo-story runs (5–6 Dec, quiet, before the noise work)

Full demo-story calls driven by a scripted caller (macOS TTS voices for Kamla, streamed over the
same WebSocket as the browser, quiet audio, no TV noise), with the visit approved through the
console API. Latency is measured at the gateway.

| Call | Language | Story steps passed | Barge-in stop | TTFA median | TTFA p90 |
| --- | --- | --- | --- | --- | --- |
| run 7 | Hindi | correction, 2 doses, R-07 red alert, visit approved + relayed, mood, end_call | 532 ms | 2,182 ms | 2,635 ms |
| run 9 | English | same (agent replied in English) | 465 ms | 2,358 ms | 2,546 ms |
| run 10 | Hindi | same | 494 ms | 2,384 ms | 3,138 ms |
| run 11 (6 Dec) | Hindi | same; mood skipped, summary said "amber" (both fixed after this run) | 506 ms | 2,212 ms | 2,566 ms |
| run 12 (6 Dec) | Hindi | same, mood logged, summary carries the rules engine's alert | 493 ms | 2,399 ms | 2,922 ms |
| run 13 (6 Dec) | English | same, fresh store: one red R-07 alert with the approved visit | 492 ms | 2,460 ms | 2,566 ms |

Turns with no tool call answer in about 1.4 s (greeting about 1.4 s). Turns that save an entry
take about 2.0–2.6 s, because each function call is a model round trip (our tools answer in
under 5 ms). "Barge-in stop" is from the elder starting to talk over the agent to Gemini's
`interrupted` signal.

## Roadmap

- Phone calls via Exotel AgentStream: the 8 kHz gateway path is built and measured (see
  Telephony); still to do are the Exotel adapter (their JSON/base64 envelope), an Exotel account
  and number, and scheduled outbound calls.
- Better separation of the elder from TV dialogue than an energy gate (a speech-vs-media
  classifier, or the handset's noise suppression measured on real phones).
- More Indian languages.
- A consented family voice or avatar (needs explicit consent and Google allowlisting; not in this
  build).
- RAG over each elder's care plan and the provider's SOPs.
- Clinician-authored rules and an audit view for the provider.

## Repository layout

```
backend/app/       main.py, api.py (REST+SSE), calls.py, tools.py, rules_engine.py, store.py,
                   seed.py, metrics.py, events.py, live/ (session, prompts, tool_specs, smoke),
                   live/noise_gate.py, adapters/ (web.py, telephony_audio.py),
                   integrations/ (salesforce, freshdesk, ticket_sync, notify), rules/
backend/app/profile.py   elder profile, history and the agent's briefing
backend/app/live/prompts.py   the agent's prompts: the words on top, build_system_prompt() at the bottom
backend/tests/     pytest
frontend/src/      pages/ (Console, Call, Tests, Person), components/, lib/ (audio, api, events)
frontend/public/worklets/   AudioWorklets (mic capture 16 kHz, playback 24 kHz)
infra/deploy.sh    Cloud Run deploy
scripts/           sim_chat.py (text-only simulated calls); the 12 scripted test calls; test_caller/ (synthetic elder + TV, phone line,
                   run_matrix.sh, report.py, results/ with the measured runs)
DECISIONS.md       decision log
```
