# RozCare

Children move to other cities for work; parents often stay back alone. **RozCare is a Gemini Live
voice agent that calls elders every day in Hindi or English (and Hinglish).** It checks medicines,
meals, mood and symptoms, **reads every entry back before saving**, runs clinician-style rules on
what it heard, and turns that into real actions: care-log entries, a **Freshdesk ticket**, a
visit request that a **care manager approves**, and a summary for the family.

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
                                          Firestore (or local JSON)  Freshdesk API v2
                                                      │
Care console (React) ◀── REST + SSE /api/events ──────┘
```

- `backend/app/live/session.py`: `CallSession` owns the Live connection, the audio pumps both
  ways, tool dispatch, the transcript and latency timing. It is transport-agnostic; the browser
  adapter is `adapters/web.py`.
- `backend/app/calls.py`: call lifecycle. It builds the elder's prompt, wires the tools, persists
  transcript, latency and cost, and runs the family summary.
- `backend/app/tools.py`: the 10 tools, plus `rules_engine.py` and `integrations/` (Freshdesk,
  family notifications).
- `frontend/`: React + Vite + TS + Tailwind. `/` is the care console, `/call/:elderId` the elder
  call page, `/tests` the scripted-test results.
- Cloud: a single Cloud Run service serves the API, WebSockets, SSE and the built frontend.

## How Gemini is used

| Where | What |
| --- | --- |
| **Gemini Live API, native audio** (`GEMINI_LIVE_MODEL`, default `gemini-3.8-live`) | Speech-to-speech conversation. PCM16 16 kHz in, 24 kHz out. Built-in VAD drives barge-in (`interrupted`). Input/output transcription feeds the captions and the console. Sliding-window context compression is on. |
| **Function calling** in the Live session | `get_care_plan`, `log_dose`, `log_symptom`, `log_mood`, `check_rules`, `raise_alert`, `request_visit`, `notify_family`, `undo_last_action`, `end_call`. Tools return in milliseconds; Freshdesk work runs in the background so the agent keeps talking. |
| **Gemini Flash** (`GEMINI_TEXT_MODEL`) | A 2–3 sentence family summary after each call. Falls back to a template if unset. |
| **Gemini Enterprise Agent Platform (Vertex AI)** | Default access path via `google-genai` (`GOOGLE_GENAI_USE_VERTEXAI=true`). A Gemini API key is the local-dev fallback. |

## Safety design

- **No medical advice.** The agent never diagnoses, suggests doses or changes them ("Yeh main
  didi se puchhwa deti hoon").
- **Read-back before every write, enforced by the server.** `log_dose`, `log_symptom` and
  `log_mood` are two-step: the first call only stages the entry; the second saves it only if the
  agent has spoken since (the read-back) and the elder's latest answer in the live transcript is
  a clear yes. A "nahi" drops it; an unclear answer keeps it waiting. If the model forgets the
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
cp .env.example .env    # fill in Google access (and Freshdesk); never commit .env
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
- Freshdesk is optional locally. Without `FRESHDESK_DOMAIN` and `FRESHDESK_API_KEY`, alerts show
  "Freshdesk not configured".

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

The tests cover the rules engine (each rule), the Freshdesk client (mocked HTTP, retry/backoff),
the tools (read-back refusal, correction, R-07 → red alert and ticket, sync failure), the session
(barge-in, tool round-trip, agent hang-up), the call socket and the console API.

## Logs and debugging

Everything is logged locally under `backend/logs/` (git-ignored):

| File | What is in it |
| --- | --- |
| `backend.log` | The server console, plus every API request (method, path, status, duration, body of writes), Freshdesk requests and responses, and Gemini Flash summary prompts and replies. Rotated at 10 MB. |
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
PROJECT=<gcp-project> REGION=asia-south1 FRESHDESK_DOMAIN=<you>.freshdesk.com \
  FRESHDESK_API_KEY=<key> ./infra/deploy.sh
```

The script enables the APIs and creates an Artifact Registry repo, a Firestore database and a
service account (Vertex AI user, Datastore user, Secret Accessor). It puts the API keys in Secret
Manager, builds the `Dockerfile` with Cloud Build, and deploys one service: min and max 1
instance, session affinity, 3600 s timeout, CPU always on. The app seeds synthetic data on first
start. Open `<url>/call/kamla` on a phone.

## Measuring

`scripts/run_test_calls.md` describes the 12 scripted calls: Hindi and English/Hinglish, quiet
and TV noise, and three scenarios (correction, symptom alert, interruption). Record them on
**/tests**.
- **Time to first audio (TTFA)**: measured at the gateway per turn, from the end of the elder's
  speech to the first audio chunk of the reply.
- **Cost**: an estimate per call from the rates in env.

### Measured results

| Condition | Calls | Pass | TTFA median | TTFA p90 | Tickets |
| --- | --- | --- | --- | --- | --- |
| Hindi · quiet | 3 | _tbd_ | _tbd_ | _tbd_ | _tbd_ |
| Hindi · TV noise | 3 | _tbd_ | _tbd_ | _tbd_ | _tbd_ |
| English/Hinglish · quiet | 3 | _tbd_ | _tbd_ | _tbd_ | _tbd_ |
| English/Hinglish · TV noise | 3 | _tbd_ | _tbd_ | _tbd_ | _tbd_ |

_Filled in from the /tests page after the scripted runs._

### Automated live calls (5–6 Dec, real Gemini on Vertex, synthetic voice)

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

- Phone calls at scale via Exotel AgentStream (8 kHz telephony, resampled), with scheduled
  outbound calls.
- More Indian languages.
- A consented family voice or avatar (needs explicit consent and Google allowlisting; not in this
  build).
- RAG over each elder's care plan and the provider's SOPs.
- Clinician-authored rules and an audit view for the provider.

## Repository layout

```
backend/app/       main.py, api.py (REST+SSE), calls.py, tools.py, rules_engine.py, store.py,
                   seed.py, metrics.py, events.py, live/ (session, prompts, tool_specs, smoke),
                   adapters/web.py, integrations/ (freshdesk, ticket_sync, notify), rules/
backend/tests/     pytest
frontend/src/      pages/ (Console, Call, Tests), components/, lib/ (audio, api, events)
frontend/public/worklets/   AudioWorklets (mic capture 16 kHz, playback 24 kHz)
infra/deploy.sh    Cloud Run deploy
scripts/           the 12 scripted test calls
CLAUDE.md          build brief · DECISIONS.md decision log
```
