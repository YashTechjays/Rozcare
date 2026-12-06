import numpy as np

from app.metrics import TurnTimer, pcm16_rms, percentile


class FakeClock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def tone(amplitude: int, n: int = 320) -> bytes:
    return np.full(n, amplitude, dtype="<i2").tobytes()


SPEECH = tone(3000)
SILENCE = tone(10)
REPLY = tone(1000, n=480)


def make_timer() -> tuple[TurnTimer, FakeClock]:
    clock = FakeClock()
    return TurnTimer(rms_threshold=500, clock=clock), clock


def test_pcm16_rms() -> None:
    assert pcm16_rms(tone(1000)) == 1000
    assert pcm16_rms(b"") == 0.0
    assert pcm16_rms(b"\x01") == 0.0  # odd byte count is safe


def test_percentile_nearest_rank() -> None:
    assert percentile([], 50) is None
    assert percentile([5.0], 90) == 5.0
    values = [float(v) for v in range(1, 11)]
    assert percentile(values, 50) == 5.0
    assert percentile(values, 90) == 9.0


def test_greeting_measured_from_kickoff() -> None:
    timer, clock = make_timer()
    timer.on_kickoff()
    clock.advance(0.8)
    record = timer.on_model_audio(REPLY)
    assert record is not None
    assert (record.source, record.ttfa_ms) == ("kickoff", 800)
    # later chunks of the same turn do not produce records
    assert timer.on_model_audio(REPLY) is None


def test_ttfa_from_last_voiced_frame_ignores_silence() -> None:
    timer, clock = make_timer()
    timer.on_user_audio(SPEECH)
    clock.advance(0.5)
    timer.on_user_audio(SPEECH)  # last voiced frame at t=100.5
    for _ in range(10):
        clock.advance(0.02)
        timer.on_user_audio(SILENCE)  # trailing silence must not move the end of speech
    clock.advance(0.5)
    record = timer.on_model_audio(REPLY)
    assert record is not None
    assert record.source == "rms"
    assert record.ttfa_ms == 700


def test_server_vad_used_when_it_is_the_larger_estimate() -> None:
    timer, clock = make_timer()
    timer.on_user_activity_end()  # VAD end at t=100
    clock.advance(0.1)
    timer.on_user_audio(SPEECH)  # noise keeps RMS "voiced" after the server saw end of speech
    clock.advance(0.3)
    record = timer.on_model_audio(REPLY)
    assert record is not None
    assert (record.source, record.ttfa_ms, record.rms_ms, record.vad_ms) == ("vad", 400, 300, 400)


def test_interrupt_counts_barge_in_and_resets_turn() -> None:
    timer, clock = make_timer()
    timer.on_user_audio(SPEECH)
    clock.advance(0.6)
    assert timer.on_model_audio(REPLY) is not None
    clock.advance(1.0)
    timer.on_interrupted()
    assert timer.barge_ins == 1
    # the user keeps talking after barging in; the next reply is measured from that speech
    clock.advance(0.4)
    timer.on_user_audio(SPEECH)
    clock.advance(0.9)
    record = timer.on_model_audio(REPLY)
    assert record is not None
    assert record.ttfa_ms == 900
    assert record.turn == 2


def test_unprompted_model_speech_is_not_measured() -> None:
    timer, clock = make_timer()
    timer.on_user_audio(SPEECH)
    clock.advance(0.5)
    timer.on_model_audio(REPLY)
    timer.on_turn_complete()
    clock.advance(2.0)
    # model speaks again with no new user speech since the previous turn ended
    assert timer.on_model_audio(REPLY) is None
    assert len(timer.records) == 1


def test_summary() -> None:
    timer, clock = make_timer()
    timer.on_kickoff()
    clock.advance(1.2)
    timer.on_model_audio(REPLY)
    timer.on_turn_complete()
    for gap in (0.4, 0.6, 0.9):
        clock.advance(2.0)  # the elder answers a little after the agent's turn ended
        timer.on_user_audio(SPEECH)
        clock.advance(gap)
        timer.on_model_audio(REPLY)
        timer.on_turn_complete()
    summary = timer.summary()
    assert summary["turns_measured"] == 3
    assert summary["ttfa_median_ms"] == 600
    assert summary["ttfa_p90_ms"] == 900
    assert summary["greeting_ttfa_ms"] == 1200
    assert summary["audio_in_s"] == round(3 * 640 / 2 / 16000, 1)


def test_pushed_update_turn_is_measured_from_the_push_and_not_in_median() -> None:
    timer, clock = make_timer()
    timer.on_user_audio(SPEECH)
    clock.advance(0.5)
    timer.on_model_audio(REPLY)
    timer.on_turn_complete()
    clock.advance(3.0)
    timer.on_user_audio(SPEECH)  # elder still chatting when the update is pushed
    timer.on_kickoff(source="update")
    clock.advance(0.9)
    record = timer.on_model_audio(REPLY)
    assert record is not None and (record.source, record.ttfa_ms) == ("update", 900)
    assert timer.summary()["turns_measured"] == 1


def test_tool_call_only_turn_does_not_reset_the_clock() -> None:
    timer, clock = make_timer()
    timer.on_user_audio(SPEECH)
    clock.advance(1.0)
    timer.on_turn_complete()  # the model answered with a tool call only, no audio yet
    clock.advance(2.5)  # tool round trips
    record = timer.on_model_audio(REPLY)
    assert record is not None and record.ttfa_ms == 3500


def test_talking_over_each_other_is_not_counted_as_a_reply() -> None:
    timer, clock = make_timer()
    timer.on_user_audio(SPEECH)
    clock.advance(0.003)  # the model started while the elder was still speaking
    record = timer.on_model_audio(REPLY)
    assert record is not None and record.source == "overlap"
    assert timer.summary()["turns_measured"] == 0


def noisy(level: int, n: int = 320, seed: int = 0) -> bytes:
    """Gaussian background noise with the given RMS."""
    rng = np.random.default_rng(seed)
    return np.clip(rng.normal(0, level, n), -32768, 32767).astype("<i2").tobytes()


def test_background_noise_does_not_count_as_speech() -> None:
    timer, clock = make_timer()
    for i in range(100):  # 2 s of a TV at RMS ~900: above the fixed 500 threshold
        timer.on_user_audio(noisy(900, seed=i))
        clock.advance(0.02)
    assert not timer.last_frame_voiced
    assert timer.speech_threshold > 4000  # 5x the TV's median level
    for _ in range(25):  # the elder speaks well above the TV
        timer.on_user_audio(tone(8000))
        clock.advance(0.02)
    assert timer.last_frame_voiced
    end_of_speech = clock.t
    for i in range(40):  # TV again: must not move the end of speech
        timer.on_user_audio(noisy(900, seed=200 + i))
        clock.advance(0.02)
    record = timer.on_model_audio(REPLY)
    assert record is not None and record.source == "rms"
    assert record.ttfa_ms == round((clock.t - end_of_speech + 0.02) * 1000)


def test_quiet_room_keeps_the_fixed_threshold() -> None:
    timer, clock = make_timer()
    for i in range(100):
        timer.on_user_audio(noisy(20, seed=i))
        clock.advance(0.02)
    assert timer.speech_threshold == 500
    timer.on_user_audio(tone(600))
    assert timer.last_frame_voiced
