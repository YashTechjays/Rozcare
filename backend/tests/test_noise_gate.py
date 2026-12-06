import numpy as np

from app.live.noise_gate import NoiseGate

FRAME = np.full(320, 1000, dtype="<i2").tobytes()  # 20 ms at 16 kHz
TV = 300.0  # background median RMS in a room with a TV on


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


def test_sustained_speech_holds_the_gate_open_for_the_hangover() -> None:
    gate = NoiseGate(hangover_ms=100)  # 5 frames
    speech = [gate.process(FRAME, rms=7 * TV + 1, background_rms=TV) for _ in range(5)]
    assert speech == [FRAME] * 5
    tail = [gate.process(FRAME, rms=TV, background_rms=TV) == FRAME for _ in range(7)]
    assert tail == [True] * 5 + [False] * 2


def test_a_short_loud_blip_gets_only_a_short_tail() -> None:
    gate = NoiseGate(hangover_ms=400)
    assert gate.process(FRAME, rms=7 * TV + 1, background_rms=TV) == FRAME
    tail = [gate.process(FRAME, rms=TV, background_rms=TV) == FRAME for _ in range(4)]
    assert tail == [True, True, False, False]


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
