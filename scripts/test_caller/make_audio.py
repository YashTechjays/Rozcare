"""Build the scripted caller's audio: elder clips and a synthetic TV track (macOS `say`).

    python scripts/test_caller/make_audio.py

Writes 16 kHz mono PCM16 WAVs to scripts/test_caller/.audio/ (git-ignored; regenerate any time).
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent
OUT = HERE / ".audio"
RATE = 16000


def tts(text: str, voice: str, rate: int, dest: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        aiff = Path(tmp) / "x.aiff"
        subprocess.run(["say", "-v", voice, "-r", str(rate), "-o", str(aiff), text], check=True)
        subprocess.run(
            ["afconvert", "-f", "WAVE", "-d", f"LEI16@{RATE}", "-c", "1", str(aiff), str(dest)],
            check=True,
        )


def read(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32)


def write(path: Path, x: np.ndarray) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(np.clip(np.round(x), -32768, 32767).astype("<i2").tobytes())


def music_bed(seconds: float, seed: int = 7) -> np.ndarray:
    """A soft, continuously changing chord pad with a little hiss: never silent, like TV audio."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * RATE)) / RATE
    roots = [196.0, 220.0, 174.6, 261.6]  # G A F C
    out = np.zeros_like(t)
    seg = 4.0
    for i, root in enumerate(np.resize(roots, int(seconds / seg) + 1)):
        mask = (t >= i * seg) & (t < (i + 1) * seg)
        for ratio, amp in ((1, 1.0), (1.26, 0.6), (1.5, 0.5), (2, 0.3)):
            out[mask] += amp * np.sin(2 * np.pi * root * ratio * t[mask])
    out *= 0.6 + 0.4 * np.sin(2 * np.pi * 0.25 * t)  # gentle swell
    hiss = np.convolve(rng.normal(0, 1, len(t)), np.ones(8) / 8, mode="same")
    return out / np.sqrt(np.mean(out**2)) + 0.3 * hiss


def main() -> None:
    spec = json.loads((HERE / "clips.json").read_text(encoding="utf-8"))
    for name, clip_set in spec["sets"].items():
        folder = OUT / name
        folder.mkdir(parents=True, exist_ok=True)
        for key, text in clip_set["lines"].items():
            tts(text, clip_set["voice"], clip_set["rate"], folder / f"{key}.wav")
        print(f"{name}: {len(clip_set['lines'])} clips")

    # TV: dialogue lines back to back with short gaps, on top of a music bed 12 dB below.
    pieces = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, (voice, text) in enumerate(spec["tv"]["dialogue"]):
            path = Path(tmp) / f"tv{i}.wav"
            tts(text, voice, 185, path)
            pieces += [read(path), np.zeros(int(0.35 * RATE), dtype=np.float32)]
    dialogue = np.concatenate(pieces)
    dialogue /= np.sqrt(np.mean(dialogue[np.abs(dialogue) > 200] ** 2))
    bed = music_bed(len(dialogue) / RATE)[: len(dialogue)] * 10 ** (-12 / 20)
    tv = dialogue + bed
    tv *= 3000 / np.sqrt(np.mean(tv**2))  # nominal level; the caller rescales to the target SNR
    write(OUT / "tv.wav", tv)
    print(f"tv: {len(tv) / RATE:.0f} s")


if __name__ == "__main__":
    main()
