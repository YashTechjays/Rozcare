"""Gateway noise gate: turn down a TV (or other steady background) between the elder's words.

Gemini Live's voice activity detection hears TV dialogue as someone talking. A TV never pauses
long enough, so Gemini sees the "user" start speaking and never stop: the agent waits and never
replies. Measured on the scripted phone-line calls: with synthetic TV in the room the agent did
not even greet, at 10, 15 and 20 dB below the elder's voice, and Gemini's VAD sensitivity
settings did not change that.

In a room with measurable background, frames that are not clearly speech are attenuated (60 dB,
in effect silenced) before they reach Gemini, so its VAD hears the elder over silence and can
tell when they stop. At 30 dB Gemini (start sensitivity HIGH) still heard the TV.

How "clearly speech" is judged (v2, 6 Dec):

- **Smoothed level.** Each frame is judged on the power over the last ``ENVELOPE_FRAMES``
  (100 ms), not on its own 20 ms: speech rises and falls with every syllable, and judging single
  frames cut the soft ones.
- **Above the noise's own peaks.** The open threshold is ``OPEN_DB`` above a high percentile
  (``CEILING_PERCENTILE``) of the smoothed level of frames the gate kept closed, i.e. how loud
  the TV itself gets, learned only from what the gate judged to be TV. A TV's loudness varies a
  lot: through a phone line (band-pass, no music bed) its peaks sit ~12 dB above its median, in a
  browser ~5 dB. A fixed margin over the median was either too high for the browser (it cut the
  elder) or too low for the phone (TV opened it).
- **Hysteresis.** Once open, the gate stays open while the level is above ``HOLD_DB`` relative
  to that ceiling, then for the hangover, so syllable dips and word endings pass.
- The ceiling is never below ``CEILING_MIN x`` nor above ``CEILING_CAP x`` the TurnTimer's
  background level (``app.metrics.BACKGROUND_WINDOW``). The cap stops a runaway: speech the gate
  wrongly kept closed would otherwise raise the ceiling and close it on more speech.
- **Call start.** The first 0.5 s (no background estimate yet) is held back unless near-silent,
  and until the gate has learned the background it uses the highest ceiling. Before, 1-7 s of TV
  passed at the start of a call; Gemini took it for the elder talking and held the greeting.

Measured offline on the scripted caller's clips mixed with the synthetic TV (scripts/test_caller,
several pause patterns): at 15 dB below the voice, 88-96% of the elder's speech frames pass,
browser and phone line (the v1 fixed 7x gate: 25-41% browser, 60-79% phone). TV alone passes
3-5% of frames and no longer opens the gate on its own. At 10 dB: 71-86% for the Hindi clips,
32-49% for the Hinglish ones (v1: 0-38%).
"""

from __future__ import annotations

from collections import deque

import numpy as np

ACTIVE_ABOVE_RMS = 40.0  # background level below this (about -58 dBFS) is a quiet room
GATE_FLOOR_RMS = 150.0  # never open for anything quieter than this
ENVELOPE_FRAMES = 5  # 100 ms smoothing
NOISE_WINDOW = 500  # closed frames remembered for the ceiling (10 s)
NOISE_MIN_FRAMES = 50  # before 1 s of closed frames, the ceiling is 2 x background
CEILING_PERCENTILE = 95.0
CEILING_UPDATE_FRAMES = 10  # recompute the percentile every 200 ms
CEILING_MIN = 1.5  # x background
CEILING_CAP = 5.0  # x background
OPEN_DB = 3.0
HOLD_DB = -2.0
WARMUP_FRAMES = 25  # 0.5 s, as app.metrics.NOISE_WARMUP_FRAMES
SUSTAIN_FRAMES = 4  # smoothed level above the open threshold this long (80 ms) opens the gate
ONSET_DB = 6.0  # a single frame this far above the open threshold passes at once (word onsets)
ONSET_TAIL_FRAMES = 2


class NoiseGate:
    def __init__(self, attenuation_db: float = 60.0, hangover_ms: int = 300) -> None:
        self.gain = 10 ** (-attenuation_db / 20)
        self.hangover_frames = max(1, hangover_ms // 20)
        self._open_k = 10 ** (OPEN_DB / 20)
        self._hold_k = 10 ** (HOLD_DB / 20)
        self._onset_k = 10 ** ((OPEN_DB + ONSET_DB) / 20)
        self._power: deque[float] = deque(maxlen=ENVELOPE_FRAMES)
        self._noise: deque[float] = deque(maxlen=NOISE_WINDOW)
        self._learned = 0.0
        self._since_update = 0
        self._run = 0
        self._open = False
        self._tail = 0
        self.gated_frames = 0
        self._frames = 0

    def ceiling(self, background_rms: float) -> float:
        """How loud the background itself gets (smoothed RMS), bounded by the background level.
        Until the gate has learned the background (the first second or so of a noisy call, while
        the agent greets), it assumes the loudest: better to cut a "hello?" than to let a TV
        convince Gemini the elder is talking, which holds back the greeting."""
        if self._learned == 0.0:
            return CEILING_CAP * background_rms
        return min(max(self._learned, CEILING_MIN * background_rms), CEILING_CAP * background_rms)

    def process(self, frame: bytes, rms: float, background_rms: float) -> bytes:
        """Pass ``frame`` through or attenuate it, given its RMS and the background level."""
        self._power.append(rms * rms)
        self._frames += 1
        if self._frames <= WARMUP_FRAMES and rms >= ACTIVE_ABOVE_RMS:
            # No background estimate yet (app.metrics.NOISE_WARMUP_FRAMES): hold everything that
            # is not near-silence; the agent speaks first, so nothing the elder says is lost.
            self._noise.append(float(np.sqrt(np.mean(self._power))))
            return self._attenuate(frame)
        if background_rms < ACTIVE_ABOVE_RMS:
            self._run = self._tail = 0
            self._open = False
            return frame
        envelope = float(np.sqrt(np.mean(self._power)))
        self._since_update += 1
        if self._since_update >= CEILING_UPDATE_FRAMES and len(self._noise) >= NOISE_MIN_FRAMES:
            self._learned = float(np.percentile(self._noise, CEILING_PERCENTILE))
            self._since_update = 0
        ceiling = self.ceiling(background_rms)

        if envelope >= max(GATE_FLOOR_RMS, self._open_k * ceiling):
            self._run += 1
            if self._run >= SUSTAIN_FRAMES:
                self._open = True
        else:
            self._run = 0
        if self._open and envelope >= self._hold_k * ceiling:
            self._tail = self.hangover_frames
            return frame
        self._open = False
        if rms >= max(GATE_FLOOR_RMS, self._onset_k * ceiling):
            # The smoothed level lags a word's first syllable by a frame or two: pass a clearly
            # loud frame now (short tail) so the onset is not cut while the gate opens.
            self._tail = max(self._tail, ONSET_TAIL_FRAMES)
            return frame
        if self._tail > 0:
            self._tail -= 1
            return frame

        self._noise.append(envelope)
        return self._attenuate(frame)

    def _attenuate(self, frame: bytes) -> bytes:
        self.gated_frames += 1
        samples = len(frame) // 2
        x = np.frombuffer(frame[: samples * 2], dtype="<i2").astype(np.float32) * self.gain
        return np.round(x).astype("<i2").tobytes()
