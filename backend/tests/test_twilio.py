"""Twilio: G.711, outbound call placement (mocked HTTP), and the Media Streams adapter."""

import base64
import json
import warnings
from urllib.parse import parse_qs

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.adapters import twilio_stream
from app.adapters.telephony_audio import pcm16_to_ulaw, ulaw_to_pcm16
from app.config import get_settings
from app.integrations import twilio


@pytest.fixture
def twilio_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC123")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "secret")
    monkeypatch.setenv("TWILIO_FROM_NUMBER", "+1 415 555 0100")
    monkeypatch.setenv("TWILIO_TEST_TO", "+91 98765 43210")
    monkeypatch.setenv("TWILIO_ALLOWED_TO", "")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://rozcare-phone.example.run.app/")
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


def test_g711_matches_the_reference_codec() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        audioop = pytest.importorskip("audioop")
    pcm = np.arange(-32768, 32768, dtype="<i2").tobytes()
    assert pcm16_to_ulaw(pcm) == audioop.lin2ulaw(pcm, 2)
    codes = bytes(range(256))
    assert ulaw_to_pcm16(codes) == audioop.ulaw2lin(codes, 2)


async def test_place_call_sends_stream_twiml_and_only_to_allowed_numbers(twilio_env) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json={"sid": "CA9", "status": "queued"})

    out = await twilio.place_call(
        twilio_env, "call_1", "+91-98765-43210", transport=httpx.MockTransport(handler)
    )
    assert out == {"call_sid": "CA9", "status": "queued"}
    req = seen[0]
    assert req.url.path == "/2010-04-01/Accounts/AC123/Calls.json"
    form = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
    assert form["To"] == "+919876543210" and form["From"] == "+14155550100"
    assert 'url="wss://rozcare-phone.example.run.app/ws/twilio/call_1"' in form["Twiml"]
    token = form["Twiml"].split('name="token" value="')[1].split('"')[0]
    assert twilio.check_token("call_1", token) and not twilio.check_token("call_1", token)
    with pytest.raises(twilio.TwilioError, match="not in TWILIO_ALLOWED_TO"):
        await twilio.place_call(twilio_env, "call_2", "+91 90000 10001")  # a seed number


async def test_place_call_failure_reports_twilio_error(twilio_env) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"code": 21219, "message": "unverified number"})

    with pytest.raises(twilio.TwilioError, match="21219"):
        await twilio.place_call(twilio_env, "c", "+919876543210",
                                transport=httpx.MockTransport(handler))  # fmt: skip


def test_stream_rejects_a_bad_token(twilio_env) -> None:
    from app.main import app

    with TestClient(app) as client, client.websocket_connect("/ws/twilio/call_x") as ws:
        ws.send_text(json.dumps({"event": "connected"}))
        ws.send_text(json.dumps({"event": "start", "streamSid": "MZ1",
                                 "start": {"customParameters": {"token": "nope"}}}))  # fmt: skip
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
        assert closed.value.code == 4403


class FakeWS:
    def __init__(self) -> None:
        from starlette.websockets import WebSocketState

        self.client_state = WebSocketState.CONNECTED
        self.sent: list[dict] = []

    async def send_text(self, text: str) -> None:
        self.sent.append(json.loads(text))


async def test_leg_sends_mulaw_marks_first_chunk_and_clears_on_barge_in() -> None:
    ws = FakeWS()
    leg = twilio_stream.TwilioLeg(ws, "MZ1")  # type: ignore[arg-type]
    chunk = (np.sin(np.arange(960) / 10) * 8000).astype("<i2").tobytes()  # 40 ms at 24 kHz
    await leg.send_audio(chunk)
    await leg.send_audio(chunk)
    kinds = [m["event"] for m in ws.sent]
    assert kinds == ["media", "mark", "media"]  # one mark per reply, after its first chunk
    assert len(base64.b64decode(ws.sent[0]["media"]["payload"])) == 320  # 40 ms at 8 kHz
    leg.on_mark("reply-0")
    assert len(leg.playout_ms) == 1
    await leg.on_event({"type": "interrupted"})
    assert ws.sent[-1] == {"event": "clear", "streamSid": "MZ1"}
    await leg.send_audio(chunk)
    assert [m["event"] for m in ws.sent[-2:]] == ["media", "mark"]  # new reply, new mark
    await leg.on_event({"type": "agent_hangup"})
    assert ws.sent[-1]["mark"]["name"] == "goodbye"
    leg.on_mark("goodbye")
    assert leg.goodbye_played.is_set()
