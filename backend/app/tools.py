"""Tool implementations called by the Live agent (declarations in app/live/tool_specs.py).

Every tool returns quickly with a small JSON-able dict: slow work (Freshdesk) is started in the
background. Every call writes an ``audit`` row with its latency and publishes a console event.
Safety rules enforced here, not only in the prompt:
- read-back is a two-step protocol: the first write call only stages the entry; a second call
  commits it, and only if the agent has spoken since (the read-back) and the elder then answered
  without saying no (checked against the live transcript, not the model's own flag);
- alert levels come from the rules engine, never from the model's ``level`` argument;
- visits are created as ``pending_approval`` and the agent is told they are not booked.
"""

from __future__ import annotations

import asyncio
import logging
import re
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
from app.integrations.notify import notify_family as record_family_notification
from app.integrations.ticketing import TicketClient
from app.profile import NOTE_KINDS
from app.store import Store

log = logging.getLogger("rozcare.tools")

SEVERITIES = {"mild", "moderate", "severe"}
BP_WORDS = ("bp", "blood pressure", "pressure")
LOOK_WORDS = ("white", "pink", "yellow", "blue", "red", "green", "orange", "brown", "round", "oval",
              "capsule", "small", "big", "half")  # fmt: skip
# Possible-emergency symptoms (rule R-01) skip the read-back so the red alert is not delayed.
EMERGENCY_WORDS = (
    "fall", "fell", "chest pain", "breath", "unconscious", "faint",
    "gir", "seene", "saans", "behosh",
)  # fmt: skip
# A mild symptom with none of these words (a cold, tiredness, a mild cough) is saved at once: the
# agent's reply to it is the acknowledgement, and echoing it back is just annoying. Anything that
# could matter to the rules (dizziness, pain, breathing, falls) still gets a read-back.
RISKY_SYMPTOM_WORDS = (
    "chakkar", "dizz", "chest", "seene", "breath", "saans", "fall", "gir", "pain", "dard", "ache",
    "vomit", "ulti", "swell", "sujan", "bleed", "khoon", "faint", "behosh", "bukhar", "fever",
    "weak", "kamzori", "confus", "numb", "दर्द", "चक्कर", "बुखार", "उल्टी", "सूजन",
)  # fmt: skip
# The alert rules look for these English words ("dizziness", "fall", ...). Elders say "dizzy",
# "she fell", "seene mein dard", "चक्कर", so the server adds the rule word to what is saved: an
# alert never depends on which words the model happened to pass.
CANONICAL_SYMPTOMS = (
    ("dizziness", r"dizz|giddy|light[- ]?headed|chakkar|चक्कर"),
    ("fall", r"\bfell\b(?! asleep)|\bfallen\b|\bfall\b(?! asleep)|\bgir (gay|gai)|गिर"),
    ("chest pain", r"seene.{0,15}(dard|pain)|सीने.{0,15}दर्द|chest.{0,10}(pain|tight|heavy)"),
    (
        "breathlessness",
        r"breathless|short of breath|can'?t breathe|cannot breathe"
        r"|saans.{0,15}(nahi|phool|takleef|dikkat)|सांस|साँस",
    ),
    ("unconscious", r"unconscious|\bfaint(ed|ing)\b|passed out|behosh|बेहोश"),
)  # fmt: skip


def _canonical_symptom(symptom: str) -> str:
    text = symptom.lower()
    extra = [
        word
        for word, pattern in CANONICAL_SYMPTOMS
        if word not in text and re.search(pattern, text)
    ]
    return f"{symptom} ({', '.join(extra)})" if extra else symptom


SELF_HARM = re.compile(
    r"hopeless|(don'?t|doesn'?t|do not|does not|no longer) want(s)? to (live|be here)"
    r"|want(s)? to die|end (it all|my life|her life|his life)"
    r"|kill myself|hurt myself|self.?harm|suicid|marna chah|jeena nahi|jeene ka mann nahi"
    r"|मरना|जीना नहीं|जीने का मन नहीं",
    re.I,
)
# How long a commit call waits for the elder's answer to reach the transcript.
ANSWER_WAIT_S = 4.0  # Gemini's input transcript lags the speech by ~2-2.5 s
ANSWER_POLL_S = 0.1
ANSWER_SETTLE_S = 0.25  # a short answer may still be growing
AFFIRM_WORDS = {
    "haan", "han", "haa", "ha", "haanji", "hanji", "हाँ", "हां", "हा", "हाँजी", "हांजी",
    "sahi", "सही", "theek", "thik", "ठीक", "bilkul", "बिल्कुल", "yes", "yeah", "yep",
    "correct", "right", "ok", "okay", "ओके", "yap", "yup", "yah", "yea", "ya",
}  # fmt: skip
SOFT_YES_WORDS = {"ji", "jee", "जी", "accha", "achha", "अच्छा"}  # not "hmm": that is thinking
CONTRAST_WORDS = {"but", "actually", "lekin", "magar", "however", "लेकिन", "मगर"}
# "li thi", "le li", "kha li" = "I took it"; with any unsure word the answer still gets checked
TOOK_WORDS = {"li", "liya", "lee", "kha", "khaa", "khayi", "khaya", "took", "had", "taken"}
UNSURE_WORDS = {"shayad", "pata", "yaad", "maybe", "probably", "dekhna", "think", "not", "sure"}
PLAIN_YES = {"haan", "han", "haa", "ha", "हाँ", "हां", "हा", "yes", "yeah", "yep", "ok", "okay"}
DENY_WORDS = {
    "nahi", "nahin", "nai", "नहीं", "नही", "ना", "no", "nope", "not", "galat", "गलत", "wrong",
}  # fmt: skip


@dataclass
class Staged:
    """An entry the agent proposed, waiting for read-back and the elder's yes."""

    key: str
    match: tuple[Any, ...]  # values that must not change between proposal and commit
    speech_mark: int  # where the read-back starts in the call's speech log
    kind: str  # care_log type
    value: dict[str, Any]  # the entry to write


@dataclass
class ToolContext:
    store: Store
    freshdesk: TicketClient  # the ticketing client (Salesforce or Freshdesk)
    settings: Settings
    elder: dict[str, Any]
    call_id: str
    care_manager: dict[str, Any] = field(default_factory=dict)
    request_end: Callable[[str], None] = lambda summary: None
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    # the live call's transcript chunks, (speaker, text) in arrival order
    speech: Callable[[], list[tuple[str, str]]] = lambda: []
    staged: dict[str, Staged] = field(default_factory=dict)
    committed: dict[str, tuple[Any, ...]] = field(default_factory=dict)
    end_nudged: bool = False  # end_call has already reminded the model of a skipped topic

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
        if name not in WRITE_TOOLS:
            await settle_staged(ctx)  # save confirmed entries the model forgot to commit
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
            {
                "name": m["name"],
                "dose": m["dose"],
                "times": m["times"],
                "only_if_asked_looks": m.get("appearance", ""),
            }
            for m in plan.get("medicines", [])
        ],
        "conditions": plan.get("conditions", []),
        "contacts": [
            {"name": c["name"], "relation": c["relation"]} for c in ctx.elder.get("contacts", [])
        ],
        "care_manager": ctx.manager_name,
        "already_logged_today": [
            {"type": e["type"], **e["value"]} for e in today if e["type"] != "note"
        ],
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
    ctx: ToolContext, medicine: str, taken: bool, time: str, elder_confirmed: bool = False
) -> dict[str, Any]:
    med = _match_medicine(ctx.elder, medicine)
    if med is None:  # never log a dose for something that is not on the care plan
        names = [m["name"] for m in ctx.elder.get("care_plan", {}).get("medicines", [])]
        return {
            "status": "not_logged",
            "error": f"'{medicine}' is not a medicine on the care plan. Use one of {names} "
            "(ask the elder which one they mean). If they took something else, call remember "
            "with kind 'health' instead.",
        }
    value = {
        "medicine": med["name"],
        "taken": bool(taken),
        "time": time,
        "medicine_class": med["medicine_class"],
    }
    taken_word = "taken" if taken else "NOT taken"
    value["time"] = _slot(time)
    key = f"dose:{value['medicine']}:{value['time']}"
    readable = f"{value['medicine']} {taken_word} ({value['time']})"
    names = [value["medicine"].lower(), value["medicine"].split()[0].lower()]
    if med and med["medicine_class"] == "antihypertensive":
        names += ["bp", "blood pressure"]
    answered = value["taken"] and _asked_and_confirmed(ctx.speech(), names)
    gate = await _read_back_gate(ctx, "dose", key, (value["taken"],), readable, value, answered)
    if gate is not None:
        return gate
    entry = await _log(ctx, "dose", value)
    return (
        {"status": "logged", "entry_id": entry["id"], **value}
        | await _alert_news(ctx)
        | await _progress(ctx)
    )


async def log_symptom(
    ctx: ToolContext, symptom: str, since: str, severity: str, elder_confirmed: bool = False
) -> dict[str, Any]:
    severity = severity.lower().strip()
    if severity not in SEVERITIES:
        raise ValueError(f"severity must be one of {sorted(SEVERITIES)}")
    since = re.sub(r"^\s*since\s+", "", since, flags=re.IGNORECASE)
    symptom = _canonical_symptom(symptom)
    value = {"symptom": symptom, "since": since, "severity": severity}
    emergency = severity == "severe" and any(w in symptom.lower() for w in EMERGENCY_WORDS)
    low_risk = severity == "mild" and not any(w in symptom.lower() for w in RISKY_SYMPTOM_WORDS)
    key = f"symptom:{symptom.lower()[:40]}"  # two symptoms in one call are two entries
    readable = f"{symptom}, {severity}, since {since}"
    if not emergency and not low_risk:  # emergencies and trivia are logged at once
        gate = await _read_back_gate(ctx, "symptom", key, (severity,), readable, value)
        if gate is not None:
            return gate
    elif ctx.committed.get(key) == (severity,):  # the same call twice is one entry
        return {"status": "already_logged", "entry": readable, "say": "Already saved. Move on."}
    ctx.committed[key] = (severity,)
    entry = await _log(ctx, "symptom", value)
    # Rules (and any alert) come back with the save, which saves the model a round trip.
    rules = await check_rules(ctx)
    return (
        {"status": "logged", "entry_id": entry["id"], "rules": rules}
        | await _alert_news(ctx)
        | await _progress(ctx)
    )


async def log_mood(
    ctx: ToolContext, mood_word: str, score: int, elder_confirmed: bool = False
) -> dict[str, Any]:
    score = int(score)
    if not 1 <= score <= 5:
        raise ValueError("score must be 1-5")
    value = {"mood_word": mood_word, "score": score}
    # No read-back: mood is the agent's own reading of the whole call, not a fact the elder
    # states, and echoing it back ("so your mood is good, correct?") only annoys. A wrong score
    # can at worst raise a low-mood alert that a person reviews.
    entry = await _log(ctx, "mood", value)
    return (
        {"status": "logged", "entry_id": entry["id"]}
        | await _alert_news(ctx)
        | await _progress(ctx)
    )


async def undo_last_action(ctx: ToolContext) -> dict[str, Any]:
    entries = [
        e
        for e in await ctx.store.care_log_for_call(ctx.call_id)
        if not e.get("undone") and e["type"] != "note"  # a remembered note is not a dose to undo
    ]
    if not entries:
        return {"status": "nothing_to_undo"}
    last = entries[-1]
    await ctx.store.update_care_log(last["id"], undone=True)
    ctx.committed.clear()
    bus.publish("care_log.undone", call_id=ctx.call_id, entry_id=last["id"], entry=last)
    return {"status": "undone", "type": last["type"], **last["value"]}


async def raise_alert(ctx: ToolContext, level: str, reason: str) -> dict[str, Any]:
    alert, _ = await ensure_alert(ctx, agent_level=level, agent_reason=reason)
    if alert is None:
        return {
            "status": "not_raised",
            "error": "The rules engine found nothing to alert on. Do not tell the elder an alert "
            "was raised.",
        }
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


async def ensure_alert(
    ctx: ToolContext, agent_level: str | None = None, agent_reason: str | None = None
) -> tuple[dict[str, Any] | None, bool]:
    """The open alert for today's rules result, created (with its ticket) if it is new.

    Runs after every saved entry, so an amber/red result always reaches the care manager even
    if the model never calls raise_alert. Returns (alert or None when green, created_now).
    """
    result = await _evaluate(ctx)
    if result.level == "green":
        return None, False
    for alert in await ctx.store.list_alerts(call_id=ctx.call_id):
        if alert["rule_id"] == result.rule_id:
            return alert, False
    # A later call the same day re-matches the same rule (e.g. this evening's BP dose plus the
    # dizziness from this afternoon): keep the one open alert and ticket, do not raise a twin.
    if (earlier := await _open_alert_today(ctx, result.rule_id)) is not None:
        return earlier, False
    alert = await ctx.store.create_alert(
        {
            "elder_id": ctx.elder["id"],
            "call_id": ctx.call_id,
            "level": result.level,  # from the rules engine, not from the model
            "rule_id": result.rule_id,
            "reason": result.reason,
            "agent_reason": agent_reason,
            "agent_level": agent_level,
            "callback_by": _callback_time(ctx, result.level),
            "sync_status": "pending" if ctx.freshdesk.enabled else "disabled",
            "created_at": ctx.now().isoformat(),  # same clock as "today" in the rules
        }
    )
    bus.publish("alert.created", call_id=ctx.call_id, alert=alert)
    ticket_sync.start_alert_ticket(ctx.store, ctx.freshdesk, alert["id"])
    return alert, True


async def _open_alert_today(ctx: ToolContext, rule_id: str | None = None) -> dict[str, Any] | None:
    """The elder's most recent alert still open from earlier today (optionally for one rule)."""
    zone = ZoneInfo(ctx.settings.timezone)
    today = ctx.now().astimezone(zone).date()
    candidates = [
        a
        for a in await ctx.store.list_alerts(elder_id=ctx.elder["id"])
        if a.get("state") == "open"
        and (rule_id is None or a["rule_id"] == rule_id)
        and a.get("created_at")
        and datetime.fromisoformat(a["created_at"]).astimezone(zone).date() == today
    ]
    return max(candidates, key=lambda a: a["created_at"], default=None)


async def _alert_news(ctx: ToolContext) -> dict[str, Any]:
    """Extra fields for a write tool's reply when that entry has just raised an alert."""
    alert, created = await ensure_alert(ctx)
    if not (alert and created):
        return {}
    return {
        "alert": {
            "alert_id": alert["id"],
            "level": alert["level"],
            "rule_id": alert["rule_id"],
            "callback_by": alert["callback_by"],
        },
        "say": f"An alert was raised. Tell the elder {ctx.manager_name} will call by "
        f"{alert['callback_by']}. Do not promise anything else. (No need to call raise_alert.)",
    }


async def request_visit(ctx: ToolContext, kind: str, proposed_time: str) -> dict[str, Any]:
    alerts = await ctx.store.list_alerts(call_id=ctx.call_id)
    alert = alerts[0] if alerts else await _open_alert_today(ctx)
    visit = await ctx.store.create_visit(
        {
            "elder_id": ctx.elder["id"],
            "call_id": ctx.call_id,
            "alert_id": alert["id"] if alert else None,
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


async def remember(ctx: ToolContext, kind: str, note: str) -> dict[str, Any]:
    """Save one short fact the elder shared about their life, to personalise the next call."""
    text = " ".join(str(note).split())[:200]
    if kind not in NOTE_KINDS or not text:
        return {"status": "error", "error": f"kind must be one of {NOTE_KINDS} and note not empty"}
    await _log(ctx, "note", {"kind": kind, "text": text})
    out = {"status": "saved"} | await _progress(ctx)
    if kind == "message" or SELF_HARM.search(text):  # talk of self-harm is never just a note
        alert = await _message_alert(ctx, text)
        if alert["level"] == "red":
            out["say"] = (
                f"Stay calm and kind. Tell them {ctx.manager_name} has been told and will call "
                f"by {alert['callback_by']}. Do not end the call abruptly."
            )
        else:
            out["say"] = (
                f"Only if they asked you to pass something on: say you have noted it down for "
                f"{ctx.manager_name}. Otherwise say nothing about it. Never promise that anyone "
                "will call or has been told."
            )
    return out


async def _message_alert(ctx: ToolContext, text: str) -> dict[str, Any]:
    """An elder's request to be passed on ('tell Rohit to call') shows on the console as an
    amber alert, so a person sees it. One per call; later requests are added to its reason.
    Words about wanting to die or hurting themselves make it red, with a callback time."""
    risk = SELF_HARM.search(text) is not None
    for alert in await ctx.store.list_alerts(call_id=ctx.call_id):
        if alert["rule_id"] == "MSG":
            changes: dict[str, Any] = {}
            if text not in alert["reason"]:
                changes["reason"] = f"{alert['reason']}; {text}"[:400]
            upgraded = risk and alert["level"] != "red"
            if upgraded:
                changes |= {
                    "level": "red",
                    "callback_by": _callback_time(ctx, "red"),
                    "sync_status": "pending" if ctx.freshdesk.enabled else "disabled",
                }
            if not changes:
                return alert
            alert = await ctx.store.update_alert(alert["id"], **changes)
            bus.publish("alert.updated", call_id=ctx.call_id, alert_id=alert["id"], **changes)
            if upgraded:
                ticket_sync.start_alert_ticket(ctx.store, ctx.freshdesk, alert["id"])
            return alert
    alert = await ctx.store.create_alert(
        {
            "elder_id": ctx.elder["id"],
            "call_id": ctx.call_id,
            "level": "red" if risk else "amber",
            "rule_id": "MSG",
            "reason": f"Message from {ctx.elder['name']}: {text}",
            # amber: nothing is promised to the elder; red: the same callback as any emergency
            "callback_by": _callback_time(ctx, "red") if risk else "",
            "sync_status": "pending" if risk and ctx.freshdesk.enabled else "disabled",
            "created_at": ctx.now().isoformat(),
        }
    )
    bus.publish("alert.created", call_id=ctx.call_id, alert=alert)
    if risk:
        ticket_sync.start_alert_ticket(ctx.store, ctx.freshdesk, alert["id"])
    return alert


async def notify_family(ctx: ToolContext, text: str) -> dict[str, Any]:
    note = await record_family_notification(ctx.store, ctx.elder, ctx.call_id, text, "agent")
    return {"status": "recorded", "to": note["to"]}


async def end_call(ctx: ToolContext, summary: str) -> dict[str, Any]:
    entries = await ctx.store.care_log_for_call(ctx.call_id)
    alerts = await ctx.store.list_alerts(call_id=ctx.call_id)
    if not ctx.end_nudged and not _elder_wants_to_stop(ctx):
        emergency = any(a.get("rule_id") == "R-01" for a in alerts)
        has_mood = any(e["type"] == "mood" and not e.get("undone") for e in entries)
        if not has_mood and not emergency:
            # Once per call: the model sometimes wraps up before asking about mood.
            ctx.end_nudged = True
            return {
                "status": "not_yet",
                "missing": ["mood"],
                "say": "Before ending, log their mood with log_mood from how they came across in "
                "this call (their own word, score 1-5), with no read-back. Ask about it only "
                "if you truly cannot tell. Then call end_call again.",
            }
    stored = _with_alert_facts(summary, alerts)
    await ctx.store.update_call(ctx.call_id, summary=stored)
    ctx.request_end(stored)
    return {"status": "ending", "say": _closing(ctx, entries, alerts)}


# Wishes by time of day, given to the model in both languages; it uses the one it has been speaking.
WISHES = {
    "morning": ("Aapka din shubh ho", "Have a lovely day"),
    "afternoon": ("Aapki dopahar achhi guzre", "Enjoy the rest of your afternoon"),
    "evening": ("Aapki shaam achhi guzre", "Have a lovely evening"),
    "night": ("Shubh ratri, aaram se soyiyega", "Good night, sleep well"),
}


def _closing(ctx: ToolContext, entries: list[dict[str, Any]], alerts: list[dict[str, Any]]) -> str:
    """What the agent says to close: the real concerns of this call, what happens next (only what
    the tools confirm), and a good wish for the time of day. One warm turn, no new question."""
    live = [e for e in entries if not e.get("undone")]
    facts = [
        f"{e['value']['medicine']} not taken"
        for e in live
        if e["type"] == "dose" and not e["value"]["taken"]
    ]
    facts += [
        f"{e['value']['symptom'].split('(')[0].strip()} ({e['value']['severity']})"
        for e in live
        if e["type"] == "symptom"
    ]
    facts += [
        f"they asked you to pass on: {e['value']['text']}"
        for e in live
        if e["type"] == "note"
        and e["value"]["kind"] == "message"
        and not e["value"]["text"].startswith("Went quiet")
    ]
    taken = [e["value"]["medicine"] for e in live if e["type"] == "dose" and e["value"]["taken"]]
    call_alerts = [a for a in alerts if a.get("callback_by")]
    if call_alerts:
        nxt = f"{ctx.manager_name} will call by {call_alerts[0]['callback_by']} (say exactly this)"
    elif any("pass on" in f for f in facts):
        nxt = f"you have noted their message down for {ctx.manager_name} (do not promise a call)"
    else:
        nxt = "nothing more is needed from them"
    hour = ctx.now().astimezone(ZoneInfo(ctx.settings.timezone)).hour
    part = (
        "morning"
        if hour < 12
        else "afternoon"
        if hour < 16
        else "evening"
        if hour < 21
        else "night"
    )
    hindi, english = WISHES[part]
    return (
        "Close the call now in ONE warm turn, in the language you are speaking, like someone who "
        "cares, not a form. Do not ask a new question. Three or four short sentences: "
        f"(1) what you take away from this call: {'; '.join(facts) or 'all is well'}"
        f"{' (tablets taken: ' + ', '.join(taken) + ')' if taken else ''}, in plain words; "
        f"(2) what happens next: {nxt}; "
        "(3) one gentle thing for the rest of their day (rest, water, the next tablet on time), "
        "no medical advice; "
        f"(4) end with the wish: '{hindi}' in Hindi or '{english}' in English."
    )


# The elder is wrapping up: never hold them on the line for a skipped topic.
_STOP_WORDS = re.compile(
    r"\b(bye|goodbye|bas|that'?s all|nothing (else|more)|rakhti|rakhta|rakh(o|iye)|dhanyavaad|"
    r"shukriya|thank you|aur kuch nahi|baad mein)\b|बस|धन्यवाद|रखती|अलविदा",
    re.IGNORECASE,
)
# Alert levels come from the rules engine, never from the model's wording.
_MODEL_ALERT_LEVEL = re.compile(r"\b(an?\s+)?(red|amber|green)\s+alert\b", re.IGNORECASE)


def _elder_wants_to_stop(ctx: ToolContext) -> bool:
    answer = _answer_now(ctx.speech(), 0)
    return bool(answer and _STOP_WORDS.search(answer))


def _with_alert_facts(summary: str, alerts: list[dict[str, Any]]) -> str:
    """The saved summary states alert levels from the rules engine, not the model's words."""
    text = _MODEL_ALERT_LEVEL.sub("an alert", summary.strip())
    alerts = [a for a in alerts if a["rule_id"] != "MSG"]  # a private message is not call news
    if not alerts:
        return text
    facts = "; ".join(
        f"{a['level'].upper()} {a['rule_id']} ({a['reason']})"
        + (f", callback by {a['callback_by']}" if a.get("callback_by") else "")
        for a in alerts
    )
    return f"{text} Alerts from the rules engine: {facts}."


WRITE_TOOLS = {"log_dose", "log_symptom", "log_mood"}

TOOLS: dict[str, ToolFn] = {
    "get_care_plan": get_care_plan,
    "log_dose": log_dose,
    "log_symptom": log_symptom,
    "log_mood": log_mood,
    "check_rules": check_rules,
    "raise_alert": raise_alert,
    "request_visit": request_visit,
    "notify_family": notify_family,
    "remember": remember,
    "undo_last_action": undo_last_action,
    "end_call": end_call,
}


# --- helpers ----------------------------------------------------------------------------------


async def _read_back_gate(
    ctx: ToolContext,
    kind: str,
    key: str,
    match: tuple[Any, ...],
    readable: str,
    value: dict[str, Any],
    answered: bool = False,
) -> dict[str, Any] | None:
    """None if this entry may be written now; otherwise the reply that tells the model why not.

    ``answered``: the elder just said a clear yes to the agent's own question about this entry,
    so that reply is the confirmation and reading it back would only repeat the question.

    First call: stage the entry and ask for a read-back. Second call with the same values:
    allowed once the agent has spoken (the read-back) and the elder has answered without a no.
    A call with changed values (a correction) starts over with a new read-back.
    """
    await settle_staged(ctx, exclude=key)
    if ctx.committed.get(key) == match and key not in ctx.staged:
        return {"status": "already_logged", "entry": readable, "say": "Already saved. Move on."}
    staged = ctx.staged.get(key)
    if answered and (staged is None or staged.match != match):
        ctx.staged.pop(key, None)
        ctx.committed[key] = match
        return None
    if staged is None or staged.match != match:
        mark = _read_back_mark(ctx.speech())
        ctx.staged[key] = Staged(key, match, mark, kind, dict(value))
        return {
            "status": "read_back_required",
            "entry": readable,
            "say": "Not saved yet. If your last sentence to the elder was already this read-back "
            "with a light check, say NOTHING now and wait for their answer; never read it back "
            "twice. Only if it was not, read it back now in one short natural sentence, in the "
            "SAME language you have been speaking with them (never switch to English in a Hindi "
            "call), ending with a light check ('theek?' in Hindi, 'right?' in English). After "
            "the elder says yes, call this tool again with the same values to save it.",
        }
    answer = await _answer_after_read_back(ctx, staged.speech_mark)
    if answer is None:
        return {
            "status": "not_logged",
            "error": "Not saved: read the entry back and wait for the elder's answer first.",
        }
    verdict = _confirm_verdict(staged.value, answer)
    if verdict == "unclear":  # keep it staged: a clear yes to a repeated "Sahi hai?" commits it
        return {
            "status": "not_logged",
            "elder_said": answer,
            "error": "Not saved: that was not a clear yes. Answer what they said if needed, then "
            "check again in one short sentence ('theek?' / 'right?') and call again after they "
            "say yes.",
        }
    del ctx.staged[key]
    if verdict == "no":
        return {
            "status": "not_logged",
            "elder_said": answer,
            "error": "The elder did not confirm. Ask what is correct, then read the corrected "
            "entry back before logging it.",
        }
    ctx.committed[key] = match
    return None


def _asked_and_confirmed(speech: list[tuple[str, str]], names: list[str]) -> bool:
    """The agent's last question named this medicine and the elder's reply was a clear yes."""
    runs: list[tuple[str, str]] = []
    for who, text in speech:
        if runs and runs[-1][0] == who:
            runs[-1] = (who, runs[-1][1] + text)
        else:
            runs.append((who, text))
    while runs and runs[-1][0] == "agent":  # a warm "bahut achha!" before the tool call
        runs.pop()
    if len(runs) < 2 or runs[-2][0] != "agent":
        return False
    question = runs[-2][1].lower()
    if not any(re.search(rf"\b{re.escape(n)}\b", question) for n in names):
        return False
    answer = runs[-1][1]
    words = {w for w in re.split(r"[\s,.!?।]+", answer.lower()) if w}
    took = bool(words & TOOK_WORDS) and not words & (UNSURE_WORDS | DENY_WORDS)
    return _answer_verdict(answer) == "yes" or took


def _read_back_mark(speech: list[tuple[str, str]]) -> int:
    """Where the read-back may start: now, or at the agent's current turn if the agent is the
    last one who spoke (it read the entry back and then called the tool)."""
    mark = len(speech)
    while mark > 0 and speech[mark - 1][0] == "agent":
        mark -= 1
    return mark


async def settle_staged(ctx: ToolContext, exclude: str | None = None) -> list[dict[str, Any]]:
    """Save staged entries whose read-back already got a clear yes in the transcript.

    A safety net for the model forgetting the second (commit) call: runs before other tools and
    when the call ends. A clear no drops the entry; an unclear answer leaves it staged.
    """
    saved: list[dict[str, Any]] = []
    for key, staged in list(ctx.staged.items()):
        if key == exclude:
            continue
        answer = _answer_now(ctx.speech(), staged.speech_mark, first_only=True)
        verdict = _confirm_verdict(staged.value, answer) if answer else "unclear"
        if verdict == "unclear":
            continue
        del ctx.staged[key]
        if verdict == "no":
            continue
        entry = await _log(ctx, staged.kind, staged.value)
        ctx.committed[key] = staged.match
        saved.append(entry)
        await ctx.store.add_audit(
            {
                "call_id": ctx.call_id,
                "elder_id": ctx.elder["id"],
                "tool": "server_settle",
                "args": {"entry": key, "elder_said": answer},
                "result": {"status": "logged", "entry_id": entry["id"]},
                "latency_ms": 0,
            }
        )
        log.info("call %s: saved %s after a confirmed read-back", ctx.call_id, key)
    if saved:
        await ensure_alert(ctx)
    return saved


def _answer_now(speech: list[tuple[str, str]], mark: int, first_only: bool = False) -> str | None:
    """The elder's latest answer to the agent since ``mark``: their last run of words that
    follows agent speech (so a "no" to a first read-back is superseded by a later "haan")."""
    runs: list[tuple[str, str]] = []  # (speaker, text) with consecutive chunks merged
    for who, text in speech[mark:]:
        if runs and runs[-1][0] == who:
            runs[-1] = (who, runs[-1][1] + text)
        else:
            runs.append((who, text))
    latest, agent_spoke = None, False
    for who, text in runs:
        if who == "agent":
            agent_spoke = True
        elif agent_spoke:
            latest = text
            if first_only:  # the safety net must not use an answer to some later question
                break
    return (latest or "").strip() or None


async def _answer_after_read_back(ctx: ToolContext, mark: int) -> str | None:
    """Like _answer_now, but waits for the transcript to catch up (it lags the audio)."""
    deadline = time.monotonic() + ANSWER_WAIT_S
    while True:
        answer = _answer_now(ctx.speech(), mark)
        if answer or not ctx.speech() or time.monotonic() >= deadline:
            if answer and len(answer.split()) <= 3:  # "haan..." may be followed by "nahi nahi"
                await asyncio.sleep(ANSWER_SETTLE_S)
                answer = _answer_now(ctx.speech(), mark) or answer
            return answer
        await asyncio.sleep(ANSWER_POLL_S)


def _confirm_verdict(value: dict[str, Any], answer: str) -> str:
    """_answer_verdict for one staged entry. A read-back of a MISSED dose ("Metformin nahi li,
    theek?") is confirmed by "nahi li" / "no, I didn't" and contradicted by "haan, li thi"."""
    verdict = _answer_verdict(answer)
    if value.get("taken") is not False:
        return verdict
    words = set(re.split(r"[\s,.!?।]+", answer.lower()))
    if words & TOOK_WORDS:
        return "yes" if words & DENY_WORDS else "unclear"
    return verdict


def _answer_verdict(answer: str) -> str:
    """'yes' / 'no' from the first yes-or-no word in the elder's answer. A bare "ji" or "hmm"
    counts as yes; anything else without a yes or no word is 'unclear'."""
    words = [w for w in re.split(r"[\s,.!?।]+", answer.lower()) if w]
    for i, word in enumerate(words):
        if word in AFFIRM_WORDS:
            # "yes, but I didn't..." and "haan nahi li" are corrections, not confirmations
            contrast = any(w in CONTRAST_WORDS for w in words)
            if contrast:
                return "unclear"
            if i + 1 < len(words) and words[i + 1] in DENY_WORDS:
                # "bilkul nahi", "theek nahi" are a no; "haan nahi" contradicts itself
                return "unclear" if word in PLAIN_YES else "no"
            return "yes"
        if word in DENY_WORDS:
            return "no"
    if words and len(words) <= 2 and all(w in SOFT_YES_WORDS for w in words):
        return "yes"
    return "unclear"


async def _log(ctx: ToolContext, kind: str, value: dict[str, Any]) -> dict[str, Any]:
    # stamped with the tool clock, the same one the rules use to pick "today"
    entry = await ctx.store.add_care_log(
        ctx.elder["id"], ctx.call_id, kind, value, at=ctx.now().isoformat()
    )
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


async def _progress(ctx: ToolContext) -> dict[str, Any]:
    """The agent's memory of this call: what is already covered, so it never asks it twice, and
    what is still open. Sent back with every save."""
    entries = [e for e in await ctx.store.care_log_for_call(ctx.call_id) if not e.get("undone")]
    doses = {e["value"]["medicine"] for e in entries if e["type"] == "dose"}
    slots: dict[str, int] = {}  # dose entries per medicine (a twice-a-day tablet needs two)
    for e in entries:
        if e["type"] == "dose":
            slots[e["value"]["medicine"]] = slots.get(e["value"]["medicine"], 0) + 1
    plan = ctx.elder.get("care_plan", {}).get("medicines", [])
    return {
        "call_so_far": {
            "medicines_covered": sorted(doses),
            "symptoms_covered": [e["value"]["symptom"] for e in entries if e["type"] == "symptom"],
            "mood_covered": any(e["type"] == "mood" for e in entries),
            "things_remembered": sum(1 for e in entries if e["type"] == "note"),
            "medicines_not_logged_yet": [
                m["name"] for m in plan if slots.get(m["name"], 0) < max(1, len(m.get("times", [])))
            ],
            "reminder": "Covered topics are done: do not ask or say them again. The not-logged "
            "list is not a to-ask list: skip a medicine the elder already answered, even if "
            "it was only 'I don't remember'.",
        }
    }


SLOTS = {
    "morning": ("morning", "subah", "breakfast", "सुबह"),
    "afternoon": ("afternoon", "noon", "dopahar", "lunch", "दोपहर"),
    "evening": ("evening", "shaam", "tea", "शाम"),
    "night": ("night", "raat", "dinner", "bed", "रात"),
}


def _slot(spoken: str) -> str:
    """morning / afternoon / evening / night, from words like "subah" or "after lunch"."""
    text = str(spoken).lower()
    return next(
        (slot for slot, words in SLOTS.items() if any(w in text for w in words)), text.strip()
    )


def _match_medicine(elder: dict[str, Any], spoken: str) -> dict[str, Any] | None:
    """Map what the agent passed to a care-plan medicine (name first, then 'BP tablet')."""
    meds = elder.get("care_plan", {}).get("medicines", [])
    text = spoken.lower()
    for med in meds:
        name = med["name"].lower()
        if name in text or (len(text) >= 3 and text in name):
            return med
    if any(word in text for word in BP_WORDS):
        return next((m for m in meds if m["medicine_class"] == "antihypertensive"), None)
    # "the small white one": match on the colour or shape, only if exactly one tablet fits
    looks = {w for w in LOOK_WORDS if w in text}
    fits = [m for m in meds if looks and looks <= set(m.get("appearance", "").lower().split())]
    return fits[0] if len(fits) == 1 else None


def _callback_time(ctx: ToolContext, level: str) -> str:
    minutes = (
        ctx.settings.callback_minutes_red if level == "red" else ctx.settings.callback_minutes_amber
    )
    due = ctx.now().astimezone(ZoneInfo(ctx.settings.timezone)) + timedelta(minutes=minutes)
    due = due.replace(second=0, microsecond=0)
    due += timedelta(minutes=(15 - due.minute % 15) % 15)  # round up to a quarter hour
    return due.strftime("%-I:%M %p")
