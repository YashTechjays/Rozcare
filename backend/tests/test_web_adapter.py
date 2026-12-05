"""The /ws/call route end to end against a fake Live connection."""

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
        self.greeted = False

    async def send_realtime_input(self, **kwargs) -> None:
        self.sent.append(kwargs)

    async def receive(self):
        if self.greeted:
            await asyncio.sleep(3600)  # stay open until the caller hangs up
        self.greeted = True
        part = types.Part(inline_data=types.Blob(data=AGENT_AUDIO, mime_type="audio/pcm"))
        yield types.LiveServerMessage(
            server_content=types.LiveServerContent(model_turn=types.Content(parts=[part]))
        )
        yield types.LiveServerMessage(server_content=types.LiveServerContent(turn_complete=True))


@pytest.fixture
def fake_live(monkeypatch: pytest.MonkeyPatch) -> FakeLive:
    live = FakeLive()

    def fake_default_connector(settings):
        @asynccontextmanager
        async def connect(config):
            yield live

        return connect

    monkeypatch.setattr(session_module, "default_connector", fake_default_connector)
    return live


def test_call_socket_round_trip(fake_live: FakeLive) -> None:
    client = TestClient(app)
    with client.websocket_connect("/ws/call/abc?lang=en") as ws:
        assert json.loads(ws.receive_text())["type"] == "ready"
        assert json.loads(ws.receive_text())["type"] == "latency"
        assert ws.receive_bytes() == AGENT_AUDIO
        assert json.loads(ws.receive_text())["type"] == "turn_complete"

        ws.send_bytes(b"\x00\x10" * 320)
        ws.send_text(json.dumps({"type": "mute", "on": True}))
        ws.send_text(json.dumps({"type": "end"}))
        closed = json.loads(ws.receive_text())
        assert closed["type"] == "closed"
        assert closed["summary"]["greeting_ttfa_ms"] is not None

    assert any("audio" in s for s in fake_live.sent)
    assert {"audio_stream_end": True} in fake_live.sent
