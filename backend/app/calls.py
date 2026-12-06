"""Call lifecycle: wires a CallSession to the elder's record, the tools, the store and the
console's event stream, and persists the call's transcript, latency and cost when it ends."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app import tools
from app.background import spawn
from app.calltrace import open_trace
from app.config import Settings, get_settings
from app.events import bus
from app.integrations.notify import family_summary, notify_family
from app.integrations.ticket_sync import get_freshdesk
from app.live.prompts import build_system_prompt
from app.live.session import AudioSink, CallSession, EventSink
from app.metrics import REPLY_SOURCES, estimate_cost_inr
from app.profile import briefing, history
from app.store import Store, get_store, now_iso

log = logging.getLogger("rozcare.calls")

# call_id -> live session, for the console (live transcript) and approvals pushed mid-call
ACTIVE: dict[str, CallSession] = {}


class CallNotFound(LookupError):
    pass


async def create_call(elder_id: str, language: str | None, channel: str = "web") -> dict:
    store = get_store()
    elder = await store.get_elder(elder_id)
    if elder is None:
        raise CallNotFound(f"no elder {elder_id}")
    call = await store.create_call(elder_id, channel, language or elder.get("language", "hi"))
    bus.publish("call.updated", call_id=call["id"], elder_id=elder_id, status=call["status"])
    return call


class LiveCall:
    def __init__(
        self,
        store: Store,
        settings: Settings,
        call: dict[str, Any],
        elder: dict[str, Any],
        session: CallSession,
        ctx: tools.ToolContext,
    ) -> None:
        self.store = store
        self.settings = settings
        self.call = call
        self.elder = elder
        self.session = session
        self.ctx = ctx

    @classmethod
    async def open(
        cls,
        call_id: str,
        on_audio: AudioSink,
        on_event: EventSink,
        language: str | None = None,
        *,
        store: Store | None = None,
        settings: Settings | None = None,
        **session_kwargs: Any,
    ) -> LiveCall:
        store = store or get_store()
        settings = settings or get_settings()
        call = await store.get_call(call_id)
        if call is None:
            raise CallNotFound(f"no call {call_id}")
        if call["status"] != "ringing":
            raise CallNotFound(f"call {call_id} is already {call['status']}")
        elder = await store.get_elder(call["elder_id"])
        if elder is None:
            raise CallNotFound(f"no elder {call['elder_id']}")
        manager = await store.get_care_manager() or {}
        language = language or call["language"]
        local_now = datetime.now(UTC).astimezone(ZoneInfo(settings.timezone))
        background = briefing(elder, await history(store, elder["id"], settings.timezone))

        ctx = tools.ToolContext(
            store=store,
            freshdesk=get_freshdesk(),
            settings=settings,
            elder=elder,
            call_id=call_id,
            care_manager=manager,
        )

        trace = open_trace(
            settings.log_dir,
            call_id,
            enabled=settings.call_trace,
            audio=settings.call_trace_audio,
        )
        trace.event(
            "call_open",
            call=call,
            elder_id=elder["id"],
            elder_name=elder.get("name"),
            language=language,
            care_manager=manager.get("name"),
            local_time=local_now.isoformat(),
        )

        async def run_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
            return await tools.dispatch(ctx, name, args)

        async def relay(event: dict[str, Any]) -> None:
            _publish_session_event(call_id, event)
            await on_event(event)

        session = CallSession(
            call_id,
            language,
            on_audio=on_audio,
            on_event=relay,
            settings=settings,
            system_prompt=build_system_prompt(
                settings.provider_name, language, elder, manager, local_now, background
            ),
            tool_runner=run_tool,
            trace=trace,
            **session_kwargs,
        )
        ctx.request_end = lambda _summary: session.request_end()
        ctx.speech = lambda: session.speech
        return cls(store, settings, call, elder, session, ctx)

    async def run(self) -> None:
        call_id = self.call["id"]
        ACTIVE[call_id] = self.session
        await self.store.update_call(call_id, status="in_progress", language=self.session.language)
        bus.publish(
            "call.updated", call_id=call_id, elder_id=self.elder["id"], status="in_progress"
        )
        try:
            await self.session.run()
        finally:
            ACTIVE.pop(call_id, None)
            try:
                await self._finish()
            finally:
                self.session.trace.close()

    async def _finish(self) -> None:
        call_id = self.call["id"]
        session = self.session
        try:  # entries the elder confirmed but the model never committed
            await tools.settle_staged(self.ctx)
        except Exception as exc:
            log.exception("call %s: settling staged entries failed", call_id)
            session.trace.error("settle_failed", exc)
        quality = session.summary or session.timer.summary()
        s = self.settings
        cost = estimate_cost_inr(
            quality["audio_in_s"],
            quality["audio_out_s"],
            # a phone call pays the carrier for the whole call; inbound audio spans it
            quality["audio_in_s"] if self.call.get("channel") == "phone" else 0.0,
            s.rate_audio_in_usd_per_min,
            s.rate_audio_out_usd_per_min,
            s.rate_telephony_inr_per_min,
            s.inr_per_usd,
        )
        status = "dropped" if session.failed else "completed"
        call = await self.store.update_call(
            call_id,
            status=status,
            ended_at=now_iso(),
            turns=session.transcript,
            latency_ms=[r.ttfa_ms for r in session.timer.records if r.source in REPLY_SOURCES],
            latency_turns=[r.as_dict() for r in session.timer.records],
            quality=quality,
            cost_inr=cost,
        )
        session.trace.event(
            "call_saved",
            status=status,
            cost_inr=cost,
            care_log=await self.store.care_log_for_call(call_id),
            alerts=await self.store.list_alerts(call_id=call_id),
        )
        bus.publish(
            "call.ended",
            call_id=call_id,
            elder_id=self.elder["id"],
            status=status,
            quality=quality,
            cost_inr=cost,
        )
        # Only when the elder actually spoke: a call that was answered and dropped at the
        # greeting must not tell the family "RozCare checked in with her today".
        if status == "completed" and any(t["speaker"] == "user" for t in session.transcript):
            spawn(self._family_summary(call), name=f"family-summary-{call_id}")

    async def _family_summary(self, call: dict[str, Any]) -> None:
        entries = await self.store.care_log_for_call(call["id"])
        alerts = await self.store.list_alerts(call_id=call["id"])
        text = await family_summary(self.settings, self.elder, call.get("summary"), entries, alerts)
        await notify_family(self.store, self.elder, call["id"], text, "family_summary")


def _publish_session_event(call_id: str, event: dict[str, Any]) -> None:
    kind = event.get("type")
    if kind == "transcript":
        bus.publish(
            "call.transcript", call_id=call_id, speaker=event["speaker"], text=event["text"]
        )
    elif kind == "latency":
        bus.publish(
            "call.latency", call_id=call_id, **{k: v for k, v in event.items() if k != "type"}
        )
    elif kind == "interrupted":
        bus.publish("call.barge_in", call_id=call_id)
    elif kind == "error":
        bus.publish("call.error", call_id=call_id, message=event.get("message"))
