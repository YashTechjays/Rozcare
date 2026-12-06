import numpy as np
import pytest

from app.adapters.telephony_audio import (
    PhoneLine,
    StreamResampler,
    mulaw_decode,
    mulaw_encode,
)


def tone(freq: float, rate: int, seconds: float = 0.5, amp: float = 8000) -> np.ndarray:
    t = np.arange(int(rate * seconds)) / rate
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.int16)


def chunked(resampler, samples: np.ndarray, chunk: int) -> np.ndarray:
    out = b"".join(
        resampler.process(samples[i : i + chunk].tobytes()) for i in range(0, len(samples), chunk)
    )
    return np.frombuffer(out, dtype="<i2")


def rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(x.astype(np.float64) ** 2)))


def dominant_freq(x: np.ndarray, rate: int) -> float:
    spectrum = np.abs(np.fft.rfft(x.astype(np.float64) * np.hanning(len(x))))
    return float(np.fft.rfftfreq(len(x), 1 / rate)[np.argmax(spectrum)])


@pytest.mark.parametrize(
    ("src", "dst", "chunk"),
    [(8000, 16000, 160), (24000, 8000, 480), (16000, 8000, 320)],
)
def test_resampler_length_frequency_and_level(src: int, dst: int, chunk: int) -> None:
    x = tone(1000, src)
    y = chunked(StreamResampler(src, dst), x, chunk)
    assert len(y) == len(x) * dst // src
    steady = y[len(y) // 4 :]  # skip the filter's start-up
    assert dominant_freq(steady, dst) == pytest.approx(1000, abs=dst / len(steady) * 2)
    assert rms(steady) == pytest.approx(rms(x), rel=0.1)


def test_resampler_chunking_matches_one_shot() -> None:
    x = tone(700, 24000)
    whole = np.frombuffer(StreamResampler(24000, 8000).process(x.tobytes()), dtype="<i2")
    pieces = chunked(StreamResampler(24000, 8000), x, 480)
    np.testing.assert_allclose(whole, pieces, atol=1)


def test_downsampling_removes_content_above_new_nyquist() -> None:
    x = tone(6000, 24000)  # above 4 kHz: must not alias into the 8 kHz stream
    y = chunked(StreamResampler(24000, 8000), x, 480)
    assert rms(y[len(y) // 4 :]) < 0.05 * rms(x)


def test_resampler_rejects_non_integer_ratio() -> None:
    with pytest.raises(ValueError):
        StreamResampler(16000, 24000)


def test_mulaw_round_trip_is_close_and_companded() -> None:
    x = np.array([0, 100, -100, 1000, -1000, 10000, -10000, 32767, -32768], dtype=np.int16)
    y = mulaw_decode(mulaw_encode(x))
    assert mulaw_encode(x).dtype == np.uint8
    # mu-law keeps relative error small at every level (that is the point of companding)
    for a, b in zip(x[1:], y[1:], strict=True):
        assert abs(int(a) - int(b)) <= max(40, abs(int(a)) * 0.05)


def test_phone_line_passes_voice_band_and_cuts_outside_it() -> None:
    line = PhoneLine()
    voice = chunked(line, tone(1000, 8000), 160)
    assert rms(voice[len(voice) // 4 :]) == pytest.approx(8000 / np.sqrt(2), rel=0.15)
    rumble = chunked(PhoneLine(), tone(60, 8000), 160)
    assert rms(rumble[len(rumble) // 4 :]) < 0.2 * 8000 / np.sqrt(2)
