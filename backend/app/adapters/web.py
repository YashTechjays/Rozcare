"""Browser call adapter: /ws/call/{call_id}. The call is created first with POST /api/calls.

Wire protocol (one WebSocket per call):
- binary frames, client -> server: PCM16 LE mono 16 kHz mic audio (20 ms frames)
- binary frames, server -> client: PCM16 LE mono 24 kHz agent audio
- text frames, client -> server: {"type": "end"} | {"type": "mute", "on": bool}
- text frames, server -> client: {"type": "ready" | "interrupted" | "turn_complete" |
  "transcript" | "latency" | "tool" | "agent_hangup" | "warning" | "error" | "closed", ...}
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import Any

from fastapi import APIRouter, WebSocket
from starlette.websockets import WebSocketDisconnect, WebSocketState

from app.calls import CallNotFound, LiveCall
from app.live.session import CallSession

log = logging.getLogger("rozcare.web")
router = APIRouter()

# After the caller hangs up, give the session this long to send its "closed" summary.
SHUTDOWN_GRACE_S = 3.0


@router.websocket("/ws/call/{call_id}")
async def call_ws(websocket: WebSocket, call_id: str, lang: str | None = None) -> None:
    await websocket.accept()

    async def send_audio(chunk: bytes) -> None:
        if websocket.client_state == WebSocketState.CONNECTED:
            await websocket.send_bytes(chunk)

    async def send_event(event: dict[str, Any]) -> None:
        if websocket.client_state == WebSocketState.CONNECTED:
            await websocket.send_text(json.dumps(event))

    try:
        live_call = await LiveCall.open(call_id, send_audio, send_event, lang)
    except CallNotFound as exc:
        await send_event({"type": "error", "message": str(exc)})
        await websocket.close(code=4404)
        return
    session = live_call.session
    session.trace.event("caller_connected", client=str(websocket.client), lang=lang)
    run_task = asyncio.create_task(live_call.run(), name=f"call-{call_id}")
    read_task = asyncio.create_task(_read_client(websocket, session), name=f"read-{call_id}")

    try:
        await asyncio.wait([run_task, read_task], return_when=asyncio.FIRST_COMPLETED)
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
        if websocket.client_state == WebSocketState.CONNECTED:
            with contextlib.suppress(Exception):
                await websocket.close()


async def _read_client(websocket: WebSocket, session: CallSession) -> None:
    """Forward mic audio and control messages until the client hangs up."""
    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                session.trace.event("caller_disconnected", code=message.get("code"))
                return
            if data := message.get("bytes"):
                session.push_audio(data)
            elif text := message.get("text"):
                if _handle_control(text, session):
                    return
    except WebSocketDisconnect as exc:
        session.trace.event("caller_disconnected", code=exc.code)
        return


def _handle_control(text: str, session: CallSession) -> bool:
    """Apply a control message. Returns True when the caller ended the call."""
    try:
        control = json.loads(text)
    except json.JSONDecodeError:
        log.warning("ignoring non-JSON control frame")
        session.trace.event("from_caller", raw=text[:500], error="not JSON")
        return False
    session.trace.event("from_caller", message=control)
    kind = control.get("type")
    if kind == "end":
        return True
    if kind == "mute":
        session.set_muted(bool(control.get("on")))
    return False
