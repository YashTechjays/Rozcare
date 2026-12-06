"""Latency instrumentation: per-turn time to first audio (TTFA).

TTFA = time from the end of the user's speech to the first audio chunk of the agent's reply,
measured at the gateway. Two end-of-speech estimates are tracked per turn:

- ``rms``: the last uplink frame whose PCM16 RMS was above a threshold (what the user perceives
  as "I stopped talking"; includes the Live API's end-of-speech silence wait). The threshold
  adapts to background noise: a frame counts as speech only if it is above both the fixed floor
  and ``NOISE_MARGIN`` times the background level, so a TV playing in the room does not keep
  the elder "talking" forever (which would turn every reply into an unmeasured overlap).
  Background = min(median, 5 x 10th percentile) of the last 10 s of frame levels. With a TV on,
  the median is the TV's typical level (its dialogue swings far above its quiet moments, so a
  minimum would be too low). When the elder does most of the talking, the median would be
  their own voice; the pauses between their sentences keep the 10th percentile low, and the
  min() keeps the background estimate (and the noise gate) off them.
- ``vad``: arrival of the Live API's own ``voice_activity`` ACTIVITY_END message, when the server
  sends one (excludes the silence wait, so it is always a lower bound).

The reported ``ttfa_ms`` is the larger of the available estimates: both can only under-estimate
(noise keeps RMS "voiced"; VAD fires after the silence window), so the max is the tighter bound.
The opening greeting is measured from the moment the gateway asks the model to speak, and a
turn triggered by a pushed update (e.g. a care-manager approval) from the moment it was pushed.
Only turns answering the elder (``rms`` / ``vad``) count towards median and p90.
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field

import numpy as np

REPLY_SOURCES = ("rms", "vad")

# A user-speech estimate older than this is not "the turn the model is replying to".
MAX_TURN_GAP_S = 15.0
# Model audio this soon after the elder's last voiced frame means they were talking over each
# other, not a reply: recorded as "overlap" and kept out of the median / p90.
OVERLAP_MS = 200

# Speech must be this many times louder than the background level (about 14 dB). Tuned on
# synthetic TV (dialogue over music) through a simulated phone line: at 5x, TV leaks through
# for ~2% of the time while 80-95% of the elder's speech frames at 15-20 dB SNR count as speech.
NOISE_MARGIN = 5.0
# Background level over the last 10 s (500 frames of 20 ms): min(median, BACKGROUND_LOW_FACTOR
# x 10th percentile). For TV the two are about equal; for an elder talking up to ~90% of the
# time in a quiet room the 10th percentile (their pauses) stays near zero. Simulated: a quiet
# elder talking 79% of the time keeps 100% of their frames through the gate (median: 23%).
BACKGROUND_WINDOW = 500
BACKGROUND_LOW_FACTOR = 5.0
NOISE_WARMUP_FRAMES = 25  # no background estimate before 0.5 s of audio


def pcm16_rms(frame: bytes) -> float:
    """Root-mean-square amplitude of little-endian PCM16 audio (0..32768)."""
    if len(frame) < 2:
        return 0.0
    samples = np.frombuffer(frame[: len(frame) // 2 * 2], dtype="<i2").astype(np.float32)
    return float(np.sqrt(np.mean(samples * samples)))


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile (p in 0..100). None for an empty list."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


@dataclass
class TurnRecord:
    turn: int
    ttfa_ms: int
    # "rms" / "vad" (reply to the elder), "kickoff" (greeting), "update" (pushed), "overlap"
    source: str
    rms_ms: int | None = None
    vad_ms: int | None = None
    tool_calls: int = 0  # tool round trips the elder waited through before this reply

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class TurnTimer:
    rms_threshold: float = 500.0
    clock: Callable[[], float] = time.monotonic

    records: list[TurnRecord] = field(default_factory=list)
    barge_ins: int = 0
    audio_in_bytes: int = 0
    audio_out_bytes: int = 0

    background_rms: float = 0.0  # see BACKGROUND_WINDOW
    last_frame_voiced: bool = False
    _recent: deque[float] = field(default_factory=lambda: deque(maxlen=BACKGROUND_WINDOW))

    _last_voiced: float | None = None
    _vad_end: float | None = None
    _kickoff: float | None = None
    _kickoff_source: str = "kickoff"
    _boundary: float = 0.0  # end of the previous agent turn (turn_complete / interrupted)
    _model_speaking: bool = False

    # --- inputs -------------------------------------------------------------------------------

    def on_user_audio(self, frame: bytes) -> float:
        """Count one mic frame; returns its RMS (callers may log it)."""
        self.audio_in_bytes += len(frame)
        rms = pcm16_rms(frame)
        self.last_frame_voiced = rms >= self.speech_threshold
        if self.last_frame_voiced:
            self._last_voiced = self.clock()
        self._track_noise(rms)
        return rms

    @property
    def last_voiced_at(self) -> float | None:
        """When the caller's mic last carried speech-level sound (a cough counts)."""
        return self._last_voiced

    @property
    def speech_threshold(self) -> float:
        """RMS a frame must reach to count as speech, given the current background noise."""
        return max(self.rms_threshold, self.background_rms * NOISE_MARGIN)

    def on_user_activity_end(self) -> None:
        self._vad_end = self.clock()

    def on_kickoff(self, source: str = "kickoff") -> None:
        """The gateway asked the model to speak (call opening, or a pushed update)."""
        self._kickoff = self.clock()
        self._kickoff_source = source

    def on_model_audio(self, chunk: bytes) -> TurnRecord | None:
        """Call for every agent audio chunk; returns a record for the first chunk of a turn."""
        self.audio_out_bytes += len(chunk)
        if self._model_speaking:
            return None
        self._model_speaking = True
        now = self.clock()
        record = self._measure(now)
        if record is not None:
            self.records.append(record)
        return record

    def on_interrupted(self) -> None:
        self.barge_ins += 1
        self._end_turn()

    def on_turn_complete(self) -> None:
        if not self._model_speaking:
            # A turn that was only a tool call: the elder is still waiting for the spoken reply,
            # so keep timing from the end of their speech (tool round trips count as latency).
            return
        self._end_turn()

    @property
    def model_speaking(self) -> bool:
        return self._model_speaking

    # --- outputs ------------------------------------------------------------------------------

    def summary(self) -> dict:
        values = [float(r.ttfa_ms) for r in self.records if r.source in REPLY_SOURCES]
        median = percentile(values, 50)
        p90 = percentile(values, 90)
        return {
            "turns_measured": len(values),
            "ttfa_median_ms": None if median is None else int(median),
            "ttfa_p90_ms": None if p90 is None else int(p90),
            "greeting_ttfa_ms": next(
                (r.ttfa_ms for r in self.records if r.source == "kickoff"), None
            ),
            "barge_ins": self.barge_ins,
            "audio_in_s": round(self.audio_in_bytes / 2 / 16000, 1),
            "audio_out_s": round(self.audio_out_bytes / 2 / 24000, 1),
        }

    # --- internals ----------------------------------------------------------------------------

    def _measure(self, now: float) -> TurnRecord | None:
        turn = len(self.records) + 1
        if self._kickoff is not None:
            ms = round((now - self._kickoff) * 1000)
            self._kickoff = None
            return TurnRecord(turn=turn, ttfa_ms=ms, source=self._kickoff_source)

        rms_ms = self._elapsed_ms(self._last_voiced, now)
        vad_ms = self._elapsed_ms(self._vad_end, now)
        candidates = [(ms, src) for ms, src in ((rms_ms, "rms"), (vad_ms, "vad")) if ms is not None]
        if not candidates:
            return None  # unprompted model speech: nothing to measure against
        ttfa_ms, source = max(candidates)
        if ttfa_ms < OVERLAP_MS:
            source = "overlap"
        return TurnRecord(turn, ttfa_ms=ttfa_ms, source=source, rms_ms=rms_ms, vad_ms=vad_ms)

    def _track_noise(self, rms: float) -> None:
        self._recent.append(rms)
        if len(self._recent) >= NOISE_WARMUP_FRAMES:
            p10, p50 = np.percentile(self._recent, [10, 50], method="lower")
            self.background_rms = float(min(p50, BACKGROUND_LOW_FACTOR * p10))

    def _elapsed_ms(self, t: float | None, now: float) -> int | None:
        if t is None or t <= self._boundary or now - t > MAX_TURN_GAP_S:
            return None
        return round((now - t) * 1000)

    def _end_turn(self) -> None:
        self._model_speaking = False
        self._boundary = self.clock()
        self._last_voiced = None
        self._vad_end = None


def estimate_cost_inr(
    audio_in_s: float,
    audio_out_s: float,
    telephony_s: float,
    rate_in_usd_per_min: float,
    rate_out_usd_per_min: float,
    rate_tel_inr_per_min: float,
    inr_per_usd: float,
) -> float:
    """Estimated call cost in INR. Gemini rates are USD/min; telephony is already INR/min."""
    gemini_usd = audio_in_s / 60 * rate_in_usd_per_min + audio_out_s / 60 * rate_out_usd_per_min
    return round(gemini_usd * inr_per_usd + telephony_s / 60 * rate_tel_inr_per_min, 2)
