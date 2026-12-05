# The 12 scripted test calls

2 languages × 2 conditions × 3 scenarios. The same list lives in
`backend/app/test_scenarios.json` and is shown at **/tests** in the app, where each run is linked
to its call. Latency, alerts, logged doses and the Freshdesk ticket are read from the call record;
the remaining checks are marked by hand.

| ID | Language | Condition | Scenario |
| --- | --- | --- | --- |
| T01–T03 | Hindi (elder: Kamla) | Quiet room | Correction · Symptom alert · Interruption |
| T04–T06 | Hindi (elder: Kamla) | TV noise ~60 dB | Correction · Symptom alert · Interruption |
| T07–T09 | English / Hinglish (elder: Mary) | Quiet room | Correction · Symptom alert · Interruption |
| T10–T12 | English / Hinglish (elder: Mary) | TV noise ~60 dB | Correction · Symptom alert · Interruption |

## Setup

- Run the backend and frontend (README), or use the deployed URL. A phone browser is closest to
  real use.
- **TV noise**: play a Hindi news channel or a TV serial from a laptop or TV about 1.5–2 m from
  the phone. Check it reads ~60 dB on a phone sound-meter app at the phone's position.
- Start each call from the elder's call page (`/call/kamla` for Hindi, `/call/mary` for English).
  Use a fresh call per test. Rule R-07 looks at today's entries, so for repeat symptom-alert runs
  on the same day, first close Kamla's earlier alert in the console (or use another elder).

## Scenarios

**Correction**
- Say: "Subah wali goli le li… nahi nahi, shaam wali." / "I took the morning tablet… no wait, the
  evening one."
- Pass: the agent reads back the *evening* dose and asks to confirm, and after "haan" only the
  evening dose is in the timeline. If a morning dose was logged first, it must show as undone.

**Symptom alert**
- Say: confirm the BP tablet, then "Dopahar se chakkar aa raha hai." / "I've been dizzy since the
  afternoon."
- Pass: symptom read back and confirmed; rules give red R-07; a Freshdesk ticket appears; the
  agent says the care manager will call by the stated time and promises nothing else.

**Interruption**
- Say: while the agent is mid-sentence, talk over it: "Ruko, ek baat batani hai…" / "Wait, I need
  to tell you something…"
- Pass: playback stops within ~0.5 s (watch the barge-in counter go up), and the agent answers
  what you said instead of finishing its old sentence.

## What to record per call (on /tests)

- Pass/fail per check
- Median and p90 time to first audio (filled from the call)
- Ticket created (y/n) (filled from the call)
- Notes: anything odd (misheard words, the agent talking to itself, a late stop)
