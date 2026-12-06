"""The /ws/call route end to end: seeded store, real call record, fake Live connection."""

import asyncio
import json
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from google.genai import types

from app.live import session as session_module
from app.main import app

AGENT_AUDIO = b"\x10\x00" * 480


class FakeLive:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.config: types.LiveConnectConfig | None = None
        self.greeted = False

    async def send_realtime_input(self, **kwargs) -> None:
        self.sent.append(kwargs)

    async def send_tool_response(self, **kwargs) -> None:
        self.sent.append(kwargs)

    async def receive(self):
        if self.greeted:
            await asyncio.sleep(3600)  # stay open until the caller hangs up
        self.greeted = True
        part = types.Part(inline_data=types.Blob(data=AGENT_AUDIO, mime_type="audio/pcm"))
        yield types.LiveServerMessage(
            server_content=types.LiveServerContent(
                model_turn=types.Content(parts=[part]),
                output_transcription=types.Transcription(text="Namaste Kamla ji"),
            )
        )
        yield types.LiveServerMessage(server_content=types.LiveServerContent(turn_complete=True))


@pytest.fixture
def fake_live(monkeypatch: pytest.MonkeyPatch) -> FakeLive:
    live = FakeLive()

    def fake_default_connector(settings):
        @asynccontextmanager
        async def connect(config):
            live.config = config
            yield live

        return connect

    monkeypatch.setattr(session_module, "default_connector", fake_default_connector)
    return live


def test_call_socket_round_trip(fake_live: FakeLive) -> None:
    with TestClient(app) as client:  # lifespan seeds the empty memory store
        call = client.post("/api/calls", json={"elder_id": "kamla"}).json()
        assert call["status"] == "ringing" and call["language"] == "hi"

        with client.websocket_connect(f"/ws/call/{call['id']}") as ws:
            assert json.loads(ws.receive_text())["type"] == "ready"
            assert json.loads(ws.receive_text())["type"] == "latency"
            assert ws.receive_bytes() == AGENT_AUDIO
            assert json.loads(ws.receive_text())["type"] == "transcript"
            assert json.loads(ws.receive_text())["type"] == "turn_complete"

            live_view = client.get(f"/api/calls/{call['id']}").json()
            assert live_view["live"] is True
            assert live_view["call"]["status"] == "in_progress"

            ws.send_bytes(b"\x00\x10" * 320)
            ws.send_text(json.dumps({"type": "mute", "on": True}))
            ws.send_text(json.dumps({"type": "end"}))
            closed = json.loads(ws.receive_text())
            assert closed["type"] == "closed"
            assert closed["summary"]["greeting_ttfa_ms"] is not None

        done = client.get(f"/api/calls/{call['id']}").json()
        assert done["live"] is False
        assert done["call"]["status"] == "completed"
        assert done["call"]["cost_inr"] is not None
        assert [t["text"] for t in done["call"]["turns"]] == ["Namaste Kamla ji"]
        # the elder never spoke: no "checked in with her today" message to the family
        assert not [i for i in done["timeline"] if i["kind"] == "notification"]

    # the prompt was built from Kamla's record and the tools were declared
    assert "Kamla" in str(fake_live.config.system_instruction)
    names = [f.name for f in fake_live.config.tools[0].function_declarations]
    assert "log_dose" in names and "end_call" in names
    assert any("audio" in s for s in fake_live.sent)
    assert {"audio_stream_end": True} in fake_live.sent


def test_unknown_call_is_rejected() -> None:
    with TestClient(app) as client, client.websocket_connect("/ws/call/nope") as ws:
        event = json.loads(ws.receive_text())
        assert event["type"] == "error" and "no call" in event["message"]


def test_call_trace_records_everything_in_and_out(fake_live: FakeLive) -> None:
    with TestClient(app) as client:
        call = client.post("/api/calls", json={"elder_id": "kamla"}).json()
        with client.websocket_connect(f"/ws/call/{call['id']}") as ws:
            for _ in range(4):  # ready, latency, audio, transcript
                ws.receive()
            assert json.loads(ws.receive_text())["type"] == "turn_complete"
            ws.send_bytes(b"\x00\x10" * 320)
            ws.send_text(json.dumps({"type": "end"}))
            assert json.loads(ws.receive_text())["type"] == "closed"

        detail = client.get(f"/api/calls/{call['id']}").json()
        assert set(detail["trace"]) == {"trace", "caller", "agent"}

        resp = client.get(detail["trace"]["trace"])
        assert resp.status_code == 200
        records = [json.loads(line) for line in resp.text.splitlines()]
        kinds = [r["kind"] for r in records]
        for kind in ("call_open", "gemini_connect", "from_gemini", "to_caller", "call_saved"):
            assert kind in kinds, kind
        assert kinds.index("call_open") < kinds.index("gemini_connect") < kinds.index("call_end")
        connect = next(r for r in records if r["kind"] == "gemini_connect")
        assert "Kamla" in json.dumps(connect["config"]["system_instruction"])
        # raw Live messages are kept, with audio replaced by its size
        audio = next(r for r in records if r["kind"] == "from_gemini" and "model_turn" in str(r))
        assert f"<{len(AGENT_AUDIO)} bytes>" in json.dumps(audio)
        assert {"type": "end"} in [r.get("message") for r in records if r["kind"] == "from_caller"]
        assert all(isinstance(r["t_ms"], float | int) and r["at"] for r in records)

        caller = client.get(detail["trace"]["caller"])
        agent = client.get(detail["trace"]["agent"])
        assert caller.headers["content-type"] == "audio/wav"
        assert len(caller.content) == 44 + 640  # one 20 ms mic frame after the WAV header
        assert len(agent.content) == 44 + len(AGENT_AUDIO)

        assert client.get(f"/api/calls/{call['id']}/trace/bogus").status_code == 422
        assert client.get("/api/calls/nope/trace/trace").status_code == 404


def test_call_trace_can_be_turned_off(fake_live: FakeLive, monkeypatch) -> None:
    from app.config import get_settings

    monkeypatch.setenv("CALL_TRACE", "false")
    get_settings.cache_clear()
    with TestClient(app) as client:
        call = client.post("/api/calls", json={"elder_id": "kamla"}).json()
        with client.websocket_connect(f"/ws/call/{call['id']}") as ws:
            ws.receive_text()
            ws.send_text(json.dumps({"type": "end"}))
        assert client.get(f"/api/calls/{call['id']}").json()["trace"] == {}


def test_pstn_line_carries_8khz_audio_both_ways(fake_live: FakeLive) -> None:
    with TestClient(app) as client:
        call = client.post("/api/calls", json={"elder_id": "kamla"}).json()
        with client.websocket_connect(f"/ws/call/{call['id']}?line=pstn") as ws:
            assert json.loads(ws.receive_text())["type"] == "ready"
            assert json.loads(ws.receive_text())["type"] == "latency"
            # 480 samples at 24 kHz reach the phone side as 160 samples at 8 kHz
            assert len(ws.receive_bytes()) == len(AGENT_AUDIO) // 3
            assert json.loads(ws.receive_text())["type"] == "transcript"
            assert json.loads(ws.receive_text())["type"] == "turn_complete"
            ws.send_bytes(b"\x00\x10" * 160)  # 20 ms at 8 kHz
            ws.send_text(json.dumps({"type": "end"}))
            assert json.loads(ws.receive_text())["type"] == "closed"

        trace = client.get(client.get(f"/api/calls/{call['id']}").json()["trace"]["trace"]).text
        connected = next(json.loads(r) for r in trace.splitlines() if '"caller_connected"' in r)
        assert connected["line"] == "pstn"

    # the 20 ms phone frame reached Gemini as 20 ms at 16 kHz
    audio = [s["audio"] for s in fake_live.sent if "audio" in s]
    assert len(audio[0].data) == 640 and "16000" in audio[0].mime_type
