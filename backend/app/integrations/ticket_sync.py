"""Keeps helpdesk / CRM tickets (Salesforce Cases or Freshdesk tickets) in step with alerts and
visit requests. Runs in background tasks. The ticket id is stored on the alert as
``freshdesk_ticket_id`` (the field predates Salesforce) and its display number as
``ticket_number``."""

from __future__ import annotations

import asyncio
import html
import logging
from functools import lru_cache
from typing import Any

from app.background import spawn
from app.config import get_settings
from app.events import bus
from app.integrations.freshdesk import FreshdeskClient
from app.integrations.salesforce import SalesforceClient
from app.integrations.ticketing import (
    PRIORITY,
    STATUS_OPEN,
    STATUS_PENDING,
    STATUS_RESOLVED,
    TicketClient,
    TicketingError,
)
from app.store import Store

log = logging.getLogger("rozcare.ticket_sync")

# alert_id -> task creating its ticket, so a visit note can wait for the ticket to exist
_creating: dict[str, asyncio.Task[Any]] = {}


@lru_cache
def get_ticket_client() -> TicketClient:
    s = get_settings()
    provider = s.ticketing_provider.strip().lower()
    salesforce_set = bool(s.salesforce_instance_url and s.salesforce_client_id)
    if provider == "salesforce" or (not provider and salesforce_set):
        return SalesforceClient(
            s.salesforce_instance_url, s.salesforce_client_id, s.salesforce_client_secret
        )
    return FreshdeskClient(s.freshdesk_domain, s.freshdesk_api_key)


get_freshdesk = get_ticket_client  # older name, kept for callers and tests


def start_alert_ticket(store: Store, fd: TicketClient, alert_id: str) -> asyncio.Task[Any]:
    task = spawn(create_alert_ticket(store, fd, alert_id), name=f"ticket-{alert_id}")
    _creating[alert_id] = task
    task.add_done_callback(lambda _: _creating.pop(alert_id, None))
    return task


async def create_alert_ticket(store: Store, fd: TicketClient, alert_id: str) -> None:
    alert = await store.get_alert(alert_id)
    if alert is None:
        return
    if not fd.enabled:
        await _set_alert_sync(store, alert_id, "disabled")
        return
    elder = await store.get_elder(alert["elder_id"]) or {}
    entries = await store.care_log_for_call(alert["call_id"])
    try:
        ticket = await fd.create_ticket(
            subject=f"[{alert['level'].upper()}] {elder.get('name', 'Elder')} — {alert['reason']}",
            description_html=_alert_description(alert, elder, entries),
            priority=PRIORITY[alert["level"]],
            tags=["rozcare", alert["level"], alert["rule_id"]],
            requester_name=elder.get("name", "RozCare elder"),
            requester_phone=elder.get("phone", ""),
        )
    except TicketingError as exc:
        log.error("ticket for alert %s failed: %s", alert_id, exc)
        await _set_alert_sync(store, alert_id, "sync_failed", sync_error=str(exc))
        return
    await _set_alert_sync(
        store,
        alert_id,
        "synced",
        freshdesk_ticket_id=ticket["id"],
        ticket_number=ticket.get("number") or ticket["id"],
        ticket_url=fd.ticket_url(ticket["id"]),
        sync_error=None,
    )


async def note_visit_requested(store: Store, fd: TicketClient, visit_id: str) -> None:
    visit = await store.get_visit(visit_id)
    if visit is None:
        return
    body = (
        f"<p><b>Visit requested — pending approval.</b> Kind: {html.escape(visit['kind'])}. "
        f"Proposed time: {html.escape(visit['proposed_time'])}. "
        "Raised by the RozCare agent during the call; nothing is booked until a care manager "
        "approves it in the console.</p>"
    )
    await _ticket_update(store, fd, "visit", visit, body, STATUS_PENDING)


async def note_visit_decision(store: Store, fd: TicketClient, visit_id: str) -> None:
    visit = await store.get_visit(visit_id)
    if visit is None:
        return
    verb = "approved" if visit["state"] == "approved" else "rejected"
    body = (
        f"<p><b>Visit {verb}</b> by {html.escape(str(visit.get('approved_by')))} "
        f"at {html.escape(str(visit.get('approved_at')))}. "
        f"Kind: {html.escape(visit['kind'])}, "
        f"proposed time: {html.escape(visit['proposed_time'])}.</p>"
    )
    await _ticket_update(store, fd, "visit", visit, body, STATUS_OPEN)


async def note_alert_decision(store: Store, fd: TicketClient, alert_id: str) -> None:
    alert = await store.get_alert(alert_id)
    if alert is None:
        return
    if alert["state"] == "approved":
        body = f"<p><b>Alert acknowledged</b> by {html.escape(str(alert.get('decided_by')))}.</p>"
        status = STATUS_OPEN
    else:
        body = (
            f"<p><b>Alert closed as not needed</b> by "
            f"{html.escape(str(alert.get('decided_by')))}.</p>"
        )
        status = STATUS_RESOLVED
    await _ticket_update(store, fd, "alert", {**alert, "alert_id": alert_id}, body, status)


async def pull_ticket_updates(store: Store, fd: TicketClient) -> list[dict[str, Any]]:
    """Bring CRM-side changes back: record each open alert's ticket status, and close the alert
    when its ticket was closed in the CRM (a care manager working in Salesforce, not in the
    console). Returns the alerts that changed."""
    if not fd.enabled:
        return []
    changed: list[dict[str, Any]] = []
    for alert in await store.list_alerts():
        ticket_id = alert.get("freshdesk_ticket_id")
        if not ticket_id or alert["state"] in ("closed", "rejected"):
            continue
        try:
            remote = await fd.ticket_status(ticket_id)
        except TicketingError as exc:
            log.warning("reading ticket %s failed: %s", ticket_id, exc)
            continue
        fields: dict[str, Any] = {}
        if remote["status"] != alert.get("crm_status"):
            fields["crm_status"] = remote["status"]
        if remote["closed"]:
            fields.update(state="closed", decided_by=f"{fd.provider} (closed there)")
            # a visit still waiting for approval cannot be approved once the case is closed
            for visit in await store.list_visits(alert_id=alert["id"]):
                if visit["state"] == "pending_approval":
                    by = f"{fd.provider} (case closed)"
                    await store.update_visit(visit["id"], state="rejected", approved_by=by)
                    bus.publish(
                        "visit.updated",
                        call_id=visit.get("call_id"),
                        visit_id=visit["id"],
                        state="rejected",
                    )
        if fields:
            updated = await store.update_alert(alert["id"], **fields)
            bus.publish("alert.updated", call_id=alert.get("call_id"), alert_id=alert["id"],
                        **fields)  # fmt: skip
            changed.append(updated)
    return changed


async def pull_loop(store: Store, fd: TicketClient, interval_s: float) -> None:
    while True:
        await asyncio.sleep(interval_s)
        try:
            await pull_ticket_updates(store, fd)
        except Exception:  # never let one bad poll stop the loop
            log.exception("CRM pull failed")


async def _ticket_update(
    store: Store, fd: TicketClient, kind: str, doc: dict, body_html: str, status: int
) -> None:
    """Add a private note and set status on the ticket of ``doc``'s alert."""
    alert_id = doc.get("alert_id")
    ticket_id = await _ticket_for_alert(store, alert_id) if alert_id else None
    if not fd.enabled:
        outcome: dict[str, Any] = {"sync_status": "disabled"}
    elif ticket_id is None:
        outcome = {"sync_status": "sync_failed", "sync_error": f"alert has no {fd.provider} ticket"}
    else:
        try:
            await fd.add_note(ticket_id, body_html)
            await fd.update_ticket(ticket_id, status=status)
            outcome = {"sync_status": "synced", "sync_error": None}
        except TicketingError as exc:
            log.error("ticket %s update failed: %s", ticket_id, exc)
            outcome = {"sync_status": "sync_failed", "sync_error": str(exc)}
    if kind == "visit":
        await store.update_visit(doc["id"], **outcome)
        bus.publish("visit.updated", call_id=doc.get("call_id"), visit_id=doc["id"], **outcome)
    else:
        await store.update_alert(doc["id"], **outcome)
        bus.publish("alert.updated", call_id=doc.get("call_id"), alert_id=doc["id"], **outcome)


async def _ticket_for_alert(store: Store, alert_id: str) -> int | str | None:
    if (task := _creating.get(alert_id)) is not None:
        await asyncio.wait([task])
    alert = await store.get_alert(alert_id)
    return alert.get("freshdesk_ticket_id") if alert else None


async def _set_alert_sync(store: Store, alert_id: str, sync_status: str, **fields: Any) -> None:
    alert = await store.update_alert(alert_id, sync_status=sync_status, **fields)
    bus.publish(
        "alert.updated",
        call_id=alert["call_id"],
        alert_id=alert_id,
        sync_status=sync_status,
        freshdesk_ticket_id=alert.get("freshdesk_ticket_id"),
        ticket_number=alert.get("ticket_number"),
    )


def _alert_description(alert: dict, elder: dict, entries: list[dict]) -> str:
    e = html.escape
    rows = "".join(
        f"<li>{e(x['type'])}: {e(_describe_value(x['value']))}"
        f"{' (undone)' if x.get('undone') else ''}</li>"
        for x in entries
    )
    return (
        f"<p><b>{e(elder.get('name', ''))}</b>, {elder.get('age', '')}, {e(elder.get('city', ''))}"
        f" · phone {e(elder.get('phone', ''))}</p>"
        f"<p><b>Rule {e(alert['rule_id'])} ({e(alert['level'])}):</b> {e(alert['reason'])}</p>"
        f"<p>Care-log entries from this call (each read back and confirmed by the elder):</p>"
        f"<ul>{rows or '<li>none</li>'}</ul>"
        f"<p>Call {e(alert['call_id'])}. Care manager callback promised by "
        f"{e(str(alert.get('callback_by', '')))}.</p>"
        "<p><i>Raised automatically by RozCare. Alert levels come from deterministic rules, "
        "not from the AI model. Synthetic demo data.</i></p>"
    )


def _describe_value(value: dict) -> str:
    return ", ".join(f"{k}={v}" for k, v in value.items() if v not in (None, ""))
