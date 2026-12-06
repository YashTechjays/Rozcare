"""Tool behaviour against a seeded memory store (Freshdesk mocked where it matters)."""

import json
from datetime import UTC, datetime

import httpx
import pytest

from app import background, tools
from app.config import get_settings
from app.integrations import ticket_sync
from app.integrations.freshdesk import FreshdeskClient
from tests.readback import confirmed, speech_log

NOW = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)  # 6:30 PM IST


@pytest.fixture
async def ctx(seeded_store):
    elder = await seeded_store.get_elder("kamla")
    call = await seeded_store.create_call("kamla", "web", "hi")
    manager = await seeded_store.get_care_manager()
    ended: list[str] = []
    context = tools.ToolContext(
        store=seeded_store,
        freshdesk=FreshdeskClient("", ""),
        settings=get_settings(),
        elder=elder,
        call_id=call["id"],
        care_manager=manager,
        request_end=ended.append,
        now=lambda: NOW,
    )
    context.ended = ended  # type: ignore[attr-defined]
    return context


async def active_entries(ctx):
    return [e for e in await ctx.store.care_log_for_call(ctx.call_id) if not e["undone"]]


DOSE = {"medicine": "Amlodipine", "taken": True, "time": "evening", "elder_confirmed": True}


async def test_first_write_call_only_stages_the_entry(ctx) -> None:
    speech_log(ctx)
    result = await tools.dispatch(ctx, "log_dose", DOSE)
    assert result["status"] == "read_back_required"
    assert "Amlodipine taken" in result["entry"]
    assert await active_entries(ctx) == []
    audit = await ctx.store.list_audit(ctx.call_id)
    assert audit[0]["tool"] == "log_dose" and audit[0]["latency_ms"] >= 0


async def test_commit_without_read_back_and_answer_is_refused(ctx, monkeypatch) -> None:
    monkeypatch.setattr(tools, "ANSWER_WAIT_S", 0.2)
    log = speech_log(ctx)
    log.append(("user", "BP ki goli le li"))
    await tools.dispatch(ctx, "log_dose", DOSE)
    # the model ignores the read-back and calls again straight away (elder_confirmed=true)
    result = await tools.dispatch(ctx, "log_dose", DOSE)
    assert result["status"] == "not_logged"
    log.append(("agent", "Aapne shaam ki Amlodipine le li. Sahi hai?"))  # read back, no answer
    result = await tools.dispatch(ctx, "log_dose", DOSE)
    assert result["status"] == "not_logged"
    assert await active_entries(ctx) == []


async def test_elder_saying_no_to_the_read_back_blocks_the_write(ctx) -> None:
    result = await confirmed(ctx, "log_dose", DOSE, answer="Nahi nahi, galat hai")
    assert result["status"] == "not_logged" and result["elder_said"] == "Nahi nahi, galat hai"
    assert await active_entries(ctx) == []


async def test_yes_after_read_back_saves_once(ctx) -> None:
    result = await confirmed(ctx, "log_dose", DOSE, answer="हाँ जी, सही है।")
    assert result["status"] == "logged"
    assert len(await active_entries(ctx)) == 1


async def test_changed_values_need_a_new_read_back(ctx) -> None:
    log = speech_log(ctx)
    await tools.dispatch(ctx, "log_dose", DOSE)
    log.extend([("agent", "Amlodipine le li, sahi hai?"), ("user", "nahi, nahi li")])
    corrected = await tools.dispatch(ctx, "log_dose", DOSE | {"taken": False})
    assert corrected["status"] == "read_back_required"
    log.extend([("agent", "Amlodipine nahi li, sahi hai?"), ("user", "haan")])
    saved = await tools.dispatch(ctx, "log_dose", DOSE | {"taken": False})
    assert saved["status"] == "logged" and saved["taken"] is False


async def test_read_back_spoken_before_the_first_call_counts(ctx) -> None:
    log = speech_log(ctx)
    log.extend([("user", "khana kha liya, mood theek hai"), ("agent", "Mood theek, sahi hai?")])
    mood = {"mood_word": "theek", "score": 3}
    assert (await tools.dispatch(ctx, "log_mood", mood))["status"] == "read_back_required"
    log.append(("user", "haan ji"))
    assert (await tools.dispatch(ctx, "log_mood", mood))["status"] == "logged"


async def test_possible_emergency_is_logged_without_read_back(ctx) -> None:
    speech_log(ctx)
    result = await tools.dispatch(
        ctx,
        "log_symptom",
        {"symptom": "fall (gir gayi)", "since": "just now", "severity": "severe"},
    )
    assert result["status"] == "logged"
    assert result["rules"]["level"] == "red" and result["rules"]["rule_id"] == "R-01"


def test_answer_verdict() -> None:
    assert tools._answer_verdict("nahi ji") == "no"
    assert tools._answer_verdict("नहीं, शाम वाली") == "no"
    assert tools._answer_verdict("haan ji, aur kuch nahi") == "yes"
    assert tools._answer_verdict("जी हाँ") == "yes"
    assert tools._answer_verdict("Ji.") == "yes"
    assert tools._answer_verdict("Ji, suniye, kya koi ghar par aa sakta hai?") == "unclear"


async def test_unclear_answer_keeps_entry_staged_until_a_clear_yes(ctx) -> None:
    log = speech_log(ctx)
    mood = {"mood_word": "theek", "score": 3}
    await tools.dispatch(ctx, "log_mood", mood)
    log.extend([("agent", "Mann theek hai, sahi hai?"), ("user", "Ji, suniye, koi aa sakta hai?")])
    assert (await tools.dispatch(ctx, "log_mood", mood))["status"] == "not_logged"
    log.extend([("agent", "Main puchh leti hoon. Mann theek hai, sahi hai?"), ("user", "haan")])
    assert (await tools.dispatch(ctx, "log_mood", mood))["status"] == "logged"


async def test_correction_keeps_only_the_evening_dose(ctx) -> None:
    await confirmed(
        ctx,
        "log_dose",
        {"medicine": "Metformin", "taken": True, "time": "morning", "elder_confirmed": True},
    )
    undo = await tools.dispatch(ctx, "undo_last_action", {})
    assert undo["status"] == "undone" and undo["medicine"] == "Metformin"
    await confirmed(
        ctx,
        "log_dose",
        {"medicine": "BP ki goli", "taken": True, "time": "evening", "elder_confirmed": True},
    )
    entries = await active_entries(ctx)
    assert [(e["value"]["medicine"], e["value"]["time"]) for e in entries] == [
        ("Amlodipine", "evening")
    ]
    assert entries[0]["value"]["medicine_class"] == "antihypertensive"


async def test_bp_dose_plus_dizziness_raises_red_alert_from_rules(ctx) -> None:
    await confirmed(
        ctx,
        "log_dose",
        {"medicine": "Amlodipine", "taken": True, "time": "evening", "elder_confirmed": True},
    )
    await confirmed(
        ctx,
        "log_symptom",
        {
            "symptom": "dizziness (chakkar)",
            "since": "afternoon",
            "severity": "moderate",
            "elder_confirmed": True,
        },
    )
    rules = await tools.dispatch(ctx, "check_rules", {})
    assert (rules["level"], rules["rule_id"]) == ("red", "R-07")

    # the model asks for amber; the rules engine decides red
    alert = await tools.dispatch(ctx, "raise_alert", {"level": "amber", "reason": "dizzy"})
    assert alert["status"] == "raised" and alert["level"] == "red" and alert["rule_id"] == "R-07"
    assert alert["callback_by"] == "7:00 PM"  # 6:30 PM IST + 30 min
    assert "Sunita didi" in alert["say"]

    again = await tools.dispatch(ctx, "raise_alert", {"level": "red", "reason": "dizzy"})
    assert again["alert_id"] == alert["alert_id"]  # no duplicate alert
    await background.drain()
    stored = await ctx.store.get_alert(alert["alert_id"])
    assert stored["sync_status"] == "disabled"  # no Freshdesk configured in tests


async def test_a_second_call_the_same_day_reuses_the_open_alert(ctx) -> None:
    import dataclasses

    await confirmed(
        ctx, "log_symptom", {"symptom": "chakkar", "since": "afternoon", "severity": "mild"}
    )
    await confirmed(ctx, "log_dose", {"medicine": "Amlodipine", "taken": True, "time": "evening"})
    first = await tools.dispatch(ctx, "raise_alert", {"level": "red", "reason": "dizzy"})
    assert first["rule_id"] == "R-07"

    # the evening call: a new BP dose re-matches R-07 with this afternoon's dizziness
    call2 = await ctx.store.create_call("kamla", "web", "hi")
    ctx2 = dataclasses.replace(ctx, call_id=call2["id"], staged={}, committed={})
    dose = await confirmed(
        ctx2, "log_dose", {"medicine": "Amlodipine", "taken": True, "time": "evening"}
    )
    assert dose["status"] == "logged" and "alert" not in dose  # no new alert news
    again = await tools.dispatch(ctx2, "raise_alert", {"level": "red", "reason": "dizzy"})
    assert again["alert_id"] == first["alert_id"]
    visit = await tools.dispatch(
        ctx2, "request_visit", {"kind": "nurse visit", "proposed_time": "tomorrow"}
    )
    stored = await ctx.store.get_visit(visit["visit_id"])
    assert stored["alert_id"] == first["alert_id"]  # the note lands on the existing ticket
    assert len(await ctx.store.list_alerts(elder_id="kamla")) == 1


async def test_raise_alert_refused_when_rules_are_green(ctx) -> None:
    result = await tools.dispatch(ctx, "raise_alert", {"level": "red", "reason": "feels off"})
    assert result["status"] == "not_raised"
    assert await ctx.store.list_alerts(call_id=ctx.call_id) == []


async def test_request_visit_is_pending_approval(ctx) -> None:
    result = await tools.dispatch(
        ctx, "request_visit", {"kind": "nurse visit", "proposed_time": "tomorrow morning"}
    )
    assert result["status"] == "pending_approval"
    assert "not booked" in result["say"]
    visit = await ctx.store.get_visit(result["visit_id"])
    assert visit["state"] == "pending_approval"


async def test_bad_arguments_are_returned_not_raised(ctx) -> None:
    result = await confirmed(
        ctx, "log_mood", {"mood_word": "udaas", "score": 9, "elder_confirmed": True}
    )
    assert result["status"] == "error"
    missing = await confirmed(ctx, "log_symptom", {"symptom": "x"})
    assert missing["status"] == "error"
    unknown = await tools.dispatch(ctx, "book_doctor", {})
    assert unknown["status"] == "error"


async def test_care_plan_and_end_call(ctx) -> None:
    plan = await tools.dispatch(ctx, "get_care_plan", {})
    assert [m["name"] for m in plan["medicines"]] == ["Metformin", "Amlodipine"]
    assert plan["care_manager"] == "Sunita didi"
    assert all("phone" not in c for c in plan["contacts"])  # no phone numbers to the model

    # mood was never asked: one reminder, then the call ends on the second try
    first = await tools.dispatch(ctx, "end_call", {"summary": "All well."})
    assert first["status"] == "not_yet" and first["missing"] == ["mood"]
    assert ctx.ended == []
    result = await tools.dispatch(ctx, "end_call", {"summary": "All well."})
    assert result["status"] == "ending"
    assert ctx.ended == ["All well."]
    assert (await ctx.store.get_call(ctx.call_id))["summary"] == "All well."


async def test_end_call_does_not_hold_an_elder_who_says_goodbye(ctx) -> None:
    ctx.speech = lambda: [("agent", "Aur kuch?"), ("user", "Bas ji, ab rakhti hoon.")]
    result = await tools.dispatch(ctx, "end_call", {"summary": "Short call."})
    assert result["status"] == "ending"


def test_saved_summary_takes_alert_levels_from_the_rules_engine() -> None:
    alerts = [
        {
            "level": "red",
            "rule_id": "R-07",
            "reason": "BP medicine plus dizziness",
            "callback_by": "12:30 PM",
        }
    ]
    out = tools._with_alert_facts("Logged dizziness and raised an amber alert.", alerts)
    assert "amber" not in out
    assert out == (
        "Logged dizziness and raised an alert. Alerts from the rules engine: RED R-07 "
        "(BP medicine plus dizziness), callback by 12:30 PM."
    )
    assert tools._with_alert_facts("All well.", []) == "All well."


async def test_notify_family_records_console_message(ctx) -> None:
    result = await tools.dispatch(ctx, "notify_family", {"text": "Kamla ji felt dizzy."})
    assert result == {"status": "recorded", "to": "son"}
    notes = await ctx.store.list_notifications(call_id=ctx.call_id)
    assert notes[0]["channel"] == "console" and notes[0]["to_name"] == "Rohit Sharma"


async def test_alert_and_visit_sync_to_freshdesk(ctx) -> None:
    requests: list[tuple[str, str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, request.url.path, json.loads(request.content)))
        if request.url.path == "/api/v2/tickets":
            return httpx.Response(201, json={"id": 101})
        return httpx.Response(200, json={})

    ctx.freshdesk = FreshdeskClient("demo", "key", transport=httpx.MockTransport(handler))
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
    alert = await tools.dispatch(ctx, "raise_alert", {"level": "red", "reason": "dizzy"})
    visit = await tools.dispatch(
        ctx, "request_visit", {"kind": "nurse visit", "proposed_time": "tomorrow 10 AM"}
    )
    await background.drain()

    stored = await ctx.store.get_alert(alert["alert_id"])
    assert stored["freshdesk_ticket_id"] == 101 and stored["sync_status"] == "synced"
    create = requests[0]
    assert create[2]["subject"] == "[RED] Kamla Sharma — BP medicine plus dizziness"
    assert create[2]["priority"] == 4 and create[2]["tags"] == ["rozcare", "red", "R-07"]
    # the visit note waits for the ticket, then sets the ticket to Pending
    assert ("PUT", "/api/v2/tickets/101", {"status": 3}) in requests
    assert any(path == "/api/v2/tickets/101/notes" for _, path, _ in requests)
    assert (await ctx.store.get_visit(visit["visit_id"]))["sync_status"] == "synced"

    # console approval: visit approved, ticket note + back to Open
    visit_doc = await ctx.store.update_visit(
        visit["visit_id"], state="approved", approved_by="Sunita Verma", approved_at="now"
    )
    await ticket_sync.note_visit_decision(ctx.store, ctx.freshdesk, visit_doc["id"])
    assert requests[-1] == ("PUT", "/api/v2/tickets/101", {"status": 2})


async def test_failed_ticket_marks_alert_sync_failed(ctx) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    ctx.freshdesk = FreshdeskClient(
        "demo", "key", transport=httpx.MockTransport(handler), backoff_s=0
    )
    await confirmed(
        ctx,
        "log_symptom",
        {"symptom": "chest pain", "since": "now", "severity": "severe", "elder_confirmed": True},
    )
    alert = await tools.dispatch(ctx, "raise_alert", {"level": "red", "reason": "chest pain"})
    await background.drain()
    stored = await ctx.store.get_alert(alert["alert_id"])
    assert stored["rule_id"] == "R-01" and stored["sync_status"] == "sync_failed"


async def test_calling_again_after_save_does_not_restage(ctx) -> None:
    assert (await confirmed(ctx, "log_dose", DOSE))["status"] == "logged"
    again = await tools.dispatch(ctx, "log_dose", DOSE)
    assert again["status"] == "already_logged"
    assert len(await active_entries(ctx)) == 1


async def test_confirmed_entry_is_saved_even_if_the_model_skips_the_commit(ctx) -> None:
    """Live run 5: the agent heard "haan" for Amlodipine but went straight to the next topic."""
    log = speech_log(ctx)
    await tools.dispatch(ctx, "log_dose", DOSE)
    log.extend([("agent", "Amlodipine le li, sahi hai?"), ("user", "Haan ji, sahi hai.")])
    symptom = {"symptom": "dizziness (chakkar)", "since": "afternoon", "severity": "mild"}
    staged = await tools.dispatch(ctx, "log_symptom", symptom)  # no commit call for the dose
    assert staged["status"] == "read_back_required"
    assert [e["value"]["medicine"] for e in await active_entries(ctx)] == ["Amlodipine"]
    audit = await ctx.store.list_audit(ctx.call_id)
    assert any(a["tool"] == "server_settle" for a in audit)

    log.extend([("agent", "Dopahar se halka chakkar, sahi hai?"), ("user", "haan")])
    saved = await tools.dispatch(ctx, "log_symptom", symptom)
    # the alert exists without the model calling raise_alert, and the reply says what to tell
    assert saved["rules"]["rule_id"] == "R-07"
    assert saved["alert"]["level"] == "red" and "callback_by" in saved["alert"]
    alerts = await ctx.store.list_alerts(call_id=ctx.call_id)
    assert [a["rule_id"] for a in alerts] == ["R-07"]
    # a later raise_alert from the model reuses the same alert
    again = await tools.dispatch(ctx, "raise_alert", {"level": "red", "reason": "dizzy"})
    assert again["alert_id"] == alerts[0]["id"]


async def test_end_of_call_settle_saves_a_confirmed_mood_and_drops_a_denied_dose(ctx) -> None:
    log = speech_log(ctx)
    await tools.dispatch(ctx, "log_dose", DOSE)
    log.extend([("agent", "Amlodipine le li, sahi hai?"), ("user", "nahi, abhi nahi li")])
    await tools.dispatch(ctx, "log_mood", {"mood_word": "udaas", "score": 2})
    log.extend([("agent", "Mann udaas hai, sahi hai?"), ("user", "haan ji")])
    saved = await tools.settle_staged(ctx)
    assert [e["type"] for e in saved] == ["mood"]
    assert [e["type"] for e in await active_entries(ctx)] == ["mood"]
    alerts = await ctx.store.list_alerts(call_id=ctx.call_id)
    assert [a["rule_id"] for a in alerts] == ["R-05"]  # low mood → amber, server-side


async def test_latest_answer_counts_after_a_second_read_back(ctx) -> None:
    """Live run 6: "nahi" to the first read-back, then "haan" to the repeated one."""
    log = speech_log(ctx)
    await tools.dispatch(ctx, "log_dose", DOSE)
    log.extend(
        [
            ("agent", "Amlodipine le li. Sahi hai?"),
            ("user", "Nahi ji, aur kuch nahi."),
            ("agent", "Kya yeh baat sahi hai ki aapne Amlodipine le li?"),
            ("user", "Haan ji, sahi hai."),
        ]
    )
    assert (await tools.dispatch(ctx, "log_dose", DOSE))["status"] == "logged"


async def test_alert_and_visit_sync_to_salesforce(ctx) -> None:
    from app.integrations.salesforce import SalesforceClient

    calls: list[tuple[str, str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/services/oauth2/token":
            return httpx.Response(
                200, json={"access_token": "t", "instance_url": "https://sf.test"}
            )
        body = json.loads(request.content) if request.content else {}
        calls.append((request.method, request.url.path, body))
        if request.method == "POST" and request.url.path.endswith("/sobjects/Case"):
            return httpx.Response(201, json={"id": "500AA"})
        if request.method == "GET":
            return httpx.Response(200, json={"CaseNumber": "00001042"})
        return httpx.Response(201 if request.method == "POST" else 204, json={})

    ctx.freshdesk = SalesforceClient(
        "https://sf.test", "id", "s", transport=httpx.MockTransport(handler)
    )
    await confirmed(
        ctx,
        "log_dose",
        {"medicine": "Amlodipine", "taken": True, "time": "evening", "elder_confirmed": True},
    )
    await confirmed(
        ctx,
        "log_symptom",
        {"symptom": "chakkar", "since": "afternoon", "severity": "mild", "elder_confirmed": True},
    )
    alert = await tools.dispatch(ctx, "raise_alert", {"level": "red", "reason": "dizzy"})
    await tools.dispatch(ctx, "request_visit", {"kind": "nurse visit", "proposed_time": "today"})
    await background.drain()

    stored = await ctx.store.get_alert(alert["alert_id"])
    assert stored["freshdesk_ticket_id"] == "500AA" and stored["ticket_number"] == "00001042"
    assert stored["sync_status"] == "synced"
    case = calls[0][2]
    assert case["Subject"] == "[RED] Kamla Sharma — BP medicine plus dizziness"
    assert case["Priority"] == "High" and case["Status"] == "New"
    # the visit request lands as an internal comment, and the Case waits for the care manager
    assert ("POST", "/services/data/v62.0/sobjects/CaseComment") in [(m, p) for m, p, _ in calls]
    assert ("PATCH", "/services/data/v62.0/sobjects/Case/500AA", {"Status": "Escalated"}) in calls


def test_ticket_client_follows_settings(monkeypatch) -> None:
    from app.config import get_settings
    from app.integrations.ticket_sync import get_ticket_client

    for env, provider in (
        ({"SALESFORCE_INSTANCE_URL": "https://x.my.salesforce.com", "SALESFORCE_CLIENT_ID": "c",
          "SALESFORCE_CLIENT_SECRET": "s"}, "Salesforce"),
        ({"SALESFORCE_INSTANCE_URL": "https://x.my.salesforce.com", "SALESFORCE_CLIENT_ID": "c",
          "TICKETING_PROVIDER": "freshdesk"}, "Freshdesk"),
        ({"SALESFORCE_INSTANCE_URL": "", "SALESFORCE_CLIENT_ID": ""}, "Freshdesk"),
    ):  # fmt: skip
        for key in ("SALESFORCE_INSTANCE_URL", "SALESFORCE_CLIENT_ID", "SALESFORCE_CLIENT_SECRET",
                    "TICKETING_PROVIDER"):  # fmt: skip
            monkeypatch.setenv(key, "")  # blank, not unset: a developer's .env must not leak in
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        get_settings.cache_clear()
        get_ticket_client.cache_clear()
        assert get_ticket_client().provider == provider
    get_settings.cache_clear()
    get_ticket_client.cache_clear()
