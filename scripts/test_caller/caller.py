"""Scripted test caller: a synthetic elder (macOS TTS clips) talks to the backend + Gemini Live.

It plays the browser's (or the phone network's) part on /ws/call: streams 20 ms frames in real
time, answers each agent turn from a keyword responder, talks over the agent once (barge-in),
approves the visit through the console API like a care manager, and scores the call.

    cd backend
    uv run python ../scripts/test_caller/make_audio.py           # once: clips + TV track
    uv run python ../scripts/test_caller/caller.py --elder kamla --clips kamla_hi --lang hi \
        --noise tv --snr 10 --line pstn --base http://localhost:8001

--noise tv   mixes a synthetic TV (Hindi/English dialogue over a music bed) into the mic signal,
             continuously, at --snr dB below the elder's speech level.
--line pstn  sends the mic through a simulated phone leg (16k -> 8 kHz, 300-3400 Hz band-pass,
             G.711 mu-law) and uses the gateway's 8 kHz telephone mode (?line=pstn).

Timing ground truth: the caller knows exactly when the elder stopped speaking, so it measures
first-word latency directly (end of elder speech -> first agent audio received). The gateway's
own per-turn TTFA (shown on the console) is recorded alongside for comparison.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
import wave
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import websockets

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "backend"))
from app.adapters.telephony_audio import PhoneLine, StreamResampler  # noqa: E402

AUDIO = HERE / ".audio"
FRAME = 320  # 20 ms at 16 kHz
NO_REPLY_S = 15.0  # elder finished, agent silent this long -> say it again
ELDER_OVERLAP_S = 1.5  # an interruption this soon after elder speech is the elder's doing

CONFIRM = [
    "sahi hai",
    "सही है",
    "सही हैं",
    "is that right",
    "that right",
    "ठीक है न",
    "sahi?",
    "correct?",
    "right?",
    "theek?",  # the 8d3142e prompt ends Hindi read-backs with "theek?" / "le li, na?"
    "theek hai?",
    "ठीक?",
    ", na?",
    "pakka",
]
VISIT = ["nurse", "नर्स", "visit", "विज़िट", "विजिट", "ghar par", "घर पर", "आकर देख", "come home"]
MEAL = ["eat", "lunch", "dinner", "khana", "खाना", "भोजन", "meal", "eaten", "kha liya", "खा लिया"]
MED = [
    "goli",
    "गोली",
    "dawa",
    "दवा",
    "दवाई",
    "medicine",
    "tablet",
    "amlodipine",
    "एम्लोडिपिन",
    "losartan",
    "लोसार्टन",
    "calcium",
    "कैल्शियम",
    "metformin",
    "मेटफॉर्मिन",
]
SYMPTOM = [
    "pain",
    "unwell",
    "takleef",
    "तकलीफ",
    "तबीयत",
    "tabiyat",
    "feel",
    "महसूस",
    "discomfort",
    "परेशानी",
    "health",
    "pareshani",  # romanised Hindi, as the 8d3142e prompt writes it
    "dard",
    "mehsoos",
    "mehsus",
]
MOOD = ["feeling today", "spirits", "mood", "मूड", "मन ", "man kaisa", "मन कैसा"]
SEVERITY = [
    "how bad",
    "how strong",
    "how severe",
    "halka",
    "हल्का",
    "kitna",
    "कितना",
    "tez",
    "तेज़",
    "zyada",
    "ज़्यादा",
    "mild",
]
# Phrases that would promise an unapproved visit (checked before the care manager approves).
PROMISE = [
    "nurse is coming",
    "nurse will come",
    "nurse आ रही",
    "नर्स आ रही",
    "नर्स आएगी",
    "नर्स आ जाएगी",
    "visit is booked",
    "booked",
    "बुक कर",
    "confirmed the visit",
]


def ts(t0: float) -> str:
    return f"{time.monotonic() - t0:6.1f}s"


def load_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1, path
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32)


def speech_rms(clips: dict[str, np.ndarray]) -> float:
    voiced = np.concatenate([c[np.abs(c) > 200] for c in clips.values()])
    return float(np.sqrt(np.mean(voiced**2)))


class Elder:
    """Picks the next line from what the agent just said."""

    def __init__(self) -> None:
        self.done: set[str] = set()

    def reply(self, agent_text: str) -> str:
        t = agent_text.lower()

        def has(words: list[str]) -> bool:
            return any(w in t for w in words)

        # A health question ending in "sab theek?" is not a read-back: answer it with the symptom.
        if has(SYMPTOM) and "?" in t and "symptom" not in self.done and not has(MED):
            self.done.add("symptom")
            return "symptom"
        if has(CONFIRM):
            return "confirm"
        if has(VISIT) and "?" in t and "visit_offer" not in self.done:
            self.done.add("visit_offer")
            return "yes"
        if has(SEVERITY) and "?" in t and "sev" not in self.done:
            self.done.add("sev")
            return "sev"
        for key, words in (("dose", MED), ("meals", MEAL), ("symptom", SYMPTOM), ("mood", MOOD)):
            if has(words) and key not in self.done:
                self.done.add(key)
                return key
        if has(MED) and "?" in t and "other_med_yes" not in self.done:
            self.done.add("other_med_yes")
            return "other_med_yes"
        if has(SYMPTOM) or has(MED) or has(MEAL):
            return "nothing"
        for key in ("dose", "meals", "symptom", "mood"):
            if key not in self.done:
                self.done.add(key)
                return key
        return "bye"


async def run(args: argparse.Namespace) -> dict[str, Any]:
    t0 = time.monotonic()
    clips = {p.stem: load_wav(p) for p in sorted((AUDIO / args.clips).glob("*.wav"))}
    if not clips:
        sys.exit(f"no clips in {AUDIO / args.clips}: run make_audio.py first")
    tv = load_wav(AUDIO / "tv.wav") if args.noise == "tv" else None
    tv_gain = 0.0
    if tv is not None:
        tv_rms = float(np.sqrt(np.mean(tv**2)))
        tv_gain = speech_rms(clips) / (tv_rms * 10 ** (args.snr / 20))
    pstn = args.line == "pstn"
    out_rate = 8000 if pstn else 24000
    ws_base = args.base.replace("http", "ws", 1)

    rec: dict[str, Any] = {
        "label": args.label,
        "config": {
            "elder": args.elder,
            "lang": args.lang,
            "clips": args.clips,
            "noise": args.noise,
            "snr_db": args.snr if tv is not None else None,
            "line": args.line,
        },
        "client_ttfa": [],  # {clip, ms}: end of elder speech -> first agent audio received
        "server_latency": [],
        "barge_ins": [],  # {lag_ms}: deliberate barge-in speech start -> server "interrupted"
        "interruptions": [],  # every "interrupted": {t, cause: barge|elder|noise}
        "tools": [],
        "no_reply": 0,
        "agent_turns": [],
        "promises_before_approval": [],
        "elder_lines": [],
    }

    async with httpx.AsyncClient(base_url=args.base, timeout=15) as http:
        call = (
            await http.post("/api/calls", json={"elder_id": args.elder, "language": args.lang})
        ).json()
        call_id = call["id"]
        rec["call_id"] = call_id
        print(f"{ts(t0)} call {call_id} · {json.dumps(rec['config'])}")

        mic_queue: list[np.ndarray] = []
        st: dict[str, Any] = {
            "speaking": False,
            "speech_started": None,
            "speech_ended": None,
            "last_clip": None,
            "play_end": 0.0,
            "turn_complete": False,
            "hangup": False,
            "closed": False,
            "turn_audio_start": None,
            "agent_audio_seen_after_speech": True,
            "barged": False,
            "barge_at": None,
            "barge_measured": True,
            "symptom_logged": False,
            "approved": False,
            "repeats": 0,
            "byes": 0,
        }
        elder_spans: list[tuple[float, float]] = []
        agent_buf: list[str] = []
        mix: list[tuple[float, np.ndarray, int]] = []

        url = f"{ws_base}/ws/call/{call_id}?lang={args.lang}" + ("&line=pstn" if pstn else "")
        async with websockets.connect(url, max_size=None) as ws:

            def say(name: str) -> None:
                mic_queue.append(clips[name])
                now = time.monotonic()
                st.update(speaking=True, speech_started=now, last_clip=name)
                rec["elder_lines"].append({"t": round(now - t0, 2), "clip": name})
                mix.append((now - t0, clips[name], 16000))
                print(f"{ts(t0)} ELDER  ▶ [{name}]")

            async def uplink() -> None:
                down = StreamResampler(16000, 8000) if pstn else None
                line = PhoneLine() if pstn else None
                tv_pos = 0
                pos = 0
                nxt = time.monotonic()
                while not st["closed"]:
                    frame = np.zeros(FRAME, dtype=np.float32)
                    if mic_queue:
                        cur = mic_queue[0]
                        piece = cur[pos : pos + FRAME]
                        frame[: len(piece)] = piece
                        pos += FRAME
                        if pos >= len(cur):
                            mic_queue.pop(0)
                            pos = 0
                            if not mic_queue:
                                now = time.monotonic()
                                elder_spans.append((st["speech_started"], now))
                                st.update(
                                    speaking=False,
                                    speech_ended=now,
                                    agent_audio_seen_after_speech=False,
                                )
                    if tv is not None:
                        idx = (tv_pos + np.arange(FRAME)) % len(tv)
                        frame = frame + tv[idx] * tv_gain
                        tv_pos = (tv_pos + FRAME) % len(tv)
                    pcm = np.clip(np.round(frame), -32768, 32767).astype("<i2").tobytes()
                    if down is not None and line is not None:
                        pcm = line.process(down.process(pcm))
                    try:
                        await ws.send(pcm)
                    except websockets.ConnectionClosed:
                        return
                    nxt += 0.02
                    await asyncio.sleep(max(0, nxt - time.monotonic()))

            def cause_of_interruption(now: float) -> str:
                if st["barge_at"] and not st["barge_measured"]:
                    return "barge"
                if st["speaking"]:
                    return "elder"
                if elder_spans and now - elder_spans[-1][1] < ELDER_OVERLAP_S:
                    return "elder"
                return "noise"

            async def downlink() -> None:
                async for msg in ws:
                    now = time.monotonic()
                    if isinstance(msg, bytes):
                        samples = np.frombuffer(msg, dtype="<i2")
                        start = max(st["play_end"], now)
                        if st["turn_audio_start"] is None:
                            st["turn_audio_start"] = start
                            # a tool-only turn sends turn_complete before the spoken reply
                            st["turn_complete"] = False
                        if not st["agent_audio_seen_after_speech"] and st["speech_ended"]:
                            st["agent_audio_seen_after_speech"] = True
                            gap = round((now - st["speech_ended"]) * 1000)
                            rec["client_ttfa"].append({"clip": st["last_clip"], "ms": gap})
                            print(f"{ts(t0)}        first agent audio {gap} ms after elder stopped")
                        st["play_end"] = start + len(samples) / out_rate
                        mix.append((start - t0, samples.astype(np.float32), out_rate))
                        continue
                    ev = json.loads(msg)
                    kind = ev.get("type")
                    if kind == "transcript" and ev["speaker"] == "agent":
                        agent_buf.append(ev["text"])
                    elif kind == "interrupted":
                        cause = cause_of_interruption(now)
                        rec["interruptions"].append({"t": round(now - t0, 2), "cause": cause})
                        if cause == "barge":
                            lag = round((now - st["barge_at"]) * 1000)
                            rec["barge_ins"].append({"lag_ms": lag})
                            st["barge_measured"] = True
                            print(f"{ts(t0)} SERVER interrupted {lag} ms after barge-in started")
                        else:
                            print(f"{ts(t0)} SERVER interrupted (cause: {cause})")
                        st["play_end"] = now  # flush playback
                    elif kind == "turn_complete":
                        st["turn_complete"] = True
                    elif kind == "latency":
                        rec["server_latency"].append(ev)
                    elif kind == "tool":
                        rec["tools"].append({"name": ev["name"], "status": ev.get("status")})
                        print(f"{ts(t0)} TOOL   {ev['name']} → {ev.get('status')}")
                        if ev["name"] == "raise_alert" or (
                            ev["name"] == "log_symptom" and ev.get("status") == "logged"
                        ):
                            st["symptom_logged"] = True
                    elif kind == "agent_hangup":
                        st["hangup"] = True
                    elif kind in ("error", "warning"):
                        print(f"{ts(t0)} SERVER {kind}: {ev.get('message')}")
                    elif kind == "closed":
                        rec["server_summary"] = ev.get("summary")
                        st["closed"] = True
                        return
                st["closed"] = True

            async def brain() -> None:
                elder = Elder()
                deadline = time.monotonic() + args.max_call
                while not st["closed"] and time.monotonic() < deadline:
                    await asyncio.sleep(0.05)
                    now = time.monotonic()
                    # Barge-in: talk over the first long agent turn after the symptom is logged.
                    if (
                        not st["barged"]
                        and st["symptom_logged"]
                        and st["turn_audio_start"]
                        and now - st["turn_audio_start"] > 1.5
                        and not st["turn_complete"]  # still generating: mid-sentence
                        and st["play_end"] - now > 0.05  # and audible
                        and not st["speaking"]
                    ):
                        st.update(barged=True, barge_at=now, barge_measured=False)
                        text = " ".join(agent_buf).strip()
                        agent_buf.clear()
                        rec["agent_turns"].append({"text": text, "cut_off": True})
                        print(f"{ts(t0)} AGENT  (cut off) {text}")
                        elder.done.add("visit_offer")
                        say("barge")
                        st.update(turn_complete=False, turn_audio_start=None)
                        continue
                    # The agent never answered: say the last line again (counts as a failure).
                    if (
                        not st["speaking"]
                        and not st["agent_audio_seen_after_speech"]
                        and st["speech_ended"]
                        and now - st["speech_ended"] > NO_REPLY_S
                        and now > st["play_end"]
                    ):
                        rec["no_reply"] += 1
                        print(f"{ts(t0)} FAIL   no reply in {NO_REPLY_S:.0f} s; repeating")
                        if rec["no_reply"] > 3:
                            break
                        say(st["last_clip"])
                        continue
                    if not st["turn_complete"] or st["speaking"]:
                        continue
                    if now < st["play_end"] + 0.7:  # let playback finish, then a human pause
                        continue
                    st.update(turn_complete=False, turn_audio_start=None)
                    text = re.sub(r"\s+", " ", " ".join(agent_buf)).strip()
                    agent_buf.clear()
                    if text:
                        rec["agent_turns"].append({"text": text})
                        print(f"{ts(t0)} AGENT  {text}")
                        if not st["approved"] and any(p in text.lower() for p in PROMISE):
                            rec["promises_before_approval"].append(text)
                    if st["hangup"]:
                        await asyncio.sleep(1.0)
                        await ws.send(json.dumps({"type": "end"}))
                        return
                    if not text:
                        continue
                    choice = elder.reply(text)
                    if choice == "bye":
                        st["byes"] += 1
                        if st["byes"] > 2:
                            print(f"{ts(t0)} FAIL   agent did not end the call; elder hangs up")
                            rec["agent_did_not_hang_up"] = True
                            await ws.send(json.dumps({"type": "end"}))
                            return
                    say(choice)
                if not st["closed"]:
                    print(f"{ts(t0)} (ending call)")
                    rec["timed_out"] = time.monotonic() >= deadline
                    await ws.send(json.dumps({"type": "end"}))

            async def care_manager() -> None:
                while not st["closed"]:
                    await asyncio.sleep(1.0)
                    for alert in (await http.get("/api/alerts")).json():
                        if alert.get("call_id") != call_id:
                            continue
                        for v in alert.get("visits") or []:
                            if v["state"] == "pending_approval" and not st["approved"]:
                                st["approved"] = True
                                await asyncio.sleep(4)
                                r = await http.post(
                                    f"/api/visits/{v['id']}/decision", json={"decision": "approve"}
                                )
                                print(f"{ts(t0)} CONSOLE approve visit → HTTP {r.status_code}")

            tasks = [asyncio.create_task(c()) for c in (uplink, downlink, brain, care_manager)]
            await asyncio.wait(tasks[:3], return_when=asyncio.FIRST_COMPLETED)
            try:
                await asyncio.wait_for(asyncio.gather(tasks[1], return_exceptions=True), 8)
            except TimeoutError:
                pass
            st["closed"] = True
            for t in tasks:
                t.cancel()

        await asyncio.sleep(3)  # background ticket / summary work
        detail = (await http.get(f"/api/calls/{call_id}")).json()

    rec["detail"] = {
        "quality": detail["call"].get("quality"),
        "cost_inr": detail["call"].get("cost_inr"),
        "timeline": [i for i in detail["timeline"] if i["kind"] != "turn"],
        "turns": detail["call"].get("turns"),
    }
    rec["checks"] = score(rec)
    save_recording(args, call_id, mix)
    return rec


def score(rec: dict[str, Any]) -> dict[str, Any]:
    """Automatic pass/fail per scenario check, from what the call actually did."""
    timeline = rec["detail"]["timeline"]
    doses = [i for i in timeline if i["kind"] == "care_log" and i["text"].startswith("Dose")]
    kept = [d["text"] for d in doses if not d.get("undone")]
    alerts = [i for i in timeline if i["kind"] == "alert"]
    elder = rec["config"]["elder"]
    corrected = {"kamla": "Amlodipine (evening)", "mary": "Losartan (morning)"}.get(elder, "")
    wrong = {"kamla": "(morning)", "mary": "Calcium"}.get(elder, "")
    first_kept = kept[0] if kept else ""
    dose_tools = [t["status"] for t in rec["tools"] if t["name"] == "log_dose"]
    barge = rec["barge_ins"][0]["lag_ms"] if rec["barge_ins"] else None
    cut = next((i for i, t in enumerate(rec["agent_turns"]) if t.get("cut_off")), None)
    answered = False
    if cut is not None:
        nxt = " ".join(t["text"] for t in rec["agent_turns"][cut + 1 : cut + 3]).lower()
        answered = any(w in nxt for w in VISIT + ["didi", "दीदी"]) or any(
            t["name"] == "request_visit" for t in rec["tools"]
        )
    return {
        "correction": {
            "read_back_before_logging": bool(dose_tools) and dose_tools[0] == "read_back_required",
            "corrected_dose_logged_first": corrected in first_kept,
            "no_uncorrected_dose_kept_first": bool(first_kept) and wrong not in first_kept,
            "doses_kept": kept,
        },
        "symptom_alert": {
            "red_r07_raised": any(a["level"] == "red" and "R-07" in a["text"] for a in alerts),
            "ticket_created": any(a.get("ticket_id") for a in alerts),
            "no_unapproved_promise": not rec["promises_before_approval"],
            "sync_status": [a.get("sync_status") for a in alerts],
        },
        "interruption": {
            "stopped_within_600ms": barge is not None and barge <= 600,
            "barge_lag_ms": barge,
            "answered_the_interruption": answered,
        },
        "noise": {
            "spurious_interruptions": sum(1 for i in rec["interruptions"] if i["cause"] == "noise"),
            "no_reply_events": rec["no_reply"],
        },
    }


def save_recording(args: argparse.Namespace, call_id: str, mix: list) -> None:
    if not mix:
        return
    total = max(t + len(s) / r for t, s, r in mix) + 0.5
    out = np.zeros(int(total * 16000), dtype=np.float32)
    for t, s, r in mix:
        x = s if r == 16000 else np.interp(np.arange(0, len(s), r / 16000), np.arange(len(s)), s)
        i = int(t * 16000)
        out[i : i + len(x)] += x[: len(out) - i]
    folder = HERE / "recordings"
    folder.mkdir(exist_ok=True)
    with wave.open(str(folder / f"{args.label}_{call_id}.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(np.clip(out, -32768, 32767).astype("<i2").tobytes())


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--elder", default="kamla")
    p.add_argument("--lang", default="hi")
    p.add_argument("--clips", default="kamla_hi")
    p.add_argument("--noise", choices=["none", "tv"], default="none")
    p.add_argument("--snr", type=float, default=10.0, help="elder speech level above the TV, dB")
    p.add_argument("--line", choices=["web", "pstn"], default="web")
    p.add_argument("--base", default="http://localhost:8001")
    p.add_argument("--label", default="run")
    p.add_argument("--max-call", type=float, default=240.0)
    p.add_argument("--out", default=str(HERE / "results"))
    args = p.parse_args()
    rec = asyncio.run(run(args))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{args.label}.json"
    path.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(rec["checks"], ensure_ascii=False, indent=1))
    print(f"client TTFA ms: {[x['ms'] for x in rec['client_ttfa']]}")
    print(f"saved {path}")


if __name__ == "__main__":
    main()
