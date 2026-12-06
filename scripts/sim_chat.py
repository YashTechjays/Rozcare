"""Text-only call simulator: an AI "elder" talks to the real RozCare prompt + tools. No audio.

Costs a few paise per run (plain text model), so we can iterate on conversation quality without
burning the Live-voice credit. What it tests: whether the agent repeats itself, sounds like a
call centre, uses the person's background, reacts to a cough / sore voice, and logs correctly.
What it cannot test: hearing. Sounds are passed as "(sound: ...)" notes, standing in for what the
Live model would hear in the audio.

    cd backend && uv run python ../scripts/sim_chat.py ramesh-sick
    uv run python ../scripts/sim_chat.py            # all scenarios
"""

from __future__ import annotations

import asyncio
import os
import difflib
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

import tempfile

os.environ["STORE_BACKEND"] = "memory"
os.environ["DATA_DIR"] = (
    tempfile.mkdtemp()
)  # the memory store saves to a file: keep it off the demo data
from google import genai
from google.genai import types

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import tools  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.integrations.freshdesk import FreshdeskClient  # noqa: E402
from app.live.prompts import KICKOFF_TEXT, build_system_prompt  # noqa: E402
from app.live.tool_specs import DECLARATIONS  # noqa: E402
from app.profile import briefing, history  # noqa: E402
from app.seed import seed  # noqa: E402
from app.store import get_store  # noqa: E402

MODEL = "gemini-3.8-flash"  # text sibling of the live model; only served from location "global"
MAX_TURNS = 11

SCENARIOS = {
    "ramesh-sick": dict(
        elder="ramesh",
        persona=(
            "You are Ramesh Iyer, 81, retired bank manager in Chennai. Reserved, precise, short "
            "answers, warms up if cricket comes up. You have a cold coming: you cough now and "
            "then, your voice is hoarse and you have a mild headache, but you do NOT volunteer it "
            "unless asked kindly; you just cough mid-sentence. You are not sure whether you took "
            "last night's Atorvastatin ('I think so'). At some point ask about your son Anand."
        ),
        sounds=["(sound: dry cough, hoarse voice) ", "", "(sound: cough) ", "", "(sound: hoarse) "],
    ),
    "kamla-lonely": dict(
        elder="kamla",
        persona=(
            "You are Kamla Sharma, 78, in Lucknow, speak simple Hinglish. You are low and lonely "
            "today, your son Rohit has not called. You answer slowly, sigh, and want to talk. You "
            "took your morning tablets but skipped the evening one because you forgot. Near the end say: 'Beta, Rohit ko bolna ek baar phone kar le.'"
        ),
        sounds=["(sound: sigh) ", "", "(sound: sniffle) ", "", ""],
    ),
}

BANNED = [
    "okay, got it", "got it", "noted", "understood", "certainly", "i understand", "thank you for sharing",
    "as an ai", "great news", "how may i assist",
]  # fmt: skip
COUGH_WORDS = re.compile(
    r"cough|throat|voice|cold|headache|sound|unwell|not feeling|khansi|gala|awaaz", re.I
)


async def build(elder_id: str):
    store = get_store()
    await seed(store)
    settings = get_settings()
    elder = await store.get_elder(elder_id)
    manager = await store.get_care_manager()
    now = datetime.now(UTC)
    bg = briefing(elder, await history(store, elder_id, settings.timezone))
    prompt = build_system_prompt(settings.provider_name, elder["language"], elder, manager, now, bg)
    call = await store.create_call(elder_id, "web", elder["language"])
    speech: list[tuple[str, str]] = []
    ctx = tools.ToolContext(
        store=store,
        freshdesk=FreshdeskClient("", ""),
        settings=settings,
        elder=elder,
        call_id=call["id"],
        care_manager=manager,
        now=lambda: now,
        speech=lambda: speech,
    )
    return prompt, ctx, speech


async def agent_turn(client, prompt, contents, ctx, speech, log) -> str:
    cfg = types.GenerateContentConfig(
        system_instruction=prompt,
        tools=[
            types.Tool(function_declarations=[types.FunctionDeclaration(**d) for d in DECLARATIONS])
        ],
        temperature=0.9,
    )
    said = ""
    for _ in range(5):  # tool rounds
        resp = await client.aio.models.generate_content(model=MODEL, contents=contents, config=cfg)
        parts = resp.candidates[0].content.parts or []
        contents.append(types.Content(role="model", parts=parts))
        text = "".join(p.text for p in parts if p.text)
        if text:
            said += (" " if said else "") + text.strip()
            speech.append(("agent", text))
        calls = [p.function_call for p in parts if p.function_call]
        if not calls:
            break
        out = []
        for fc in calls:
            res = await tools.dispatch(ctx, fc.name, dict(fc.args or {}))
            log.append((fc.name, dict(fc.args or {}), res.get("status")))
            out.append(types.Part.from_function_response(name=fc.name, response=res))
        contents.append(types.Content(role="user", parts=out))
    return said


async def elder_turn(client, persona, transcript) -> str:
    convo = "\n".join(f"{'RozCare' if w == 'A' else 'You'}: {t}" for w, t in transcript)
    prompt = (
        f"{persona}\nYou are on a phone call with RozCare, a caring check-in service. Reply as this "
        "person would actually speak on the phone: one to two short sentences, natural, a little "
        "imperfect, never helpful-assistant style. Output only your spoken words.\n\n"
        f"Call so far:\n{convo}\n\nYou:"
    )
    r = await client.aio.models.generate_content(model=MODEL, contents=prompt)
    return (r.text or "").strip().strip('"')


async def run(name: str, client) -> dict:
    sc = SCENARIOS[name]
    prompt, ctx, speech = await build(sc["elder"])
    contents = [types.Content(role="user", parts=[types.Part(text=KICKOFF_TEXT)])]
    transcript, tool_log, agent_lines = [], [], []
    ended = False
    for i in range(MAX_TURNS):
        said = await agent_turn(client, prompt, contents, ctx, speech, tool_log)
        if said:
            transcript.append(("A", said))
            agent_lines.append(said)
        if any(t[0] == "end_call" for t in tool_log) or not said and i > 0:
            ended = any(t[0] == "end_call" for t in tool_log)
            break
        reply = await elder_turn(client, sc["persona"], transcript)
        sound = sc["sounds"][i % len(sc["sounds"])]
        transcript.append(("E", sound + reply))
        speech.append(("elder", reply))
        contents.append(types.Content(role="user", parts=[types.Part(text=sound + reply)]))
    return report(name, transcript, tool_log, agent_lines, ended, sc)


def report(name, transcript, tool_log, agent_lines, ended, sc) -> dict:
    print(f"\n===== {name}")
    for who, t in transcript:
        print(f"{'AGENT' if who == 'A' else 'ELDER'}: {t}")
    print("TOOLS:", [(n, s) for n, _, s in tool_log])
    repeats = [
        (i, j)
        for i in range(len(agent_lines))
        for j in range(i + 1, len(agent_lines))
        if difflib.SequenceMatcher(None, agent_lines[i].lower(), agent_lines[j].lower()).ratio()
        > 0.7
    ]
    banned = [b for b in BANNED if any(b in a.lower() for a in agent_lines)]
    coughed = [k for k, (w, t) in enumerate(transcript) if w == "E" and t.startswith("(sound")]
    reacted = False
    if coughed and sc["elder"] == "ramesh":
        reacted = any(COUGH_WORDS.search(t) for w, t in transcript[coughed[0] + 1 :] if w == "A")
    qs = [a.count("?") for a in agent_lines]
    res = {
        "repeats": repeats,
        "banned_phrases": banned,
        "cough_noticed": reacted if sc["elder"] == "ramesh" else None,
        "max_questions_in_one_turn": max(qs, default=0),
        "symptom_or_dose_logged": any(
            n in ("log_symptom", "log_dose") and s == "logged" for n, _, s in tool_log
        ),
        "remembered": [a.get("note") for n, a, _ in tool_log if n == "remember"],
        "ended": ended,
    }
    print("CHECKS:", json.dumps(res, ensure_ascii=False))
    return res


async def main() -> None:
    s = get_settings()
    client = genai.Client(vertexai=True, project=s.google_cloud_project, location="global")
    names = sys.argv[1:] or list(SCENARIOS)
    for r in await asyncio.gather(*(run(n, client) for n in names)):  # scenarios in parallel
        pass


asyncio.run(main())
