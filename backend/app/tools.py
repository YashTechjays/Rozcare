"""Tool implementations called by the Live agent (declarations in app/live/tool_specs.py).

Every tool returns quickly with a small JSON-able dict: slow work (Freshdesk) is started in the
background. Every call writes an ``audit`` row with its latency and publishes a console event.
Safety rules enforced here, not only in the prompt:
- write tools refuse entries the elder has not confirmed after read-back;
- alert levels come from the rules engine, never from the model's ``level`` argument;
- visits are created as ``pending_approval`` and the agent is told they are not booked.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app import rules_engine
from app.background import spawn
from app.config import Settings
from app.events import bus
from app.integrations import ticket_sync
from app.integrations.freshdesk import FreshdeskClient
from app.integrations.notify import notify_family as record_family_notification
from app.store import Store

log = logging.getLogger("rozcare.tools")

SEVERITIES = {"mild", "moderate", "severe"}
BP_WORDS = ("bp", "blood pressure", "pressure")
NOT_CONFIRMED = {
    "status": "not_logged",
    "error": "Not confirmed. Read the entry back in one short sentence, ask 'Sahi hai?', and "
    "call again with elder_confirmed=true only after they say yes.",
}


@dataclass
class ToolContext:
    store: Store
    freshdesk: FreshdeskClient
    settings: Settings
    elder: dict[str, Any]
    call_id: str
    care_manager: dict[str, Any] = field(default_factory=dict)
    request_end: Callable[[str], None] = lambda summary: None
    now: Callable[[], datetime] = lambda: datetime.now(UTC)

    @property
    def manager_name(self) -> str:
        return self.care_manager.get("spoken_name") or "the care manager"


ToolFn = Callable[..., Awaitable[dict[str, Any]]]


async def dispatch(ctx: ToolContext, name: str, args: dict[str, Any] | None) -> dict[str, Any]:
    """Run one tool call; never raises (errors are returned to the model as data)."""
    args = dict(args or {})
    started = time.perf_counter()
    fn = TOOLS.get(name)
    try:
        if fn is None:
            result: dict[str, Any] = {"status": "error", "error": f"unknown tool {name}"}
        else:
            result = await fn(ctx, **args)
    except (TypeError, ValueError) as exc:
        result = {"status": "error", "error": f"bad arguments: {exc}"}
    except Exception as exc:  # a broken tool must not kill the call
        log.exception("tool %s failed", name)
        result = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
    latency_ms = round((time.perf_counter() - started) * 1000)
    await ctx.store.add_audit(
        {
            "call_id": ctx.call_id,
            "elder_id": ctx.elder["id"],
            "tool": name,
            "args": args,
            "result": result,
            "latency_ms": latency_ms,
        }
    )
    bus.publish(
        "tool.called",
        call_id=ctx.call_id,
        tool=name,
        args=args,
        result=result,
        latency_ms=latency_ms,
    )
    return result


# --- read tools -------------------------------------------------------------------------------


async def get_care_plan(ctx: ToolContext) -> dict[str, Any]:
    plan = ctx.elder.get("care_plan", {})
    today = await _today_entries(ctx)
    return {
        "name": ctx.elder["name"],
        "medicines": [
            {"name": m["name"], "dose": m["dose"], "times": m["times"]}
            for m in plan.get("medicines", [])
        ],
        "conditions": plan.get("conditions", []),
        "contacts": [
            {"name": c["name"], "relation": c["relation"]} for c in ctx.elder.get("contacts", [])
        ],
        "care_manager": ctx.manager_name,
        "already_logged_today": [{"type": e["type"], **e["value"]} for e in today],
    }


async def check_rules(ctx: ToolContext) -> dict[str, Any]:
    result = await _evaluate(ctx)
    out = {"level": result.level, "rule_id": result.rule_id, "reason": result.reason}
    if result.level != "green":
        out["next"] = "Call raise_alert now, then tell the elder who will call back and by when."
    bus.publish("rules.checked", call_id=ctx.call_id, **out)
    return out


# --- write tools ------------------------------------------------------------------------------


async def log_dose(
    ctx: ToolContext, medicine: str, taken: bool, time: str, elder_confirmed: bool
) -> dict[str, Any]:
    if not elder_confirmed:
        return NOT_CONFIRMED
    med = _match_medicine(ctx.elder, medicine)
    value = {
        "medicine": med["name"] if med else medicine,
        "taken": bool(taken),
        "time": time,
        "medicine_class": med["medicine_class"] if med else "unknown",
    }
    entry = await _log(ctx, "dose", value)
    return {"status": "logged", "entry_id": entry["id"], **value}


async def log_symptom(
    ctx: ToolContext, symptom: str, since: str, severity: str, elder_confirmed: bool
) -> dict[str, Any]:
    if not elder_confirmed:
        return NOT_CONFIRMED
    severity = severity.lower().strip()
    if severity not in SEVERITIES:
        raise ValueError(f"severity must be one of {sorted(SEVERITIES)}")
    entry = await _log(ctx, "symptom", {"symptom": symptom, "since": since, "severity": severity})
    return {"status": "logged", "entry_id": entry["id"], "next": "Call check_rules now."}


async def log_mood(
    ctx: ToolContext, mood_word: str, score: int, elder_confirmed: bool
) -> dict[str, Any]:
    if not elder_confirmed:
        return NOT_CONFIRMED
    score = int(score)
    if not 1 <= score <= 5:
        raise ValueError("score must be 1-5")
    entry = await _log(ctx, "mood", {"mood_word": mood_word, "score": score})
    return {"status": "logged", "entry_id": entry["id"]}


async def undo_last_action(ctx: ToolContext) -> dict[str, Any]:
    entries = [e for e in await ctx.store.care_log_for_call(ctx.call_id) if not e.get("undone")]
    if not entries:
        return {"status": "nothing_to_undo"}
    last = entries[-1]
    await ctx.store.update_care_log(last["id"], undone=True)
    bus.publish("care_log.undone", call_id=ctx.call_id, entry_id=last["id"], entry=last)
    return {"status": "undone", "type": last["type"], **last["value"]}


async def raise_alert(ctx: ToolContext, level: str, reason: str) -> dict[str, Any]:
    result = await _evaluate(ctx)
    if result.level == "green":
        return {
            "status": "not_raised",
            "error": "The rules engine found nothing to alert on. Do not tell the elder an alert "
            "was raised.",
        }
    existing = [
        a
        for a in await ctx.store.list_alerts(call_id=ctx.call_id)
        if a["rule_id"] == result.rule_id
    ]
    if existing:
        alert = existing[0]
    else:
        callback_by = _callback_time(ctx, result.level)
        alert = await ctx.store.create_alert(
            {
                "elder_id": ctx.elder["id"],
                "call_id": ctx.call_id,
                "level": result.level,  # from the rules engine, not from the model
                "rule_id": result.rule_id,
                "reason": result.reason,
                "agent_reason": reason,
                "agent_level": level,
                "callback_by": callback_by,
                "sync_status": "pending" if ctx.freshdesk.enabled else "disabled",
            }
        )
        bus.publish("alert.created", call_id=ctx.call_id, alert=alert)
        ticket_sync.start_alert_ticket(ctx.store, ctx.freshdesk, alert["id"])
    return {
        "status": "raised",
        "alert_id": alert["id"],
        "level": alert["level"],
        "rule_id": alert["rule_id"],
        "callback_by": alert["callback_by"],
        "care_manager": ctx.manager_name,
        "say": f"Tell the elder {ctx.manager_name} will call by {alert['callback_by']}. "
        "Do not promise anything else.",
    }


async def request_visit(ctx: ToolContext, kind: str, proposed_time: str) -> dict[str, Any]:
    alerts = await ctx.store.list_alerts(call_id=ctx.call_id)
    visit = await ctx.store.create_visit(
        {
            "elder_id": ctx.elder["id"],
            "call_id": ctx.call_id,
            "alert_id": alerts[0]["id"] if alerts else None,
            "kind": kind,
            "proposed_time": proposed_time,
            "sync_status": "pending" if ctx.freshdesk.enabled else "disabled",
        }
    )
    bus.publish("visit.created", call_id=ctx.call_id, visit=visit)
    spawn(
        ticket_sync.note_visit_requested(ctx.store, ctx.freshdesk, visit["id"]),
        name=f"visit-note-{visit['id']}",
    )
    return {
        "status": "pending_approval",
        "visit_id": visit["id"],
        "say": f"Tell the elder you have asked {ctx.manager_name} about a {kind}. It is not "
        "booked until she approves it. Never say it is booked or that someone is coming.",
    }


async def notify_family(ctx: ToolContext, text: str) -> dict[str, Any]:
    note = await record_family_notification(ctx.store, ctx.elder, ctx.call_id, text, "agent")
    return {"status": "recorded", "to": note["to"]}


async def end_call(ctx: ToolContext, summary: str) -> dict[str, Any]:
    await ctx.store.update_call(ctx.call_id, summary=summary)
    ctx.request_end(summary)
    return {"status": "ending", "say": "Say a short, warm goodbye now."}


TOOLS: dict[str, ToolFn] = {
    "get_care_plan": get_care_plan,
    "log_dose": log_dose,
    "log_symptom": log_symptom,
    "log_mood": log_mood,
    "check_rules": check_rules,
    "raise_alert": raise_alert,
    "request_visit": request_visit,
    "notify_family": notify_family,
    "undo_last_action": undo_last_action,
    "end_call": end_call,
}


# --- helpers ----------------------------------------------------------------------------------


async def _log(ctx: ToolContext, kind: str, value: dict[str, Any]) -> dict[str, Any]:
    entry = await ctx.store.add_care_log(ctx.elder["id"], ctx.call_id, kind, value)
    bus.publish("care_log.created", call_id=ctx.call_id, entry=entry)
    return entry


async def _evaluate(ctx: ToolContext) -> rules_engine.RuleResult:
    entries = await ctx.store.list_care_log(ctx.elder["id"])
    return rules_engine.evaluate(entries, ctx.now(), tz=ctx.settings.timezone)


async def _today_entries(ctx: ToolContext) -> list[dict[str, Any]]:
    zone = ZoneInfo(ctx.settings.timezone)
    today = ctx.now().astimezone(zone).date()
    return [
        e
        for e in await ctx.store.list_care_log(ctx.elder["id"])
        if not e.get("undone") and datetime.fromisoformat(e["at"]).astimezone(zone).date() == today
    ]


def _match_medicine(elder: dict[str, Any], spoken: str) -> dict[str, Any] | None:
    """Map what the agent passed to a care-plan medicine (name first, then 'BP tablet')."""
    meds = elder.get("care_plan", {}).get("medicines", [])
    text = spoken.lower()
    for med in meds:
        name = med["name"].lower()
        if name in text or text in name:
            return med
    if any(word in text for word in BP_WORDS):
        return next((m for m in meds if m["medicine_class"] == "antihypertensive"), None)
    return None


def _callback_time(ctx: ToolContext, level: str) -> str:
    minutes = (
        ctx.settings.callback_minutes_red if level == "red" else ctx.settings.callback_minutes_amber
    )
    due = ctx.now().astimezone(ZoneInfo(ctx.settings.timezone)) + timedelta(minutes=minutes)
    due = due.replace(second=0, microsecond=0)
    due += timedelta(minutes=(15 - due.minute % 15) % 15)  # round up to a quarter hour
    return due.strftime("%-I:%M %p")
