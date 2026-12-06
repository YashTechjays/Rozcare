"""Gateway noise gate: turn down a TV (or other steady background) between the elder's words.

Gemini Live's voice activity detection hears TV dialogue as someone talking. A TV never pauses
long enough, so Gemini sees the "user" start speaking and never stop: the agent waits and never
replies. Measured on the scripted phone-line calls: with synthetic TV in the room the agent did
not even greet, at 10, 15 and 20 dB below the elder's voice, and Gemini's VAD sensitivity
settings did not change that.

The gate judges each 20 ms frame against the background level the TurnTimer tracks (see
``app.metrics.BACKGROUND_WINDOW``: the TV's typical level, never the elder's own voice). In a
room with measurable background, frames that are not clearly louder than it are attenuated
before they reach Gemini, so its VAD hears the elder over near-silence and can tell when they
stop.

- Off in a quiet room (background below ``ACTIVE_ABOVE_RMS``): audio passes untouched.
- Opens on the first loud frame. Sustained sound (``SUSTAIN_FRAMES``, ~100 ms) holds it open for
  the hangover, keeping word endings and pauses inside a sentence; a short blip (a loud TV
  syllable) gets only a short tail.
"""

from __future__ import annotations

import numpy as np

ACTIVE_ABOVE_RMS = 40.0  # background level below this (about -58 dBFS) is a quiet room
GATE_MARGIN = 7.0  # a frame passes if louder than this many times the background
GATE_FLOOR_RMS = 150.0
SUSTAIN_FRAMES = 5
SHORT_TAIL_FRAMES = 2


class NoiseGate:
    def __init__(self, attenuation_db: float = 30.0, hangover_ms: int = 400) -> None:
        self.gain = 10 ** (-attenuation_db / 20)
        self.hangover_frames = max(1, hangover_ms // 20)
        self._run = 0
        self._tail = 0
        self.gated_frames = 0

    def process(self, frame: bytes, rms: float, background_rms: float) -> bytes:
        """Pass ``frame`` through or attenuate it, given its RMS and the background level."""
        if background_rms < ACTIVE_ABOVE_RMS:
            self._run = self._tail = 0
            return frame
        loud = rms >= max(GATE_FLOOR_RMS, GATE_MARGIN * background_rms)
        if loud:
            self._run += 1
            if self._run >= SUSTAIN_FRAMES:
                self._tail = self.hangover_frames
            else:
                self._tail = max(self._tail, SHORT_TAIL_FRAMES)
            return frame
        self._run = 0
        if self._tail > 0:
            self._tail -= 1
            return frame
        self.gated_frames += 1
        samples = len(frame) // 2
        x = np.frombuffer(frame[: samples * 2], dtype="<i2").astype(np.float32) * self.gain
        return np.round(x).astype("<i2").tobytes()
