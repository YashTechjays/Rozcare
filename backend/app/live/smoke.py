"""Headless check of credentials, model id and the CallSession path. No browser needed.

    uv run python -m app.live.smoke [--lang hi|en] [--wav out.wav]

Opens a real Live session, lets the agent speak its greeting, prints time to first audio and the
transcript, then hangs up. Optionally writes the greeting audio to a WAV file to listen to.
"""

import argparse
import asyncio
import sys
import time
import wave

from app.live.session import CallSession


async def main(lang: str, wav_path: str | None, timeout_s: float) -> int:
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
        elif kind in ("latency", "error", "warning", "ready"):
            print(f"  {event}", flush=True)
        if kind == "turn_complete" and session is not None:
            session.close()

    session = CallSession("smoke", lang, on_audio=on_audio, on_event=on_event)
    try:
        await asyncio.wait_for(session.run(), timeout=timeout_s)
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
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.lang, args.wav, args.timeout)))
