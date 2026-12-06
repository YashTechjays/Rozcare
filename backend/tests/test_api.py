"""Console REST API: elders, alert queue, approvals (with a live call being informed)."""

import pytest
from fastapi.testclient import TestClient

from app import calls, tools
from app.config import get_settings
from app.integrations.freshdesk import FreshdeskClient
from app.main import app
from tests.readback import confirmed


class FakeSession:
    def __init__(self) -> None:
        self.informed: list[str] = []
        self.transcript = [
            {"t": "2026-12-05T13:00:00+00:00", "speaker": "agent", "text": "Namaste"}
        ]

        class Timer:
            records: list = []

            @staticmethod
            def summary() -> dict:
                return {"turns_measured": 0, "barge_ins": 0}

        self.timer = Timer()
        self.dropped_frames = 0

    def inform(self, text: str) -> bool:
        self.informed.append(text)
        return True


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


async def _alert_with_visit(call_id: str) -> tuple[str, str]:
    from app.store import get_store

    store = get_store()
    ctx = tools.ToolContext(
        store=store,
        freshdesk=FreshdeskClient("", ""),
        settings=get_settings(),
        elder=await store.get_elder("kamla"),
        call_id=call_id,
        care_manager=await store.get_care_manager(),
    )
    await confirmed(
        ctx,
        "log_dose",
        {"medicine": "Amlodipine", "taken": True, "time": "evening", "elder_confirmed": True},
    )
    await confirmed(
        ctx,
        "log_symptom",
        {
            "symptom": "chakkar",
            "since": "afternoon",
            "severity": "moderate",
            "elder_confirmed": True,
        },
    )
    await tools.dispatch(ctx, "check_rules", {})
    alert = await tools.dispatch(ctx, "raise_alert", {"level": "red", "reason": "dizzy"})
    visit = await tools.dispatch(
        ctx, "request_visit", {"kind": "nurse visit", "proposed_time": "tomorrow 10 AM"}
    )
    return alert["alert_id"], visit["visit_id"]


def test_elders_are_seeded_and_scheduled(client) -> None:
    elders = client.get("/api/elders").json()
    assert len(elders) == 5
    assert {e["status"] for e in elders} == {"scheduled"}
    assert client.get("/api/config").json()["freshdesk_enabled"] is False


def test_create_call_unknown_elder(client) -> None:
    assert client.post("/api/calls", json={"elder_id": "nobody"}).status_code == 404


def test_alert_queue_and_visit_approval_informs_live_call(client) -> None:
    call = client.post("/api/calls", json={"elder_id": "kamla"}).json()
    alert_id, visit_id = client.portal.call(_alert_with_visit, call["id"])
    live = FakeSession()
    calls.ACTIVE[call["id"]] = live  # pretend the call is still in progress

    queue = client.get("/api/alerts").json()
    assert queue[0]["id"] == alert_id and queue[0]["level"] == "red"
    assert queue[0]["visits"][0]["state"] == "pending_approval"
    assert client.get("/api/elders").json()[0]["status"] in {"alert", "scheduled"}

    approved = client.post(f"/api/visits/{visit_id}/decision", json={"decision": "approve"})
    assert approved.json()["state"] == "approved"
    assert approved.json()["approved_by"] == "Sunita Verma"
    assert "approved" in live.informed[0] and "Sunita didi" in live.informed[0]
    # a second decision is a conflict
    again = client.post(f"/api/visits/{visit_id}/decision", json={"decision": "reject"})
    assert again.status_code == 409

    detail = client.get(f"/api/calls/{call['id']}").json()
    kinds = [i["kind"] for i in detail["timeline"]]
    assert {"turn", "care_log", "rules", "alert", "visit"} <= set(kinds)
    assert detail["live"] is True

    closed = client.post(f"/api/alerts/{alert_id}/decision", json={"decision": "reject"})
    assert closed.json()["state"] == "rejected"
    calls.ACTIVE.clear()


def test_kamla_shows_alert_status(client) -> None:
    call = client.post("/api/calls", json={"elder_id": "kamla"}).json()
    client.portal.call(_alert_with_visit, call["id"])
    status = {e["id"]: e["status"] for e in client.get("/api/elders").json()}
    assert status["kamla"] == "alert" and status["mary"] == "scheduled"


def test_test_runs_round_trip(client) -> None:
    tests = client.get("/api/tests").json()
    assert len(tests) == 12 and tests[0]["id"] == "T01" and tests[0]["run"] is None
    call = client.post("/api/calls", json={"elder_id": "kamla"}).json()
    client.portal.call(_alert_with_visit, call["id"])
    saved = client.put(
        "/api/tests/T02",
        json={"call_id": call["id"], "checks": {"Red alert R-07 raised": True}, "notes": "ok"},
    )
    assert saved.status_code == 200
    t02 = next(t for t in client.get("/api/tests").json() if t["id"] == "T02")
    assert t02["run"]["checks"] == {"Red alert R-07 raised": True}
    assert t02["auto"]["alerts"] == ["red R-07"]
    assert t02["auto"]["doses_logged"] == ["Amlodipine (evening)"]
    assert client.put("/api/tests/T99", json={}).status_code == 404


def test_test_run_measured_results_for_an_outside_call(client) -> None:
    measured = {
        "ttfa_median_ms": 2100,
        "ttfa_p90_ms": 2600,
        "barge_ins": 1,
        "alerts": ["red R-07"],
        "ticket_created": False,
        "doses_logged": ["Amlodipine (evening)"],
    }
    client.put("/api/tests/T05", json={"call_id": "call_elsewhere", "measured": measured})
    t05 = next(t for t in client.get("/api/tests").json() if t["id"] == "T05")
    assert t05["auto"] == measured
    # ticking a check on the /tests page (no "measured" in the body) keeps the measurements
    client.put("/api/tests/T05", json={"call_id": "call_elsewhere", "checks": {"x": True}})
    t05 = next(t for t in client.get("/api/tests").json() if t["id"] == "T05")
    assert t05["auto"] == measured and t05["run"]["checks"] == {"x": True}
