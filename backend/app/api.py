"""REST + Server-Sent Events API for the care console and the elder call page."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from app import calls as call_service
from app.background import spawn
from app.calltrace import trace_dir
from app.config import get_settings
from app.events import bus
from app.integrations import ticket_sync, twilio
from app.profile import clean_profile, history
from app.store import get_store, now_iso

router = APIRouter(prefix="/api")

SSE_HEARTBEAT_S = 15.0


# --- config & elders --------------------------------------------------------------------------


@router.get("/config")
async def config() -> dict[str, Any]:
    s = get_settings()
    fd = ticket_sync.get_freshdesk()
    return {
        "live_model": s.gemini_live_model,
        "provider_name": s.provider_name,
        "ticketing_provider": fd.provider,
        "ticketing_enabled": fd.enabled,
        "ticketing_label": fd.label,
        "freshdesk_enabled": fd.enabled,  # older names, same meaning
        "freshdesk_domain": getattr(fd, "domain", None) or None,
        "store_backend": s.store_backend,
        "phone_calls_enabled": twilio.enabled(s),
        "cost_rates": {
            "audio_in_usd_per_min": s.rate_audio_in_usd_per_min,
            "audio_out_usd_per_min": s.rate_audio_out_usd_per_min,
            "telephony_inr_per_min": s.rate_telephony_inr_per_min,
            "inr_per_usd": s.inr_per_usd,
        },
    }


@router.get("/elders")
async def list_elders() -> list[dict[str, Any]]:
    store = get_store()
    elders = await store.list_elders()
    calls_today = [c for c in await store.list_calls() if _is_today(c["started_at"])]
    alerts_open = [a for a in await store.list_alerts(state="open") if _is_today(a["created_at"])]
    out = []
    for elder in elders:
        mine = [c for c in calls_today if c["elder_id"] == elder["id"]]
        out.append(
            {
                "id": elder["id"],
                "name": elder["name"],
                "age": elder["age"],
                "city": elder["city"],
                "language": elder["language"],
                "call_window": elder["call_window"],
                "status": _elder_status(elder["id"], mine, alerts_open),
                "last_call_id": mine[0]["id"] if mine else None,
            }
        )
    return out


@router.get("/elders/{elder_id}")
async def get_elder(elder_id: str) -> dict[str, Any]:
    elder = await get_store().get_elder(elder_id)
    if elder is None:
        raise HTTPException(404, "elder not found")
    return elder


@router.get("/elders/{elder_id}/history")
async def elder_history(elder_id: str) -> dict[str, Any]:
    """What the dashboard shows beside the profile: symptoms, mood, doses and learned notes."""
    store = get_store()
    if await store.get_elder(elder_id) is None:
        raise HTTPException(404, "elder not found")
    return await history(store, elder_id, get_settings().timezone)


@router.put("/elders/{elder_id}/profile")
async def put_profile(elder_id: str, body: dict[str, Any]) -> dict[str, Any]:
    store = get_store()
    elder = await store.get_elder(elder_id)
    if elder is None:
        raise HTTPException(404, "elder not found")
    elder["profile"] = clean_profile(body)
    await store.put_elder(elder)
    return elder["profile"]


# --- calls ------------------------------------------------------------------------------------


class NewCall(BaseModel):
    elder_id: str
    language: Literal["hi", "en"] | None = None
    channel: Literal["web", "phone"] = "web"


@router.post("/calls", status_code=201)
async def create_call(body: NewCall) -> dict[str, Any]:
    try:
        return await call_service.create_call(body.elder_id, body.language, body.channel)
    except call_service.CallNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


class PhoneCall(BaseModel):
    elder_id: str
    to: str | None = None  # default TWILIO_TEST_TO; must be in TWILIO_ALLOWED_TO
    language: Literal["hi", "en"] | None = None


@router.post("/calls/phone", status_code=201)
async def start_phone_call(body: PhoneCall) -> dict[str, Any]:
    """Ring a phone through Twilio; the call's audio streams back to /ws/twilio/{call_id}."""
    settings = get_settings()
    if not twilio.enabled(settings):
        raise HTTPException(503, "phone calls are not configured on this server")
    try:
        call = await call_service.create_call(body.elder_id, body.language, "phone")
    except call_service.CallNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    try:
        placed = await twilio.place_call(settings, call["id"], body.to or settings.twilio_test_to)
    except twilio.TwilioError as exc:
        await get_store().update_call(call["id"], status="no_answer")
        bus.publish("call.updated", call_id=call["id"], status="no_answer")
        raise HTTPException(502, str(exc)) from exc
    return {**call, "twilio": placed}


@router.get("/calls")
async def list_calls() -> list[dict[str, Any]]:
    store = get_store()
    names = {e["id"]: e["name"] for e in await store.list_elders()}
    return [
        {
            "id": c["id"],
            "elder_id": c["elder_id"],
            "elder_name": names.get(c["elder_id"], c["elder_id"]),
            "channel": c["channel"],
            "status": c["status"],
            "started_at": c["started_at"],
            "ended_at": c["ended_at"],
            "quality": c.get("quality"),
            "cost_inr": c.get("cost_inr"),
        }
        for c in (await store.list_calls())[:50]
    ]


@router.get("/calls/{call_id}")
async def get_call(call_id: str) -> dict[str, Any]:
    store = get_store()
    call = await store.get_call(call_id)
    if call is None:
        raise HTTPException(404, "call not found")
    session = call_service.ACTIVE.get(call_id)
    if session is not None:  # live call: transcript and latency from memory
        call["turns"] = list(session.transcript)
        call["latency_turns"] = [r.as_dict() for r in session.timer.records]
        call["quality"] = session.timer.summary() | {"dropped_frames": session.dropped_frames}
    elder = await store.get_elder(call["elder_id"]) or {}
    entries = await store.care_log_for_call(call_id)
    alerts = await store.list_alerts(call_id=call_id)
    visits = await store.list_visits(call_id=call_id)
    notes = await store.list_notifications(call_id=call_id)
    audit = await store.list_audit(call_id)
    fd = ticket_sync.get_freshdesk()
    for a in alerts:
        a["ticket_url"] = fd.ticket_url(a.get("freshdesk_ticket_id"))
    return {
        "call": call,
        "elder": {"id": elder.get("id"), "name": elder.get("name"), "city": elder.get("city")},
        "live": session is not None,
        "alerts": alerts,
        "visits": visits,
        "timeline": _timeline(call, entries, alerts, visits, notes, audit, fd),
        "trace": _trace_files(call_id),
    }


TRACE_FILES = {"trace": "trace.jsonl", "caller": "caller.wav", "agent": "agent.wav"}
WAV_HEADER_BYTES = 44  # a WAV this size holds no audio; do not offer it


def _trace_files(call_id: str) -> dict[str, str]:
    """Which debug files exist for this call, as download URLs."""
    folder = trace_dir(get_settings().log_dir, call_id)
    return {
        kind: f"/api/calls/{call_id}/trace/{kind}"
        for kind, name in TRACE_FILES.items()
        if (folder / name).is_file() and (folder / name).stat().st_size > WAV_HEADER_BYTES
    }


@router.get("/calls/{call_id}/trace/{kind}")
async def get_call_trace(call_id: str, kind: Literal["trace", "caller", "agent"]) -> FileResponse:
    """Download a call's full debug trace (JSON lines) or one side of its audio (WAV)."""
    name = TRACE_FILES[kind]
    path = trace_dir(get_settings().log_dir, call_id) / name
    if not path.is_file():
        raise HTTPException(404, f"no {kind} file for this call (tracing off or not recorded)")
    media = "application/x-ndjson" if name.endswith(".jsonl") else "audio/wav"
    return FileResponse(path, media_type=media, filename=f"{call_id}-{name}")


# --- alert queue & approvals ------------------------------------------------------------------


@router.get("/alerts")
async def list_alerts() -> list[dict[str, Any]]:
    store = get_store()
    names = {e["id"]: e["name"] for e in await store.list_elders()}
    fd = ticket_sync.get_freshdesk()
    out = []
    for alert in await store.list_alerts():
        if alert["state"] != "open" and not _is_today(alert["created_at"]):
            continue
        alert["elder_name"] = names.get(alert["elder_id"], alert["elder_id"])
        alert["ticket_url"] = fd.ticket_url(alert.get("freshdesk_ticket_id"))
        alert["visits"] = await store.list_visits(alert_id=alert["id"])
        out.append(alert)
    return out


class Decision(BaseModel):
    decision: Literal["approve", "reject"]


@router.post("/visits/{visit_id}/decision")
async def decide_visit(visit_id: str, body: Decision) -> dict[str, Any]:
    store = get_store()
    visit = await store.get_visit(visit_id)
    if visit is None:
        raise HTTPException(404, "visit not found")
    if visit["state"] != "pending_approval":
        raise HTTPException(409, f"visit is already {visit['state']}")
    manager = await store.get_care_manager() or {"name": "Care manager"}
    state = "approved" if body.decision == "approve" else "rejected"
    visit = await store.update_visit(
        visit_id, state=state, approved_by=manager["name"], approved_at=now_iso()
    )
    bus.publish("visit.updated", call_id=visit["call_id"], visit_id=visit_id, state=state)
    spawn(
        ticket_sync.note_visit_decision(store, ticket_sync.get_freshdesk(), visit_id),
        name=f"visit-decision-{visit_id}",
    )
    _inform_live_call(visit, manager, state)
    return visit


@router.post("/alerts/sync-crm")
async def sync_crm() -> dict[str, Any]:
    """Pull ticket status from the CRM now (it also runs every CRM_PULL_INTERVAL_S)."""
    changed = await ticket_sync.pull_ticket_updates(get_store(), ticket_sync.get_ticket_client())
    return {"changed": [{"id": a["id"], "state": a["state"], "crm_status": a.get("crm_status")}
                        for a in changed]}  # fmt: skip


@router.post("/alerts/{alert_id}/decision")
async def decide_alert(alert_id: str, body: Decision) -> dict[str, Any]:
    store = get_store()
    alert = await store.get_alert(alert_id)
    if alert is None:
        raise HTTPException(404, "alert not found")
    if alert["state"] != "open":
        raise HTTPException(409, f"alert is already {alert['state']}")
    manager = await store.get_care_manager() or {"name": "Care manager"}
    state = "approved" if body.decision == "approve" else "rejected"
    alert = await store.update_alert(
        alert_id, state=state, decided_by=manager["name"], decided_at=now_iso()
    )
    bus.publish("alert.updated", call_id=alert["call_id"], alert_id=alert_id, state=state)
    spawn(
        ticket_sync.note_alert_decision(store, ticket_sync.get_freshdesk(), alert_id),
        name=f"alert-decision-{alert_id}",
    )
    return alert


@router.post("/alerts/{alert_id}/retry-sync")
async def retry_alert_sync(alert_id: str) -> dict[str, Any]:
    store = get_store()
    alert = await store.get_alert(alert_id)
    if alert is None:
        raise HTTPException(404, "alert not found")
    if alert.get("freshdesk_ticket_id"):
        return alert
    alert = await store.update_alert(alert_id, sync_status="pending", sync_error=None)
    ticket_sync.start_alert_ticket(store, ticket_sync.get_freshdesk(), alert_id)
    return alert


# --- live events (SSE) ------------------------------------------------------------------------


@router.get("/events")
async def events(request: Request) -> StreamingResponse:
    async def stream() -> AsyncIterator[str]:
        queue = bus.subscribe()
        try:
            yield "retry: 2000\n\n"
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=SSE_HEARTBEAT_S)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                yield f"id: {event['id']}\ndata: {json.dumps(event, default=str)}\n\n"
        finally:
            bus.unsubscribe(queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --- helpers ----------------------------------------------------------------------------------


def _is_today(iso: str) -> bool:
    zone = ZoneInfo(get_settings().timezone)
    return (
        datetime.fromisoformat(iso).astimezone(zone).date()
        == datetime.now(UTC).astimezone(zone).date()
    )


def _elder_status(elder_id: str, calls_today: list[dict], alerts_open: list[dict]) -> str:
    if elder_id in {c["elder_id"] for c in calls_today if c["status"] == "in_progress"}:
        return "in_call"
    if any(a["elder_id"] == elder_id for a in alerts_open):
        return "alert"
    statuses = {c["status"] for c in calls_today}
    if "completed" in statuses:
        return "done"
    if statuses & {"no_answer", "dropped"}:
        return "no_answer"
    return "scheduled"


def _inform_live_call(visit: dict[str, Any], manager: dict[str, Any], state: str) -> None:
    session = call_service.ACTIVE.get(visit["call_id"])
    if session is None:
        return
    who = manager.get("spoken_name") or manager.get("name") or "The care manager"
    if state == "approved":
        text = (
            f"[Update from the care manager: {who} approved the {visit['kind']} "
            f"({visit['proposed_time']}). Tell the elder briefly that it is approved and {who} "
            "will call to confirm the exact time.]"
        )
    else:
        text = (
            f"[Update from the care manager: {who} did not approve the {visit['kind']} for now. "
            f"Tell the elder gently that {who} will call to talk about it.]"
        )
    session.inform(text)


def _timeline(call, entries, alerts, visits, notes, audit, fd) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = [
        {"at": t["t"], "kind": "turn", "speaker": t["speaker"], "text": t["text"]}
        for t in call.get("turns", [])
        if "t" in t
    ]
    labels = {
        "dose": "Dose logged after read-back",
        "symptom": "Symptom logged",
        "mood": "Mood logged",
    }
    for e in entries:
        if e["type"] not in labels:  # notes are background, not part of the call timeline
            continue
        items.append(
            {
                "at": e["at"],
                "kind": "care_log",
                "text": f"{labels[e['type']]}: {_describe(e['type'], e['value'])}",
                "undone": e.get("undone", False),
            }
        )
    for a in audit:
        if a["tool"] == "check_rules":
            r = a["result"]
            items.append(
                {
                    "at": a["at"],
                    "kind": "rules",
                    "text": f"Rules checked: {r.get('level')}"
                    + (f" ({r['rule_id']} — {r['reason']})" if r.get("rule_id") else ""),
                    "level": r.get("level"),
                }
            )
    for a in alerts:
        items.append(
            {
                "at": a["created_at"],
                "kind": "alert",
                "id": a["id"],
                "level": a["level"],
                "text": f"{a['level'].upper()} alert · {a['rule_id']} · {a['reason']}",
                "ticket_id": a.get("freshdesk_ticket_id"),
                "ticket_number": a.get("ticket_number") or a.get("freshdesk_ticket_id"),
                "ticket_provider": fd.provider,
                "ticket_url": fd.ticket_url(a.get("freshdesk_ticket_id")),
                "sync_status": a.get("sync_status"),
                "state": a["state"],
            }
        )
    for v in visits:
        items.append(
            {
                "at": v["created_at"],
                "kind": "visit",
                "id": v["id"],
                "text": f"{v['kind'].capitalize()} requested for {v['proposed_time']}",
                "state": v["state"],
                "sync_status": v.get("sync_status"),
            }
        )
    for n in notes:
        what = "Family summary" if n.get("kind") == "family_summary" else "Family notified"
        items.append(
            {
                "at": n["sent_at"],
                "kind": "notification",
                "text": f"{what} → {n.get('to_name') or n['to']}: {n['text']}",
            }
        )
    return sorted(items, key=lambda i: i["at"])


def _describe(kind: str, value: dict[str, Any]) -> str:
    if kind == "dose":
        taken = "taken" if value.get("taken") else "NOT taken"
        return f"{value.get('medicine')} ({value.get('time')}) {taken}"
    if kind == "symptom":
        since = str(value.get("since") or "").removeprefix("since ")
        return f"{value.get('symptom')}, {value.get('severity')}, since {since}"
    return f"{value.get('mood_word')} ({value.get('score')}/5)"


# --- scripted test calls (P1 test page) -------------------------------------------------------

SCENARIOS_FILE = Path(__file__).parent / "test_scenarios.json"


class TestRunUpdate(BaseModel):
    call_id: str | None = None
    checks: dict[str, bool | None] = {}
    notes: str = ""
    # Measured results for a call that is not in this store (e.g. a scripted run against an
    # isolated test backend): same shape as the auto-filled fields. Kept when omitted.
    measured: dict[str, Any] | None = None


@router.get("/tests")
async def list_tests() -> list[dict[str, Any]]:
    store = get_store()
    scenarios = json.loads(SCENARIOS_FILE.read_text(encoding="utf-8"))
    runs = {r["id"]: r for r in await store.list_test_runs()}
    out = []
    for sc in scenarios:
        run = runs.get(sc["id"])
        auto = await _auto_checks(run["call_id"]) if run and run.get("call_id") else None
        if auto is None and run:
            auto = run.get("measured")
        out.append({**sc, "run": run, "auto": auto})
    return out


@router.put("/tests/{test_id}")
async def update_test(test_id: str, body: TestRunUpdate) -> dict[str, Any]:
    scenarios = {s["id"] for s in json.loads(SCENARIOS_FILE.read_text(encoding="utf-8"))}
    if test_id not in scenarios:
        raise HTTPException(404, "unknown test")
    store = get_store()
    run = {"id": test_id, **body.model_dump(), "updated_at": now_iso()}
    if body.measured is None:  # an edit from the /tests page: keep the scripted measurements
        previous = {r["id"]: r for r in await store.list_test_runs()}.get(test_id) or {}
        run["measured"] = previous.get("measured")
    await store.put_test_run(run)
    return run


async def _auto_checks(call_id: str) -> dict[str, Any] | None:
    store = get_store()
    call = await store.get_call(call_id)
    if call is None:
        return None
    quality = call.get("quality") or {}
    alerts = await store.list_alerts(call_id=call_id)
    doses = [
        f"{e['value'].get('medicine')} ({e['value'].get('time')})"
        for e in await store.care_log_for_call(call_id)
        if e["type"] == "dose" and not e.get("undone")
    ]
    return {
        "ttfa_median_ms": quality.get("ttfa_median_ms"),
        "ttfa_p90_ms": quality.get("ttfa_p90_ms"),
        "barge_ins": quality.get("barge_ins"),
        "alerts": [f"{a['level']} {a['rule_id']}" for a in alerts],
        "ticket_created": any(a.get("freshdesk_ticket_id") for a in alerts),
        "doses_logged": doses,
    }
