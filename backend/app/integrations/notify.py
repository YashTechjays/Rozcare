"""Family notifications. In this build they are recorded and shown in the console
(channel "console"); SMS via Exotel is a P1 item behind TELEPHONY_ENABLED."""

from __future__ import annotations

import logging
from typing import Any

from app.config import Settings
from app.events import bus
from app.store import Store

log = logging.getLogger("rozcare.notify")


def primary_contact(elder: dict[str, Any]) -> dict[str, Any] | None:
    contacts = sorted(elder.get("contacts", []), key=lambda c: c.get("order", 99))
    return contacts[0] if contacts else None


async def notify_family(
    store: Store, elder: dict[str, Any], call_id: str, text: str, kind: str
) -> dict[str, Any]:
    contact = primary_contact(elder) or {"name": "family", "relation": "family"}
    note = await store.add_notification(
        {
            "elder_id": elder["id"],
            "call_id": call_id,
            "to": contact.get("relation", "family"),
            "to_name": contact.get("name"),
            "channel": "console",
            "kind": kind,
            "text": text,
        }
    )
    bus.publish("notification.created", call_id=call_id, notification=note)
    return note


async def family_summary(
    settings: Settings,
    elder: dict[str, Any],
    agent_summary: str | None,
    entries: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
) -> str:
    """Short summary for the family: Gemini Flash if GEMINI_TEXT_MODEL is set, else a template."""
    facts = _facts(elder, agent_summary, entries, alerts)
    if settings.gemini_text_model:
        try:
            return await _summarize_with_gemini(settings, facts)
        except Exception:
            log.exception("Gemini summary failed; using the template")
    return _template(elder, agent_summary, entries, alerts)


def _facts(elder, agent_summary, entries, alerts) -> str:
    lines = [f"Elder: {elder['name']}, {elder['age']}, {elder['city']}"]
    if agent_summary:
        lines.append(f"Agent's end-of-call summary: {agent_summary}")
    for e in entries:
        if not e.get("undone") and e["type"] != "note":  # notes are private to the care team
            lines.append(f"Logged {e['type']}: {e['value']}")
    for a in alerts:
        if a["rule_id"] == "MSG":  # a private request to the care team, not family news
            continue
        lines.append(f"Alert {a['level']} ({a['rule_id']}): {a['reason']}")
    return "\n".join(lines)


async def _summarize_with_gemini(settings: Settings, facts: str) -> str:
    from app.live.session import make_genai_client

    client = make_genai_client(settings)
    prompt = (
        "Write a 2-3 sentence update for an elder's adult child about today's RozCare check-in "
        "call, in simple English. Only use the facts below. No medical advice, no diagnosis, "
        "and do not promise any visit or action that is not stated as approved.\n\n" + facts
    )
    log.info("gemini text -> model=%s prompt=%s", settings.gemini_text_model, prompt)
    resp = await client.aio.models.generate_content(
        model=settings.gemini_text_model, contents=prompt
    )
    text = (resp.text or "").strip()
    log.info("gemini text <- %s (usage %s)", text, resp.usage_metadata)
    if not text:
        raise ValueError("empty summary")
    return text


def _template(elder, agent_summary, entries, alerts) -> str:
    first = elder["name"].split()[0]
    parts = [f"RozCare checked in with {first} today."]
    doses = [e for e in entries if e["type"] == "dose" and not e.get("undone")]
    for d in doses:
        v = d["value"]
        status = "taken" if v.get("taken") else "not taken"
        parts.append(f"{v.get('medicine')} ({v.get('time') or 'today'}): {status}.")
    alerts = [a for a in alerts if a["rule_id"] != "MSG"]  # private to the care team
    if alerts:
        worst = alerts[0]
        parts.append(
            f"A {worst['level']} alert was raised ({worst['reason']}); "
            "the care manager will follow up."
        )
    elif agent_summary:
        parts.append(agent_summary)
    return " ".join(parts)
