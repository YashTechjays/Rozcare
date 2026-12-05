"""Headless check of credentials, model id and the CallSession path. No browser needed.

    uv run python -m app.live.smoke [--lang hi|en] [--wav out.wav] [--elder kamla]

Opens a real Live session, lets the agent speak its greeting, prints time to first audio and the
transcript, then hangs up. Optionally writes the greeting audio to a WAV file to listen to.
With --elder, it runs the full call path instead (elder prompt + all tools declared, call record
in the configured store), so a tool-schema problem shows up here rather than in the demo.
"""

import argparse
import asyncio
import sys
import time
import wave

from app.calls import LiveCall, create_call
from app.live.session import CallSession
from app.seed import seed_if_empty
from app.store import get_store


async def main(lang: str, wav_path: str | None, timeout_s: float, elder: str | None) -> int:
    audio = bytearray()
    events: list[dict] = []
    session: CallSession | None = None
    started = time.monotonic()

    async def on_audio(chunk: bytes) -> None:
        audio.extend(chunk)

    async def on_event(event: dict) -> None:
        events.append(event)
        kind = event["type"]
        if kind == "transcript":
            print(f"  [{event['speaker']}] {event['text']}", flush=True)
        elif kind in ("latency", "error", "warning", "ready", "tool"):
            print(f"  {event}", flush=True)
        if kind == "turn_complete" and session is not None and audio:
            session.close()

    if elder:
        await seed_if_empty(get_store())
        call = await create_call(elder, lang)
        live_call = await LiveCall.open(call["id"], on_audio, on_event, lang)
        session = live_call.session
        runner = live_call.run()
        print(f"call {call['id']} for elder {elder}")
    else:
        session = CallSession("smoke", lang, on_audio=on_audio, on_event=on_event)
        runner = session.run()
    try:
        await asyncio.wait_for(runner, timeout=timeout_s)
    except TimeoutError:
        print(f"FAIL: no complete greeting within {timeout_s:.0f}s")
        return 1

    if any(e["type"] == "error" for e in events) or not audio:
        print("FAIL: no audio received")
        return 1
    seconds = len(audio) / 2 / 24000
    elapsed = time.monotonic() - started
    print(f"OK: {len(audio)} bytes ({seconds:.1f}s of 24 kHz audio) in {elapsed:.1f}s")
    if wav_path:
        with wave.open(wav_path, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(24000)
            wav.writeframes(bytes(audio))
        print(f"wrote {wav_path}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lang", default="hi", choices=["hi", "en"])
    parser.add_argument("--wav", default=None)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--elder", default=None, help="run the full call path for this elder id")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.lang, args.wav, args.timeout, args.elder)))
