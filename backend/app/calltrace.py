"""Per-call debug trace: everything that goes in and out of one call, for debugging.

Writes, under ``<log_dir>/calls/<call_id>/``:
- ``trace.jsonl``: one JSON object per line, in order, with wall time and milliseconds since the
  call opened. Covers the Live config we sent (system prompt, tools), every raw Live server
  message (audio replaced by its byte count), tool calls with args, results and duration, every
  event sent to and control message received from the caller, mic audio statistics per second,
  and errors with tracebacks.
- ``caller.wav`` (PCM16 16 kHz mono) and ``agent.wav`` (PCM16 24 kHz mono): the audio of both
  directions, when audio tracing is on.

Tracing is best effort: a failing write is logged once and then ignored, never breaking a call.
"""

from __future__ import annotations

import json
import logging
import time
import traceback
import wave
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("rozcare.trace")

CALLER_RATE = 16000
AGENT_RATE = 24000
MIC_SUMMARY_EVERY_S = 1.0


def scrub(value: Any) -> Any:
    """Make a value JSON-friendly: bytes become a length marker, models become dicts."""
    if isinstance(value, bytes | bytearray):
        return f"<{len(value)} bytes>"
    if hasattr(value, "model_dump"):
        return scrub(value.model_dump(exclude_none=True))
    if isinstance(value, dict):
        return {str(k): scrub(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set):
        return [scrub(v) for v in value]
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return str(value)


class CallTrace:
    """Writes one call's trace. Use :class:`NullTrace` when tracing is off."""

    enabled = True

    def __init__(self, directory: Path, *, audio: bool = True) -> None:
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self._t0 = time.monotonic()
        self._file = (directory / "trace.jsonl").open("a", encoding="utf-8", buffering=1)
        self._caller = _open_wav(directory / "caller.wav", CALLER_RATE) if audio else None
        self._agent = _open_wav(directory / "agent.wav", AGENT_RATE) if audio else None
        self._broken = False
        self._mic = _MicStats()

    def event(self, kind: str, **data: Any) -> None:
        record = {
            "at": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "t_ms": round((time.monotonic() - self._t0) * 1000, 1),
            "kind": kind,
            **scrub(data),
        }
        self._write(json.dumps(record, ensure_ascii=False, default=str))

    def error(self, kind: str, exc: BaseException, **data: Any) -> None:
        self.event(
            kind,
            error=f"{type(exc).__name__}: {exc}",
            traceback="".join(traceback.format_exception(exc)),
            **data,
        )

    def caller_audio(self, frame: bytes, rms: float, voiced: bool) -> None:
        if self._caller is not None:
            self._safe_audio(self._caller, frame)
        self._mic.add(frame, rms, voiced)
        if self._mic.due():
            self.event("mic_audio", **self._mic.flush())

    def agent_audio(self, chunk: bytes) -> None:
        if self._agent is not None:
            self._safe_audio(self._agent, chunk)

    def close(self) -> None:
        if self._mic.frames:
            self.event("mic_audio", **self._mic.flush())
        for wav in (self._caller, self._agent):
            if wav is not None:
                try:
                    wav.close()
                except Exception:  # pragma: no cover - best effort
                    log.debug("closing trace audio failed", exc_info=True)
        self._caller = self._agent = None
        self._file.close()

    def _safe_audio(self, wav: wave.Wave_write, data: bytes) -> None:
        try:
            wav.writeframes(data)
        except Exception:
            self._fail("audio")

    def _write(self, line: str) -> None:
        if self._broken or self._file.closed:
            return
        try:
            self._file.write(line + "\n")
        except Exception:
            self._fail("jsonl")

    def _fail(self, what: str) -> None:
        if not self._broken:
            log.warning("call trace %s write failed in %s; tracing stops", what, self.directory)
        self._broken = True


class NullTrace:
    """Tracing off: every call is a no-op."""

    enabled = False
    directory: Path | None = None

    def event(self, kind: str, **data: Any) -> None:
        pass

    def error(self, kind: str, exc: BaseException, **data: Any) -> None:
        pass

    def caller_audio(self, frame: bytes, rms: float, voiced: bool) -> None:
        pass

    def agent_audio(self, chunk: bytes) -> None:
        pass

    def close(self) -> None:
        pass


Trace = CallTrace | NullTrace


def trace_dir(log_dir: str | Path, call_id: str) -> Path:
    safe = "".join(c for c in call_id if c.isalnum() or c in "-_") or "unknown"
    return Path(log_dir) / "calls" / safe


def open_trace(log_dir: str | Path, call_id: str, *, enabled: bool, audio: bool) -> Trace:
    if not enabled:
        return NullTrace()
    try:
        return CallTrace(trace_dir(log_dir, call_id), audio=audio)
    except OSError:
        log.warning("cannot open the call trace for %s; tracing off", call_id, exc_info=True)
        return NullTrace()


def _open_wav(path: Path, rate: int) -> wave.Wave_write:
    wav = wave.open(str(path), "wb")
    wav.setnchannels(1)
    wav.setsampwidth(2)
    wav.setframerate(rate)
    return wav


class _MicStats:
    """Mic audio is 50 frames a second: summarise it per second instead of a line per frame."""

    def __init__(self) -> None:
        self._started = time.monotonic()
        self.frames = 0
        self.bytes = 0
        self.voiced = 0
        self.peak_rms = 0.0

    def add(self, frame: bytes, rms: float, voiced: bool) -> None:
        self.frames += 1
        self.bytes += len(frame)
        self.voiced += int(voiced)
        self.peak_rms = max(self.peak_rms, rms)

    def due(self) -> bool:
        return time.monotonic() - self._started >= MIC_SUMMARY_EVERY_S

    def flush(self) -> dict[str, Any]:
        out = {
            "frames": self.frames,
            "bytes": self.bytes,
            "voiced_frames": self.voiced,
            "peak_rms": round(self.peak_rms),
        }
        self.__init__()
        return out
