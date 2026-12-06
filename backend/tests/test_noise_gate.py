import numpy as np

from app.live.noise_gate import WARMUP_FRAMES
from app.live.noise_gate import NoiseGate as _NoiseGate

FRAME = np.full(320, 1000, dtype="<i2").tobytes()  # 20 ms at 16 kHz
TV = 300.0  # background median RMS in a room with a TV on


SILENCE = bytes(640)


def NoiseGate(**kwargs: float) -> _NoiseGate:  # noqa: N802 - reads like the class in the tests
    """A gate past its call-start warm-up (the first 0.5 s, which it holds back on purpose)."""
    gate = _NoiseGate(**kwargs)
    for _ in range(WARMUP_FRAMES):
        gate.process(SILENCE, rms=0.0, background_rms=0.0)
    return gate


def level(frame: bytes) -> float:
    return float(np.abs(np.frombuffer(frame, dtype="<i2")).max())


def test_quiet_room_passes_everything() -> None:
    gate = NoiseGate()
    assert gate.process(FRAME, rms=100, background_rms=5) == FRAME
    assert gate.gated_frames == 0


def test_background_level_frames_are_attenuated_by_30_db() -> None:
    gate = NoiseGate(attenuation_db=30)
    out = gate.process(FRAME, rms=TV, background_rms=TV)
    assert level(out) == round(1000 * 10 ** (-30 / 20))
    assert gate.gated_frames == 1


def test_sustained_speech_opens_the_gate_and_holds_it_for_the_hangover() -> None:
    gate = NoiseGate(hangover_ms=100)  # 5 frames
    for _ in range(80):  # 1.6 s of background: the gate learns how loud it gets
        gate.process(FRAME, rms=TV, background_rms=TV)
    speech = [gate.process(FRAME, rms=12 * TV, background_rms=TV) == FRAME for _ in range(10)]
    assert all(speech)  # the loud onset passes at once, then the gate opens
    tail = [gate.process(FRAME, rms=TV, background_rms=TV) == FRAME for _ in range(12)]
    assert tail[0] and not any(tail[-3:])  # the hangover passes, then the gate closes


def test_a_dip_inside_a_word_keeps_the_gate_open() -> None:
    gate = NoiseGate(hangover_ms=0)
    for _ in range(80):
        gate.process(FRAME, rms=TV, background_rms=TV)
    for _ in range(5):
        gate.process(FRAME, rms=12 * TV, background_rms=TV)
    # a soft syllable at 1.8x the background: below the open level, above the hold level
    assert gate.process(FRAME, rms=1.8 * TV, background_rms=TV) == FRAME


def test_a_loud_word_onset_passes_at_once() -> None:
    gate = NoiseGate()
    for _ in range(80):
        gate.process(FRAME, rms=TV, background_rms=TV)
    assert gate.process(FRAME, rms=20 * TV, background_rms=TV) == FRAME


def test_the_learned_ceiling_is_capped_so_speech_cannot_lock_the_gate_shut() -> None:
    gate = NoiseGate()
    gate._learned = 50 * TV  # as if the elder's speech had been learned as background
    assert gate.ceiling(TV) == 5 * TV
    gate._learned = 0.1 * TV  # a near-silent background: never below 1.5x its level
    assert gate.ceiling(TV) == 1.5 * TV
    gate._learned = 0.0  # nothing learned yet: assume the loudest until the gate has learned
    assert gate.ceiling(TV) == 5 * TV


def test_a_talkative_elder_in_a_quiet_room_is_never_gated() -> None:
    from app.metrics import TurnTimer

    timer, gate = TurnTimer(), NoiseGate()
    rng = np.random.default_rng(0)
    for i in range(1000):  # 20 s: talking 80% of the time, short pauses, no background
        speaking = i % 25 < 20
        frame = (rng.normal(0, 2500 if speaking else 3, 320)).astype("<i2").tobytes()
        rms = timer.on_user_audio(frame)
        assert gate.process(frame, rms, timer.background_rms) == frame
    assert gate.gated_frames == 0


def test_with_a_tv_on_the_elder_passes_and_the_tv_is_gated() -> None:
    from app.metrics import TurnTimer

    timer, gate = TurnTimer(), NoiseGate()
    rng = np.random.default_rng(1)
    tv = lambda: rng.normal(0, rng.choice([150, 300, 600]), 320)  # noqa: E731 - bursty dialogue
    for _ in range(500):  # 10 s of TV alone
        rms = timer.on_user_audio(tv().astype("<i2").tobytes())
        gate.process(b"\x00\x00" * 320, rms, timer.background_rms)
    assert gate.gated_frames > 400
    kept = 0
    for _ in range(50):  # 1 s of the elder speaking well above the TV
        frame = (tv() + rng.normal(0, 4000, 320)).astype("<i2").tobytes()
        rms = timer.on_user_audio(frame)
        kept += gate.process(frame, rms, timer.background_rms) == frame
    assert kept >= 45


def _syllables(rng: np.random.Generator, n: int, peak: float) -> list[np.ndarray]:
    """Speech-like frames: ~4 syllables a second, each rising and falling, so many frames sit
    well below the peak level (the soft consonants and syllable edges a gate must keep)."""
    t = np.arange(n) * 0.02
    env = np.abs(np.sin(np.pi * 4 * t)) ** 1.5
    return [rng.normal(0, peak * max(e, 0.15), 320) for e in env]


def test_soft_syllables_12_db_above_the_tv_are_kept() -> None:
    """Regression: a fixed 7x-background gate cut ~2/3 of the elder's frames at 15 dB and all of
    them at 10 dB, so Gemini heard fragments ("haan, sahi hai" lost) and misheard."""
    from app.metrics import TurnTimer

    timer, gate = TurnTimer(), NoiseGate()
    rng = np.random.default_rng(2)
    tv = lambda: rng.normal(0, rng.choice([150, 300, 600]), 320)  # noqa: E731
    for _ in range(500):  # 10 s of TV alone
        rms = timer.on_user_audio(tv().astype("<i2").tobytes())
        gate.process(b"\x00\x00" * 320, rms, timer.background_rms)
    tv_rms = float(np.sqrt(np.mean(np.square([300.0, 150.0, 600.0]))))
    kept = 0
    speech = _syllables(rng, 100, peak=tv_rms * 4 * 1.6)  # speech RMS ~12 dB above the TV
    for s in speech:
        frame = np.clip(tv() + s, -32768, 32767).astype("<i2").tobytes()
        rms = timer.on_user_audio(frame)
        kept += gate.process(frame, rms, timer.background_rms) == frame
    assert kept >= 85, kept


def test_tv_alone_rarely_opens_the_gate() -> None:
    from app.metrics import TurnTimer

    timer, gate = TurnTimer(), NoiseGate()
    rng = np.random.default_rng(3)
    tv = lambda: rng.normal(0, rng.choice([150, 300, 600], p=[0.4, 0.4, 0.2]), 320)  # noqa: E731
    passed = 0
    for i in range(1500):  # 30 s of TV alone; judge the last 20 s
        frame = tv().astype("<i2").tobytes()
        rms = timer.on_user_audio(frame)
        ok = gate.process(frame, rms, timer.background_rms) == frame
        passed += ok and i >= 500
    assert passed <= 0.1 * 1000, passed


def test_a_tv_at_the_start_of_the_call_is_held_back_while_the_gate_learns_it() -> None:
    """Regression: the first ~1 s (browser) to ~7 s (phone line) of TV used to pass while the
    background estimate warmed up; Gemini took it for the elder talking and held the greeting."""
    from app.metrics import TurnTimer

    timer, gate = TurnTimer(), _NoiseGate()
    rng = np.random.default_rng(4)
    passed = 0
    for _ in range(150):  # the first 3 s of a call with a bursty TV on
        frame = rng.normal(0, rng.choice([150, 300, 600, 1200]), 320).astype("<i2").tobytes()
        rms = timer.on_user_audio(frame)
        passed += gate.process(frame, rms, timer.background_rms) == frame
    assert passed <= 5, passed


def test_silence_at_the_start_of_a_quiet_call_passes() -> None:
    gate = _NoiseGate()
    quiet = np.full(320, 3, dtype="<i2").tobytes()
    assert all(gate.process(quiet, rms=3, background_rms=0) == quiet for _ in range(30))


def test_by_default_gated_background_is_silenced_not_just_turned_down() -> None:
    """At 30 dB Gemini's VAD (start sensitivity HIGH) still heard a TV and cut the agent off."""
    tv_frame = np.full(320, 900, dtype="<i2").tobytes()
    out = NoiseGate().process(tv_frame, rms=TV, background_rms=TV)
    assert level(out) <= 1
