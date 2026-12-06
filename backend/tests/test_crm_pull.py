"""CRM -> RozCare: a ticket closed in the CRM closes the alert and its pending visit here."""

from typing import Any

from app.integrations import ticket_sync
from app.integrations.ticketing import TicketingError
from app.store import Store, get_store


class FakeCRM:
    provider = "Salesforce"
    enabled = True

    def __init__(self, statuses: dict[str, dict[str, Any]]) -> None:
        self.statuses = statuses

    async def ticket_status(self, ticket_id: Any) -> dict[str, Any]:
        if ticket_id not in self.statuses:
            raise TicketingError("HTTP 404")
        return self.statuses[ticket_id]


async def _alert(store: Store, ticket: str | None, state: str = "open") -> dict[str, Any]:
    alert = await store.create_alert(
        {
            "elder_id": "kamla",
            "call_id": "c1",
            "level": "red",
            "rule_id": "R-07",
            "reason": "BP plus dizziness",
        }  # fmt: skip
    )
    return await store.update_alert(alert["id"], freshdesk_ticket_id=ticket, state=state)


async def test_closed_case_closes_alert_and_pending_visit() -> None:
    store = get_store()
    alert = await _alert(store, "500A")
    visit = await store.create_visit(
        {
            "elder_id": "kamla",
            "alert_id": alert["id"],
            "call_id": "c1",
            "kind": "nurse",
            "proposed_time": "10 AM",
        }  # fmt: skip
    )
    crm = FakeCRM({"500A": {"status": "Closed", "closed": True}})
    changed = await ticket_sync.pull_ticket_updates(store, crm)
    assert [a["id"] for a in changed] == [alert["id"]]
    after = await store.get_alert(alert["id"])
    assert after["state"] == "closed" and after["crm_status"] == "Closed"
    assert (await store.get_visit(visit["id"]))["state"] == "rejected"
    assert await ticket_sync.pull_ticket_updates(store, crm) == []  # closed alerts are skipped


async def test_status_change_is_recorded_and_errors_are_skipped() -> None:
    store = get_store()
    working = await _alert(store, "500B")
    missing = await _alert(store, "500C")
    no_ticket = await _alert(store, None)
    crm = FakeCRM({"500B": {"status": "Escalated", "closed": False}})
    changed = await ticket_sync.pull_ticket_updates(store, crm)
    assert [a["id"] for a in changed] == [working["id"]]
    assert (await store.get_alert(working["id"]))["state"] == "open"
    assert (await store.get_alert(working["id"]))["crm_status"] == "Escalated"
    assert "crm_status" not in (await store.get_alert(missing["id"]))
    assert "crm_status" not in (await store.get_alert(no_ticket["id"]))
