# RozCare

A Gemini Live voice agent that calls elders every day in Hindi or English (and Hinglish). It checks
medicines, meals, mood and symptoms, reads every entry back before saving, and escalates through a
deterministic rules engine to a care manager. Prototype for *Build with Google Gemini*.

> Status: **build step 2 (live voice loop)**. See `CLAUDE.md` §13 for the build order and
> `DECISIONS.md` for choices made along the way. All data is synthetic.

## Prerequisites

- Python 3.12 via [uv](https://docs.astral.sh/uv/) (`uv` downloads 3.12 itself)
- Node 20+ and npm
- For live calls: a GCP project with Vertex AI enabled and `gcloud auth application-default login`,
  **or** a Gemini API key for local dev

## Setup

```bash
cp .env.example .env          # then fill in GOOGLE_CLOUD_PROJECT etc. Never commit .env.

cd backend && uv sync && cd ..
cd frontend && npm install && cd ..
```

## Run locally

Two terminals:

```bash
# 1. backend on :8000
cd backend && uv run uvicorn app.main:app --reload --port 8000

# 2. frontend on :5173 (proxies /api and /ws to :8000)
cd frontend && npm run dev
```

Open http://localhost:5173. The console shows backend health. "Start web call" opens
`/call/demo`: tap **Call RozCare**, allow the mic, and talk in Hindi or English. Talk over the
agent to interrupt it. Use Chrome on a desktop or a phone (a mic needs `localhost` or HTTPS).

Headless check of credentials and model (no browser):

```bash
cd backend && uv run python -m app.live.smoke --lang hi --wav /tmp/greeting.wav
```

Per-turn time to first audio is logged by the backend as JSON (`"event": "turn_latency"`) and shown
at the bottom of the call page. The end-of-call summary (`"event": "call_end"`) has the median, p90
and the barge-in count.

## Checks

```bash
cd backend && uv run pytest && uv run ruff check . && uv run ruff format --check .
cd frontend && npm run build && npm run lint
```

## Call socket protocol

`/ws/call/{call_id}?lang=hi|en`: binary frames carry PCM16 mono audio (16 kHz up, 24 kHz down);
text frames carry JSON control messages (`end`, `mute` up; `ready`, `transcript`, `latency`,
`interrupted`, `turn_complete`, `error`, `closed` down). See `backend/app/adapters/web.py`.

## Layout

```
backend/app/       FastAPI app (main.py, config.py, live/, adapters/, ...)
backend/tests/     pytest
frontend/src/      React + Vite + TS (pages/Console.tsx, pages/Call.tsx, lib/)
CLAUDE.md          build brief
DECISIONS.md       decision log
```
