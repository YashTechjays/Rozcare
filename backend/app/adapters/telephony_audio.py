"""Telephony audio: 8 kHz narrowband <-> the Live API's 16 kHz in / 24 kHz out.

Phone networks carry 8 kHz audio, band-limited to roughly 300-3400 Hz and companded with G.711
(mu-law in India / North America). Exotel AgentStream delivers 8 kHz 16-bit PCM. This module has
the pieces a phone adapter needs, in plain numpy (no scipy):

- ``StreamResampler``: integer-ratio resampling (8k->16k, 24k->8k, 16k->8k) with a windowed-sinc
  low-pass FIR that carries its state across chunks, so 20 ms frames join without clicks.
- ``mulaw_encode`` / ``mulaw_decode``: G.711 mu-law companding.
- ``PhoneLine``: a simulated carrier leg (band-pass + mu-law round trip at 8 kHz), used by the
  scripted test caller to put PSTN-grade audio through the real gateway.
"""

from __future__ import annotations

from math import gcd

import numpy as np

MU = 255.0


def _lowpass_taps(cutoff: float, rate: float, taps: int = 63) -> np.ndarray:
    """Windowed-sinc low-pass FIR, unity gain at DC. ``cutoff`` in Hz."""
    n = np.arange(taps) - (taps - 1) / 2
    h = np.sinc(2 * cutoff / rate * n) * np.hamming(taps)
    return (h / h.sum()).astype(np.float32)


def _bandpass_taps(low: float, high: float, rate: float, taps: int = 63) -> np.ndarray:
    """Windowed-sinc band-pass FIR (difference of two low-passes)."""
    n = np.arange(taps) - (taps - 1) / 2
    window = np.hamming(taps)
    hi = np.sinc(2 * high / rate * n) * 2 * high / rate
    lo = np.sinc(2 * low / rate * n) * 2 * low / rate
    return ((hi - lo) * window).astype(np.float32)


class _StreamFIR:
    """FIR filter over a stream of chunks (keeps the previous chunk's tail)."""

    def __init__(self, taps: np.ndarray) -> None:
        self.taps = taps
        self.tail = np.zeros(len(taps) - 1, dtype=np.float32)

    def __call__(self, x: np.ndarray) -> np.ndarray:
        buf = np.concatenate([self.tail, x])
        self.tail = buf[len(buf) - len(self.taps) + 1 :]
        return np.convolve(buf, self.taps, mode="valid").astype(np.float32)


class StreamResampler:
    """Resample PCM16 mono between integer-related rates, chunk by chunk."""

    def __init__(self, from_rate: int, to_rate: int) -> None:
        g = gcd(from_rate, to_rate)
        self.up, self.down = to_rate // g, from_rate // g
        if self.up != 1 and self.down != 1:
            raise ValueError(f"only integer ratios are supported, not {from_rate}->{to_rate}")
        mid_rate = from_rate * self.up
        # Cut below the lower Nyquist so neither imaging (up) nor aliasing (down) gets through.
        cutoff = 0.45 * min(from_rate, to_rate)
        self._fir = _StreamFIR(_lowpass_taps(cutoff, mid_rate, taps=31 * max(self.up, self.down)))
        self._phase = 0  # decimation phase carried across chunks

    def process(self, pcm16: bytes) -> bytes:
        x = np.frombuffer(pcm16[: len(pcm16) // 2 * 2], dtype="<i2").astype(np.float32)
        if self.up > 1:
            stuffed = np.zeros(len(x) * self.up, dtype=np.float32)
            stuffed[:: self.up] = x * self.up  # zero-stuffing loses 1/up of the energy
            y = self._fir(stuffed)
        else:
            y = self._fir(x)
            y = y[self._phase :: self.down]
            self._phase = (self._phase - len(x)) % self.down
        return np.clip(np.round(y), -32768, 32767).astype("<i2").tobytes()


def mulaw_encode(pcm16: np.ndarray) -> np.ndarray:
    """PCM16 samples -> 8-bit mu-law codes (as uint8), continuous G.711-style companding."""
    x = np.clip(pcm16.astype(np.float32) / 32768.0, -1.0, 1.0)
    y = np.sign(x) * np.log1p(MU * np.abs(x)) / np.log1p(MU)
    return np.round((y + 1) / 2 * 255).astype(np.uint8)


def mulaw_decode(codes: np.ndarray) -> np.ndarray:
    """8-bit mu-law codes -> PCM16 samples."""
    y = codes.astype(np.float32) / 255 * 2 - 1
    x = np.sign(y) * np.expm1(np.abs(y) * np.log1p(MU)) / MU
    return np.clip(np.round(x * 32768), -32768, 32767).astype(np.int16)


class PhoneLine:
    """A simulated carrier leg at 8 kHz: 300-3400 Hz band-pass, then a mu-law round trip."""

    RATE = 8000

    def __init__(self) -> None:
        self._band = _StreamFIR(_bandpass_taps(300, 3400, self.RATE))

    def process(self, pcm16_8k: bytes) -> bytes:
        x = np.frombuffer(pcm16_8k[: len(pcm16_8k) // 2 * 2], dtype="<i2").astype(np.float32)
        y = np.clip(np.round(self._band(x)), -32768, 32767).astype(np.int16)
        return mulaw_decode(mulaw_encode(y)).astype("<i2").tobytes()


# --- G.711 mu-law, bit-exact (what Twilio Media Streams carry as audio/x-mulaw) ---------------
# The continuous companding above is fine for simulating a line; a real carrier sends the
# segmented ITU-T G.711 byte format, inverted bits and all.

_G711_BIAS = 0x84


def _g711_decode_table() -> np.ndarray:
    u = ~np.arange(256, dtype=np.int32) & 0xFF
    sign = u & 0x80
    exponent = (u >> 4) & 0x07
    mantissa = u & 0x0F
    sample = (((mantissa << 3) + _G711_BIAS) << exponent) - _G711_BIAS
    return np.where(sign != 0, -sample, sample).astype(np.int16)


_G711_DECODE = _g711_decode_table()


def ulaw_to_pcm16(data: bytes) -> bytes:
    """G.711 mu-law bytes -> PCM16 LE."""
    return _G711_DECODE[np.frombuffer(data, dtype=np.uint8)].astype("<i2").tobytes()


def pcm16_to_ulaw(pcm16: bytes) -> bytes:
    """PCM16 LE -> G.711 mu-law bytes (14-bit reference algorithm, as CPython's audioop)."""
    v = np.frombuffer(pcm16[: len(pcm16) // 2 * 2], dtype="<i2").astype(np.int32) >> 2
    mask = np.where(v < 0, 0x7F, 0xFF)
    v = np.minimum(np.abs(v), 8159) + (_G711_BIAS >> 2)
    segment = np.searchsorted(_G711_SEG_END, v)  # 0..7
    code = np.where(segment >= 8, 0x7F, (segment << 4) | ((v >> (segment + 1)) & 0x0F))
    return (code ^ mask).astype(np.uint8).tobytes()


_G711_SEG_END = np.array([0x3F, 0x7F, 0xFF, 0x1FF, 0x3FF, 0x7FF, 0xFFF, 0x1FFF])
