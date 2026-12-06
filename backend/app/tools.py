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
from app.store import Store

log = logging.getLogger("rozcare.tools")

SEVERITIES = {"mild", "moderate", "severe"}
BP_WORDS = ("bp", "blood pressure", "pressure")
# Possible-emergency symptoms (rule R-01) skip the read-back so the red alert is not delayed.
EMERGENCY_WORDS = (
    "fall", "fell", "chest pain", "breath", "unconscious", "faint",
    "gir", "seene", "saans", "behosh",
)  # fmt: skip
# How long a commit call waits for the elder's answer to reach the transcript.
ANSWER_WAIT_S = 4.0  # Gemini's input transcript lags the speech by ~2-2.5 s
ANSWER_POLL_S = 0.1
AFFIRM_WORDS = {
    "haan", "han", "haa", "ha", "haanji", "hanji", "हाँ", "हां", "हा", "हाँजी", "हांजी",
    "sahi", "सही", "theek", "thik", "ठीक", "bilkul", "बिल्कुल", "yes", "yeah", "yep",
    "correct", "right", "ok", "okay", "ओके",
}  # fmt: skip
SOFT_YES_WORDS = {"ji", "jee", "जी", "hmm", "hm", "हम्म", "accha", "achha", "अच्छा"}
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
    ctx: ToolContext, medicine: str, taken: bool, time: str, elder_confirmed: bool = False
) -> dict[str, Any]:
    med = _match_medicine(ctx.elder, medicine)
    value = {
        "medicine": med["name"] if med else medicine,
        "taken": bool(taken),
        "time": time,
        "medicine_class": med["medicine_class"] if med else "unknown",
    }
    taken_word = "taken" if taken else "NOT taken"
    key, readable = f"dose:{value['medicine']}", f"{value['medicine']} {taken_word}"
    gate = await _read_back_gate(ctx, "dose", key, (value["taken"],), readable, value)
    if gate is not None:
        return gate
    entry = await _log(ctx, "dose", value)
    return {"status": "logged", "entry_id": entry["id"], **value} | await _alert_news(ctx)


async def log_symptom(
    ctx: ToolContext, symptom: str, since: str, severity: str, elder_confirmed: bool = False
) -> dict[str, Any]:
    severity = severity.lower().strip()
    if severity not in SEVERITIES:
        raise ValueError(f"severity must be one of {sorted(SEVERITIES)}")
    since = re.sub(r"^\s*since\s+", "", since, flags=re.IGNORECASE)
    value = {"symptom": symptom, "since": since, "severity": severity}
    emergency = severity == "severe" and any(w in symptom.lower() for w in EMERGENCY_WORDS)
    if not emergency:  # a possible emergency is logged at once: the red alert must not wait
        readable = f"{symptom}, {severity}, since {since}"
        gate = await _read_back_gate(ctx, "symptom", "symptom", (severity,), readable, value)
        if gate is not None:
            return gate
    entry = await _log(ctx, "symptom", value)
    # Rules (and any alert) come back with the save, which saves the model a round trip.
    rules = await check_rules(ctx)
    return {"status": "logged", "entry_id": entry["id"], "rules": rules} | await _alert_news(ctx)


async def log_mood(
    ctx: ToolContext, mood_word: str, score: int, elder_confirmed: bool = False
) -> dict[str, Any]:
    score = int(score)
    if not 1 <= score <= 5:
        raise ValueError("score must be 1-5")
    value = {"mood_word": mood_word, "score": score}
    readable = f"mood {mood_word} ({score}/5)"
    gate = await _read_back_gate(ctx, "mood", "mood", (score,), readable, value)
    if gate is not None:
        return gate
    entry = await _log(ctx, "mood", value)
    return {"status": "logged", "entry_id": entry["id"]} | await _alert_news(ctx)


async def undo_last_action(ctx: ToolContext) -> dict[str, Any]:
    entries = [e for e in await ctx.store.care_log_for_call(ctx.call_id) if not e.get("undone")]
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
                "say": "Before ending, ask how their mood is today (one short question), read "
                "it back and log it with log_mood. Then call end_call again.",
            }
    stored = _with_alert_facts(summary, alerts)
    await ctx.store.update_call(ctx.call_id, summary=stored)
    ctx.request_end(stored)
    return {"status": "ending", "say": "Say a short, warm goodbye now."}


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
) -> dict[str, Any] | None:
    """None if this entry may be written now; otherwise the reply that tells the model why not.

    First call: stage the entry and ask for a read-back. Second call with the same values:
    allowed once the agent has spoken (the read-back) and the elder has answered without a no.
    A call with changed values (a correction) starts over with a new read-back.
    """
    await settle_staged(ctx, exclude=key)
    if ctx.committed.get(key) == match and key not in ctx.staged:
        return {"status": "already_logged", "entry": readable, "say": "Already saved. Move on."}
    staged = ctx.staged.get(key)
    if staged is None or staged.match != match:
        mark = _read_back_mark(ctx.speech())
        ctx.staged[key] = Staged(key, match, mark, kind, dict(value))
        return {
            "status": "read_back_required",
            "entry": readable,
            "say": "Not saved yet. Unless you have just read it back, read it back now in one "
            "short sentence and ask 'Sahi hai?' (ask nothing else in that turn). After the elder "
            "says yes, call this tool again with the same values to save it.",
        }
    answer = await _answer_after_read_back(ctx, staged.speech_mark)
    if answer is None:
        return {
            "status": "not_logged",
            "error": "Not saved: read the entry back and wait for the elder's answer first.",
        }
    verdict = _answer_verdict(answer)
    if verdict == "unclear":  # keep it staged: a clear yes to a repeated "Sahi hai?" commits it
        return {
            "status": "not_logged",
            "elder_said": answer,
            "error": "Not saved: that was not a clear yes. Answer what they said if needed, then "
            "ask only 'Sahi hai?' again and call again after they say yes.",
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
        answer = _answer_now(ctx.speech(), staged.speech_mark)
        verdict = _answer_verdict(answer) if answer else "unclear"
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


def _answer_now(speech: list[tuple[str, str]], mark: int) -> str | None:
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
    return (latest or "").strip() or None


async def _answer_after_read_back(ctx: ToolContext, mark: int) -> str | None:
    """Like _answer_now, but waits for the transcript to catch up (it lags the audio)."""
    deadline = time.monotonic() + ANSWER_WAIT_S
    while True:
        answer = _answer_now(ctx.speech(), mark)
        if answer or not ctx.speech() or time.monotonic() >= deadline:
            return answer
        await asyncio.sleep(ANSWER_POLL_S)


def _answer_verdict(answer: str) -> str:
    """'yes' / 'no' from the first yes-or-no word in the elder's answer. A bare "ji" or "hmm"
    counts as yes; anything else without a yes or no word is 'unclear'."""
    words = [w for w in re.split(r"[\s,.!?।]+", answer.lower()) if w]
    for word in words:
        if word in AFFIRM_WORDS:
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
