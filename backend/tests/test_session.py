"""CallSession against a scripted fake Live session (no network)."""

import asyncio
from contextlib import asynccontextmanager
from typing import Any

import numpy as np
from google.genai import types

from app.config import Settings
from app.live.prompts import KICKOFF_TEXT
from app.live.session import CallSession, build_live_config

SPEECH = np.full(320, 3000, dtype="<i2").tobytes()
AGENT_AUDIO = np.full(480, 1000, dtype="<i2").tobytes()


def audio_msg(data: bytes = AGENT_AUDIO) -> types.LiveServerMessage:
    part = types.Part(inline_data=types.Blob(data=data, mime_type="audio/pcm;rate=24000"))
    return types.LiveServerMessage(
        server_content=types.LiveServerContent(model_turn=types.Content(role="model", parts=[part]))
    )


def content_msg(**fields: Any) -> types.LiveServerMessage:
    return types.LiveServerMessage(server_content=types.LiveServerContent(**fields))


class FakeLive:
    """Each receive() call yields the next scripted turn; an empty turn means the server closed."""

    def __init__(self, turns: list[list[types.LiveServerMessage]], gate: asyncio.Event) -> None:
        self.turns = turns
        self.gate = gate  # released once the test has pushed its mic audio
        self.sent: list[dict[str, Any]] = []

    async def send_realtime_input(self, **kwargs: Any) -> None:
        self.sent.append(kwargs)

    async def receive(self):
        if len(self.sent) == 1:  # only the kickoff so far: deliver the greeting turn
            pass
        else:
            await self.gate.wait()
        turn = self.turns.pop(0) if self.turns else []
        for msg in turn:
            yield msg


def run_session(turns, *, after_greeting=None, settings=None):
    audio_out: list[bytes] = []
    events: list[dict] = []
    gate = asyncio.Event()
    live = FakeLive(turns, gate)

    @asynccontextmanager
    async def connector(config):
        assert config.response_modalities == [types.Modality.AUDIO]
        yield live

    async def on_audio(chunk: bytes) -> None:
        audio_out.append(chunk)

    async def on_event(event: dict) -> None:
        events.append(event)
        if event["type"] == "turn_complete" and not gate.is_set():
            if after_greeting:
                after_greeting(session)
            gate.set()

    session = CallSession(
        "test-call",
        "hi",
        on_audio=on_audio,
        on_event=on_event,
        settings=settings or Settings(_env_file=None),
        connector=connector,
    )

    async def main() -> None:
        await asyncio.wait_for(session.run(), timeout=5)

    asyncio.run(main())
    return session, live, audio_out, events


def types_of(events: list[dict]) -> list[str]:
    return [e["type"] for e in events]


def test_greeting_audio_transcript_and_latency_are_forwarded() -> None:
    turns = [
        [
            audio_msg(),
            content_msg(output_transcription=types.Transcription(text="Namaste ji")),
            content_msg(turn_complete=True),
        ]
    ]
    session, live, audio_out, events = run_session(turns)

    assert live.sent[0] == {"text": KICKOFF_TEXT}
    assert audio_out == [AGENT_AUDIO]
    kinds = types_of(events)
    assert kinds[0] == "ready"
    assert kinds[-1] == "closed"
    latency = next(e for e in events if e["type"] == "latency")
    assert latency["source"] == "kickoff"
    assert {"type": "transcript", "speaker": "agent", "text": "Namaste ji"} in events
    assert [(t["speaker"], t["text"]) for t in session.transcript] == [("agent", "Namaste ji")]


def test_barge_in_is_forwarded_and_counted() -> None:
    turns = [
        [audio_msg(), content_msg(turn_complete=True)],
        [
            content_msg(input_transcription=types.Transcription(text="ruko ")),
            content_msg(input_transcription=types.Transcription(text="ek minute")),
            audio_msg(),
            content_msg(interrupted=True),
        ],
    ]

    def speak(session: CallSession) -> None:
        for _ in range(25):  # the mic streams from the start of the call: 0.5 s of silence
            session.push_audio(bytes(len(SPEECH)))
        for _ in range(5):
            session.push_audio(SPEECH)

    session, live, _, events = run_session(turns, after_greeting=speak)

    assert "interrupted" in types_of(events)
    closed = events[-1]
    assert closed["type"] == "closed"
    assert closed["summary"]["barge_ins"] == 1
    # greeting + the reply (the fake answers instantly, so it is recorded as an overlap)
    assert [r.source for r in session.timer.records] == ["kickoff", "overlap"]
    # mic audio reached the Live API as 16 kHz PCM blobs
    blobs = [s["audio"] for s in live.sent if "audio" in s]
    assert blobs and all(b.mime_type == "audio/pcm;rate=16000" for b in blobs)
    assert b"".join(b.data for b in blobs).endswith(SPEECH * 5)
    # streaming transcript chunks from the same speaker are merged
    assert ("user", "ruko ek minute") in [(t["speaker"], t["text"]) for t in session.transcript]


def test_mute_sends_stream_end_and_drops_audio() -> None:
    turns = [[audio_msg(), content_msg(turn_complete=True)], []]

    def mute(session: CallSession) -> None:
        session.set_muted(True)
        session.push_audio(SPEECH)  # ignored while muted

    _, live, _, _ = run_session(turns, after_greeting=mute)
    assert {"audio_stream_end": True} in live.sent
    assert not any("audio" in s for s in live.sent)


def test_connection_error_is_reported_to_client() -> None:
    events: list[dict] = []

    @asynccontextmanager
    async def broken(config):
        raise ConnectionError("auth failed")
        yield  # pragma: no cover

    async def on_event(event: dict) -> None:
        events.append(event)

    async def noop(_: bytes) -> None:
        return None

    session = CallSession(
        "c",
        "en",
        on_audio=noop,
        on_event=on_event,
        settings=Settings(_env_file=None),
        connector=broken,
    )
    asyncio.run(session.run())
    assert types_of(events) == ["error", "closed"]
    assert "auth failed" in events[0]["message"]


def test_live_config_options() -> None:
    base = build_live_config(Settings(_env_file=None), "hi")
    assert base.speech_config.voice_config.prebuilt_voice_config.voice_name == "Sulafat"  # female
    # defaults: low start sensitivity + 300 ms prefix (TV bursts must not cut the agent off)
    base_vad = base.realtime_input_config.automatic_activity_detection
    assert base_vad.prefix_padding_ms == 300
    assert base_vad.silence_duration_ms is None
    assert base.input_audio_transcription is not None
    assert "Hindi" in str(base.system_instruction)

    tuned = build_live_config(
        Settings(
            _env_file=None,
            gemini_voice_name="Aoede",
            live_set_language_code=True,
            live_vad_silence_ms=600,
        ),
        "en",
    )
    assert tuned.speech_config.language_code == "en-US"
    assert tuned.speech_config.voice_config.prebuilt_voice_config.voice_name == "Aoede"
    aad = tuned.realtime_input_config.automatic_activity_detection
    assert aad.silence_duration_ms == 600


def test_missing_credentials_raise_clear_config_errors() -> None:
    import pytest

    from app.live.session import LiveConfigError, make_genai_client

    with pytest.raises(LiveConfigError, match="GOOGLE_CLOUD_PROJECT"):
        make_genai_client(
            Settings(
                _env_file=None,
                google_genai_use_vertexai=True,
                google_cloud_project="",
                google_cloud_location="",
            )
        )
    with pytest.raises(LiveConfigError, match="GEMINI_API_KEY"):
        make_genai_client(
            Settings(_env_file=None, google_genai_use_vertexai=False, gemini_api_key="")
        )


def test_tool_calls_are_answered_and_end_call_hangs_up() -> None:
    sent_responses: list = []
    calls_seen: list[tuple[str, dict]] = []
    session_ref: dict = {}

    async def runner(name: str, args: dict) -> dict:
        calls_seen.append((name, args))
        if name == "end_call":
            session_ref["s"].request_end()
        return {"status": "ok"}

    class ToolLive(FakeLive):
        async def send_tool_response(self, **kwargs):
            sent_responses.append(kwargs["function_responses"][0])
            self.gate.set()

        async def receive(self):
            if not self.turns:
                await asyncio.sleep(3600)
            turn = self.turns.pop(0)
            if turn[0] == "after_tool_response":
                await self.gate.wait()
                turn = turn[1:]
            for msg in turn:
                yield msg

    tool_msg = types.LiveServerMessage(
        tool_call=types.LiveServerToolCall(
            function_calls=[types.FunctionCall(id="fc1", name="end_call", args={"summary": "ok"})]
        )
    )
    gate = asyncio.Event()
    goodbye = ["after_tool_response", audio_msg(), content_msg(turn_complete=True)]
    # the turn that carried the tool call completes before the goodbye is spoken
    live = ToolLive([[tool_msg, content_msg(turn_complete=True)], goodbye], gate)
    events: list[dict] = []

    @asynccontextmanager
    async def connector(config):
        assert config.tools and config.tools[0].function_declarations
        yield live

    async def on_event(event: dict) -> None:
        events.append(event)
        if event["type"] == "agent_hangup":
            session_ref["s"].close()

    async def on_audio(_: bytes) -> None:
        return None

    session = CallSession(
        "c",
        "hi",
        on_audio=on_audio,
        on_event=on_event,
        settings=Settings(_env_file=None),
        connector=connector,
        tool_runner=runner,
    )
    session_ref["s"] = session
    asyncio.run(asyncio.wait_for(session.run(), timeout=5))

    assert calls_seen == [("end_call", {"summary": "ok"})]
    assert sent_responses[0].id == "fc1" and sent_responses[0].response == {"status": "ok"}
    kinds = types_of(events)
    assert kinds.index("tool") < kinds.index("agent_hangup")
    assert kinds.count("agent_hangup") == 1
    # hang-up waits for the goodbye: it follows the second turn_complete, not the first
    assert kinds.index("agent_hangup") > len(kinds) - 1 - kinds[::-1].index("turn_complete")
    assert session.ended_by_agent


def test_consecutive_agent_turns_are_separate_transcript_entries() -> None:
    turns = [
        [
            content_msg(output_transcription=types.Transcription(text="Namaste ji.")),
            content_msg(turn_complete=True),
        ],
        [
            content_msg(output_transcription=types.Transcription(text="Achhi khabar")),
            content_msg(output_transcription=types.Transcription(text=" hai.")),
            content_msg(turn_complete=True),
        ],
    ]

    def nothing(session: CallSession) -> None:
        return None

    session, *_ = run_session(turns, after_greeting=nothing)
    assert [t["text"] for t in session.transcript] == ["Namaste ji.", "Achhi khabar hai."]


def test_parallel_function_calls_run_in_order_with_one_response() -> None:
    order: list[str] = []
    responses: list = []

    async def runner(name: str, args: dict) -> dict:
        if name == "log_symptom":
            await asyncio.sleep(0.05)  # a slow write must still finish before check_rules runs
        order.append(name)
        return {"status": "ok"}

    class ToolLive(FakeLive):
        async def send_tool_response(self, **kwargs):
            responses.append(kwargs["function_responses"])
            self.gate.set()

        async def receive(self):
            turn = self.turns.pop(0) if self.turns else []
            if not turn:
                await self.gate.wait()  # close only after the tool response went out
            for msg in turn:
                yield msg

    batch = types.LiveServerMessage(
        tool_call=types.LiveServerToolCall(
            function_calls=[
                types.FunctionCall(id="a", name="log_symptom", args={}),
                types.FunctionCall(id="b", name="check_rules", args={}),
            ]
        )
    )
    gate = asyncio.Event()
    live = ToolLive([[batch], []], gate)

    @asynccontextmanager
    async def connector(config):
        yield live

    async def sink(_):
        return None

    session = CallSession(
        "c",
        "hi",
        on_audio=sink,
        on_event=sink,
        settings=Settings(_env_file=None),
        connector=connector,
        tool_runner=runner,
    )
    asyncio.run(asyncio.wait_for(session.run(), timeout=5))
    assert order == ["log_symptom", "check_rules"]
    assert [[r.id for r in batch] for batch in responses] == [["a", "b"]]


def test_care_manager_update_waits_until_the_agent_stops_speaking() -> None:
    update = "[Update from the care manager] Visit approved."
    turns = [
        [audio_msg(), content_msg(turn_complete=True)],
        [audio_msg(), audio_msg(), content_msg(turn_complete=True)],
    ]
    gate = asyncio.Event()
    live = FakeLive(turns, gate)
    seen: dict[str, Any] = {"chunks": 0}

    @asynccontextmanager
    async def connector(config):
        yield live

    async def on_audio(_: bytes) -> None:
        seen["chunks"] += 1
        if seen["chunks"] == 2:  # the agent is mid-sentence in its second turn
            assert session.inform(update)
            seen["sent_while_speaking"] = {"text": update} in live.sent

    async def on_event(event: dict) -> None:
        if event["type"] == "turn_complete":
            if not gate.is_set():
                gate.set()
            elif "after_turn" not in seen:
                seen["after_turn"] = True
                await asyncio.sleep(0.05)  # let the deferred send run
                session.close()

    session = CallSession(
        "c", "hi", on_audio=on_audio, on_event=on_event,
        settings=Settings(_env_file=None), connector=connector,
    )  # fmt: skip
    asyncio.run(asyncio.wait_for(session.run(), timeout=5))

    assert seen["sent_while_speaking"] is False
    assert {"text": update} in live.sent


def test_spoken_farewell_hangs_up_even_without_end_call(monkeypatch) -> None:
    import app.live.session as session_module

    monkeypatch.setattr(session_module, "MIN_CALL_S_FOR_FAREWELL", 0.0)
    goodbye = [
        audio_msg(),
        content_msg(output_transcription=types.Transcription(text="Apna khayal rakhiye. ")),
        content_msg(output_transcription=types.Transcription(text="Alvida ji.")),
        content_msg(turn_complete=True),
    ]
    session, _, _, events = run_session(
        [[audio_msg(), content_msg(turn_complete=True)], goodbye, []]
    )
    kinds = types_of(events)
    assert kinds.count("agent_hangup") == 1
    assert session.ended_by_agent


def test_a_long_pause_inside_one_reply_is_logged_as_a_stream_gap(monkeypatch) -> None:
    from app.live import session as session_module

    monkeypatch.setattr(session_module, "STREAM_GAP_S", 0.05)

    async def slow_turn():
        yield audio_msg()
        await asyncio.sleep(0.1)  # Gemini stalls mid-sentence
        yield audio_msg()
        yield content_msg(turn_complete=True)

    class StallingLive(FakeLive):
        async def receive(self):
            if self.turns:
                self.turns.pop(0)
                async for msg in slow_turn():
                    yield msg

    live = StallingLive([["stall"]], asyncio.Event())
    events: list[dict] = []

    @asynccontextmanager
    async def connector(config):
        yield live

    async def on_event(event: dict) -> None:
        events.append(event)

    async def noop(_: bytes) -> None:
        return None

    session = CallSession(
        "gap",
        "hi",
        on_audio=noop,
        on_event=on_event,
        settings=Settings(_env_file=None),
        connector=connector,
    )
    asyncio.run(asyncio.wait_for(session.run(), timeout=5))
    assert session.stream_gaps == 1
    assert events[-1]["summary"]["stream_gaps"] == 1


def test_transcript_markup_is_stripped() -> None:
    from app.live.session import _TRANSCRIPT_MARKUP

    for raw, clean in [
        ("Sahi hai? <no speech detected>", "Sahi hai? "),
        ("<speaker:default>Namaste", "Namaste"),
        ("Theek hai {{pause}} ji", "Theek hai  ji"),
        ("<no speech detected>\n", "\n"),
        ("BP 120/80 hai", "BP 120/80 hai"),
    ]:
        assert _TRANSCRIPT_MARKUP.sub("", raw) == clean


def test_live_config_vad_sensitivity_from_settings() -> None:
    from google.genai import types

    from app.config import Settings
    from app.live.session import build_live_config

    plain = build_live_config(
        Settings(live_vad_start_sensitivity="", live_vad_prefix_padding_ms=0),
        "hi",
        system_prompt="x",
    )
    assert plain.realtime_input_config is None
    tuned = build_live_config(
        Settings(
            live_vad_start_sensitivity="low",
            live_vad_end_sensitivity="high",
            live_vad_prefix_padding_ms=300,
        ),
        "hi",
        system_prompt="x",
    )
    vad = tuned.realtime_input_config.automatic_activity_detection
    assert vad.start_of_speech_sensitivity == types.StartSensitivity.START_SENSITIVITY_LOW
    assert vad.end_of_speech_sensitivity == types.EndSensitivity.END_SENSITIVITY_HIGH
    assert vad.prefix_padding_ms == 300


def test_dead_air_gets_one_gentle_check_in_then_a_second_later_and_no_more() -> None:
    class Recorder:
        def __init__(self) -> None:
            self.sent: list[dict] = []

        async def send_realtime_input(self, **kwargs: Any) -> None:
            self.sent.append(kwargs)

    async def main() -> list[dict]:
        session = CallSession(
            "t", "hi", on_audio=lambda c: None, on_event=lambda e: None,
            settings=Settings(_env_file=None, live_silence_checkin_s=0.2),
        )  # fmt: skip
        session._live = Recorder()
        watcher = asyncio.create_task(session._watch_silence())
        await asyncio.sleep(0.15)
        assert not session._live.sent  # no turn has finished yet: nothing to check in on
        session._turn_done_at = session.timer.clock()
        await asyncio.sleep(0.9)  # first nudge ~0.2 s, second ~0.4 s later, never a third
        sent = list(session._live.sent)
        session.timer._model_speaking = True  # the agent talks again: stays quiet
        session._silence_nudges = 0
        session._turn_done_at = session.timer.clock()
        await asyncio.sleep(0.5)
        watcher.cancel()
        return sent + [{"after_speaking": len(session._live.sent) - len(sent)}]

    sent = asyncio.run(main())
    assert [s.get("text", "")[:15] for s in sent[:-1]] == ["[System note, n"] * 2
    assert sent[-1] == {"after_speaking": 0}


def test_voice_is_pinned_for_the_whole_call_and_per_language() -> None:
    from app.live.session import DEFAULT_VOICES

    for lang in ("hi", "en"):
        cfg = build_live_config(Settings(_env_file=None), lang, "prompt")
        voice = cfg.speech_config.voice_config.prebuilt_voice_config.voice_name
        assert voice == DEFAULT_VOICES[lang]
    pinned = build_live_config(Settings(_env_file=None, gemini_voice_name="Aoede"), "en", "p")
    assert pinned.speech_config.voice_config.prebuilt_voice_config.voice_name == "Aoede"


def test_silence_checkin_switched_off_does_not_end_the_call() -> None:
    turns = [
        [audio_msg(), content_msg(turn_complete=True)],
        [audio_msg(), content_msg(turn_complete=True)],
    ]
    session, _, audio_out, _ = run_session(
        turns, settings=Settings(_env_file=None, live_silence_checkin_s=0)
    )
    assert len(audio_out) == 2  # the second turn was still received
