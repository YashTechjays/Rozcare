"""Twilio Media Streams adapter: /ws/twilio/{call_id}, the phone leg of a call RozCare placed.

Twilio's bidirectional stream (``<Connect><Stream>``) sends JSON text frames:
``connected``, ``start`` (streamSid, customParameters), ``media`` (base64 G.711 mu-law, 8 kHz,
20 ms), ``mark`` (echo of a mark we sent, once the audio before it has played), ``stop``.
We send ``media`` (agent audio as mu-law), ``mark`` and ``clear`` (drop audio Twilio has buffered:
the barge-in flush). Audio goes through the same 8 kHz path as the simulated phone line:
mu-law -> PCM16 8k -> 16k to Gemini; 24k from Gemini -> 8k -> mu-law.

Latency: the session's TurnTimer measures end of the caller's speech -> first agent audio at the
gateway. For the phone leg on top, a mark follows the first audio chunk of each reply; Twilio
echoes it when that chunk has played out at its media edge, so (echo - sent) is the extra time
Twilio adds before the caller hears the reply (logged as ``twilio_playout_ms``). The carrier's
last mile to the handset is not visible to us.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import time
from typing import Any

from fastapi import APIRouter, WebSocket
from starlette.websockets import WebSocketDisconnect, WebSocketState

from app.adapters.telephony_audio import StreamResampler, pcm16_to_ulaw, ulaw_to_pcm16
from app.calls import CallNotFound, LiveCall
from app.integrations import twilio

log = logging.getLogger("rozcare.twilio")
router = APIRouter()

SHUTDOWN_GRACE_S = 3.0
GOODBYE_PLAYOUT_S = 8.0  # after the agent hangs up, let its last words play before closing
START_TIMEOUT_S = 10.0


class TwilioLeg:
    """State of one Twilio stream: sending audio and marks, timing the playout."""

    def __init__(self, websocket: WebSocket, stream_sid: str) -> None:
        self.ws = websocket
        self.sid = stream_sid
        self.downlink = StreamResampler(24000, 8000)
        self.uplink = StreamResampler(8000, 16000)
        self.new_turn = True
        self.marks: dict[str, float] = {}
        self.playout_ms: list[int] = []
        self.goodbye_played = asyncio.Event()
        self._n = 0
        self.session: Any = None

    async def _send(self, message: dict[str, Any]) -> None:
        if self.ws.client_state == WebSocketState.CONNECTED:
            await self.ws.send_text(json.dumps(message))

    async def send_audio(self, chunk_24k: bytes) -> None:
        payload = base64.b64encode(pcm16_to_ulaw(self.downlink.process(chunk_24k))).decode()
        await self._send({"event": "media", "streamSid": self.sid, "media": {"payload": payload}})
        if self.new_turn:  # time when the first audio of this reply plays out at Twilio
            self.new_turn = False
            await self.mark(f"reply-{self._n}")
            self._n += 1

    async def mark(self, name: str) -> None:
        self.marks[name] = time.monotonic()
        await self._send({"event": "mark", "streamSid": self.sid, "mark": {"name": name}})

    async def on_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind in ("interrupted", "flush"):
            await self._send({"event": "clear", "streamSid": self.sid})
            self.new_turn = True
        elif kind == "turn_complete":
            self.new_turn = True
        elif kind == "agent_hangup":
            await self.mark("goodbye")

    def on_mark(self, name: str) -> None:
        sent = self.marks.pop(name, None)
        if name == "goodbye":
            self.goodbye_played.set()
        elif sent is not None:
            ms = round((time.monotonic() - sent) * 1000)
            self.playout_ms.append(ms)
            log.info("twilio_playout_ms=%d mark=%s stream=%s", ms, name, self.sid)
            if self.session is not None:
                self.session.trace.event("twilio_playout", mark=name, ms=ms)


@router.websocket("/ws/twilio/{call_id}")
async def twilio_ws(websocket: WebSocket, call_id: str) -> None:
    await websocket.accept()
    try:
        start = await asyncio.wait_for(_wait_for_start(websocket), START_TIMEOUT_S)
    except (TimeoutError, WebSocketDisconnect):
        log.warning("twilio stream for %s never started", call_id)
        return
    params = start.get("customParameters") or {}
    if not twilio.check_token(call_id, params.get("token")):
        log.warning("twilio stream for %s rejected: bad or reused token", call_id)
        await websocket.close(code=4403)
        return
    leg = TwilioLeg(websocket, start["streamSid"])
    try:
        live_call = await LiveCall.open(call_id, leg.send_audio, leg.on_event)
    except CallNotFound as exc:
        log.warning("twilio stream for %s: %s", call_id, exc)
        await websocket.close(code=4404)
        return
    session = leg.session = live_call.session
    session.trace.event("caller_connected", line="twilio", stream=leg.sid,
                        call_sid=start.get("callSid"))  # fmt: skip
    run_task = asyncio.create_task(live_call.run(), name=f"call-{call_id}")
    read_task = asyncio.create_task(_read_twilio(websocket, leg), name=f"twilio-{call_id}")
    try:
        await asyncio.wait([run_task, read_task], return_when=asyncio.FIRST_COMPLETED)
        if "goodbye" in leg.marks and not read_task.done():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(leg.goodbye_played.wait(), GOODBYE_PLAYOUT_S)
    finally:
        session.close()
        read_task.cancel()
        try:
            await asyncio.wait_for(run_task, timeout=SHUTDOWN_GRACE_S)
        except TimeoutError:
            log.warning("session %s did not stop within %.0fs", call_id, SHUTDOWN_GRACE_S)
        except Exception:
            log.exception("session task for %s failed", call_id)
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await read_task
        session.trace.event("twilio_summary", playout_ms=leg.playout_ms)
        if websocket.client_state == WebSocketState.CONNECTED:
            with contextlib.suppress(Exception):
                await websocket.close()  # ends <Connect>; the TwiML ends and Twilio hangs up


async def _wait_for_start(websocket: WebSocket) -> dict[str, Any]:
    while True:
        message = json.loads(await websocket.receive_text())
        if message.get("event") == "start":
            return {**message.get("start", {}), "streamSid": message.get("streamSid")
                    or message.get("start", {}).get("streamSid")}  # fmt: skip


async def _read_twilio(websocket: WebSocket, leg: TwilioLeg) -> None:
    try:
        while True:
            message = json.loads(await websocket.receive_text())
            event = message.get("event")
            if event == "media":
                media = message.get("media", {})
                if media.get("track", "inbound") == "inbound":
                    pcm8k = ulaw_to_pcm16(base64.b64decode(media["payload"]))
                    leg.session.push_audio(leg.uplink.process(pcm8k))
            elif event == "mark":
                leg.on_mark(message.get("mark", {}).get("name", ""))
            elif event == "stop":
                leg.session.trace.event("caller_disconnected", reason="twilio stop")
                return
    except WebSocketDisconnect as exc:
        leg.session.trace.event("caller_disconnected", code=exc.code)
