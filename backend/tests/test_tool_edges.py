"""Edge cases for the tools the model calls: odd wording, wrong arguments, repeats."""

from datetime import UTC, datetime

import pytest

from app import tools
from app.config import get_settings
from app.integrations.freshdesk import FreshdeskClient
from tests.readback import confirmed, speech_log

NOW = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)


@pytest.fixture
async def ctx(seeded_store):
    call = await seeded_store.create_call("kamla", "web", "hi")
    return tools.ToolContext(
        store=seeded_store,
        freshdesk=FreshdeskClient("", ""),
        settings=get_settings(),
        elder=await seeded_store.get_elder("kamla"),
        call_id=call["id"],
        care_manager=await seeded_store.get_care_manager(),
        now=lambda: NOW,
    )


async def entries(ctx, kind):
    return [e for e in await ctx.store.care_log_for_call(ctx.call_id) if e["type"] == kind]


# --- the alert never depends on which words the model passed -------------------------------


@pytest.mark.parametrize(
    ("said", "rule_word"),
    [
        ("she fell down in the bathroom", "fall"),
        ("gir gayi", "fall"),
        ("seene mein dard", "chest pain"),
        ("सीने में दर्द", "chest pain"),
        ("saans nahi aa rahi", "breathlessness"),
        ("short of breath", "breathlessness"),
        ("बेहोश हो गई", "unconscious"),
        ("fainted", "unconscious"),
    ],
)
async def test_emergency_wording_in_any_language_raises_the_red_rule(ctx, said, rule_word) -> None:
    out = await tools.dispatch(
        ctx, "log_symptom", {"symptom": said, "since": "now", "severity": "severe"}
    )
    assert out["status"] == "logged", "an emergency is saved at once, no read-back"
    assert rule_word in (await entries(ctx, "symptom"))[0]["value"]["symptom"]
    assert out["rules"]["level"] == "red" and out["rules"]["rule_id"] == "R-01"


@pytest.mark.parametrize("said", ["I feel dizzy", "giddy", "चक्कर आ रहा है", "light headed"])
async def test_dizzy_in_any_wording_plus_bp_tablet_is_red(ctx, said) -> None:
    await confirmed(ctx, "log_dose", {"medicine": "BP ki goli", "taken": True, "time": "evening"})
    out = await confirmed(
        ctx, "log_symptom", {"symptom": said, "since": "morning", "severity": "mild"}
    )
    assert out["status"] == "logged"
    assert out["rules"]["rule_id"] == "R-07" and out["rules"]["level"] == "red"


async def test_a_plain_cold_gets_no_false_alarm(ctx) -> None:
    out = await tools.dispatch(
        ctx, "log_symptom", {"symptom": "runny nose", "since": "2 days", "severity": "mild"}
    )
    assert out["status"] == "logged" and out["rules"]["level"] == "green"


# --- medicines -----------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["", "a", "Paracetamol", "मेटफॉर्मिन", "   "])
async def test_a_medicine_not_on_the_care_plan_is_never_logged(ctx, name) -> None:
    out = await tools.dispatch(
        ctx, "log_dose", {"medicine": name, "taken": True, "time": "evening"}
    )
    assert out["status"] == "not_logged" and "care plan" in out["error"]
    assert await entries(ctx, "dose") == []


@pytest.mark.parametrize(
    "name", ["Amlodipine", "amlodipine 5 mg", "BP ki goli", "blood pressure tablet"]
)
async def test_care_plan_medicine_is_found_by_name_or_purpose(ctx, name) -> None:
    out = await confirmed(ctx, "log_dose", {"medicine": name, "taken": True, "time": "evening"})
    assert out["status"] == "logged" and out["medicine"] == "Amlodipine"


async def test_same_dose_twice_is_saved_once(ctx) -> None:
    args = {"medicine": "Amlodipine", "taken": True, "time": "evening"}
    await confirmed(ctx, "log_dose", args)
    again = await tools.dispatch(ctx, "log_dose", args)
    assert again["status"] == "already_logged"
    assert len(await entries(ctx, "dose")) == 1


async def test_yes_that_contradicts_a_not_taken_read_back_is_not_a_confirmation(ctx) -> None:
    args = {"medicine": "Amlodipine", "taken": False, "time": "evening"}
    out = await confirmed(ctx, "log_dose", args, answer="Haan ji, li thi maine")
    assert out["status"] == "not_logged"
    assert await entries(ctx, "dose") == []


async def test_haan_nahi_li_confirms_a_not_taken_read_back(ctx) -> None:
    args = {"medicine": "Amlodipine", "taken": False, "time": "evening"}
    out = await confirmed(ctx, "log_dose", args, answer="Haan, nahi li")
    assert out["status"] == "logged" and out["taken"] is False


# --- yes / no words ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "verdict"),
    [
        ("haan ji", "yes"),
        ("Haan haan, bilkul sahi", "yes"),
        ("theek hai", "yes"),
        ("yeah right", "yes"),
        ("ok ok", "yes"),
        ("hmm", "unclear"),
        ("haan nahi li", "unclear"),
        ("bilkul nahi", "no"),
        ("accha", "yes"),
        ("हाँ जी", "yes"),
        ("nahi nahi", "no"),
        ("नहीं", "no"),
        ("galat hai", "no"),
        ("no", "no"),
        ("haan lekin subah li thi", "unclear"),
        ("yes but only half", "unclear"),
        ("", "unclear"),
        ("kya?", "unclear"),
        ("sorry, what did you say", "unclear"),
        ("mujhe yaad nahi", "no"),
    ],
)
def test_answer_verdict(said, verdict) -> None:
    assert tools._answer_verdict(said) == verdict


# --- wrong arguments from the model --------------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("log_symptom", {"symptom": "cough", "since": "1d", "severity": "terrible"}),
        ("log_symptom", {"symptom": "cough", "since": "1d"}),
        ("log_mood", {"mood_word": "ok", "score": 0}),
        ("log_mood", {"mood_word": "ok", "score": 9}),
        ("log_mood", {"mood_word": "ok", "score": "high"}),
        ("log_dose", {"medicine": "Amlodipine"}),
        ("remember", {"kind": "gossip", "note": "x"}),
        ("remember", {"kind": "family"}),
        ("raise_alert", {"level": "purple", "reason": "x"}),
        ("no_such_tool", {}),
    ],
)
async def test_bad_arguments_come_back_as_an_error_not_a_crash(ctx, tool, args) -> None:
    out = await tools.dispatch(ctx, tool, args)
    assert out["status"] in {"error", "not_raised"}, out


async def test_dispatch_survives_none_args_and_extra_keys(ctx) -> None:
    assert (await tools.dispatch(ctx, "get_care_plan", None))["name"].startswith("Kamla")
    out = await tools.dispatch(ctx, "get_care_plan", {"unexpected": 1})
    assert out["status"] == "error"


async def test_severity_is_case_and_space_insensitive(ctx) -> None:
    out = await tools.dispatch(
        ctx, "log_symptom", {"symptom": "gir gayi", "since": "now", "severity": " SEVERE "}
    )
    assert out["status"] == "logged"


# --- undo, remember, end -------------------------------------------------------------------


async def test_undo_with_nothing_logged_and_twice(ctx) -> None:
    assert (await tools.dispatch(ctx, "undo_last_action", {}))["status"] == "nothing_to_undo"
    await tools.dispatch(ctx, "log_mood", {"mood_word": "low", "score": 2})
    assert (await tools.dispatch(ctx, "undo_last_action", {}))["status"] == "undone"
    assert (await tools.dispatch(ctx, "undo_last_action", {}))["status"] == "nothing_to_undo"


async def test_remember_with_a_huge_or_unicode_note_is_safe(ctx) -> None:
    out = await tools.dispatch(ctx, "remember", {"kind": "other", "note": "नमस्ते " * 5000})
    assert out["status"] == "saved"


async def test_end_call_twice_does_not_crash(ctx) -> None:
    speech_log(ctx)
    await tools.dispatch(ctx, "end_call", {"summary": "all fine"})
    again = await tools.dispatch(ctx, "end_call", {"summary": "all fine"})
    assert again["status"] in {"ending", "error"}


# --- found by review: wrong records and missed alerts ---------------------------------------


async def test_a_missed_dose_can_be_confirmed_with_nahi_li(ctx) -> None:
    args = {"medicine": "Amlodipine", "taken": False, "time": "evening"}
    out = await confirmed(ctx, "log_dose", args, answer="Nahi li maine")
    assert out["status"] == "logged" and out["taken"] is False


async def test_twice_a_day_tablet_logs_both_slots(ctx) -> None:
    ctx.elder["care_plan"]["medicines"][0]["times"] = ["morning", "night"]
    name = ctx.elder["care_plan"]["medicines"][0]["name"]
    first = await confirmed(ctx, "log_dose", {"medicine": name, "taken": True, "time": "subah"})
    second = await confirmed(ctx, "log_dose", {"medicine": name, "taken": True, "time": "raat"})
    assert first["status"] == second["status"] == "logged"
    assert name not in second["call_so_far"]["medicines_not_logged_yet"]
    assert [e["value"]["time"] for e in await entries(ctx, "dose")] == ["morning", "night"]


async def test_two_symptoms_in_one_call_are_two_entries(ctx) -> None:
    a = await confirmed(
        ctx, "log_symptom", {"symptom": "dizziness", "since": "morning", "severity": "moderate"}
    )
    b = await confirmed(
        ctx, "log_symptom", {"symptom": "headache", "since": "today", "severity": "moderate"}
    )
    assert a["status"] == b["status"] == "logged"
    assert len(await entries(ctx, "symptom")) == 2


async def test_talk_of_not_wanting_to_live_is_a_red_alert_with_a_callback(ctx) -> None:
    out = await tools.dispatch(
        ctx, "remember", {"kind": "message", "note": "She said she does not want to live"}
    )
    alert = (await ctx.store.list_alerts(call_id=ctx.call_id))[0]
    assert alert["level"] == "red" and alert["callback_by"] and alert["rule_id"] == "MSG"
    assert "will call by" in out["say"]


async def test_a_plain_message_stays_amber_and_promises_nothing(ctx) -> None:
    out = await tools.dispatch(
        ctx, "remember", {"kind": "message", "note": "Wants Rohit to call her"}
    )
    alert = (await ctx.store.list_alerts(call_id=ctx.call_id))[0]
    assert alert["level"] == "amber" and alert["callback_by"] == ""
    assert "Never promise" in out["say"]


async def test_plain_yes_still_skips_the_echo_after_the_agent_reacts(ctx) -> None:
    log = speech_log(ctx)
    log.extend(
        [("agent", "Aur Amlodipine li shaam ko?"), ("user", "Haan li"), ("agent", "Bahut achha!")]
    )
    out = await tools.dispatch(
        ctx, "log_dose", {"medicine": "Amlodipine", "taken": True, "time": "evening"}
    )
    assert out["status"] == "logged"


async def test_a_later_unrelated_yes_does_not_save_a_pending_entry(ctx) -> None:
    log = speech_log(ctx)
    args = {"medicine": "Amlodipine", "taken": False, "time": "evening"}
    first = await tools.dispatch(ctx, "log_dose", args)
    assert first["status"] == "read_back_required"
    log.extend(
        [
            ("agent", "Toh Amlodipine nahi li, theek?"),
            ("user", "kya?"),
            ("agent", "Aapka khana ho gaya?"),
            ("user", "haan ho gaya"),
        ]
    )
    await tools.dispatch(ctx, "check_rules", {})  # any other tool runs the safety-net save
    assert await entries(ctx, "dose") == []


# --- the closing: real concerns, what happens next, a wish for the time of day ---------------


async def close(ctx, **at):
    await tools.dispatch(ctx, "log_mood", {"mood_word": "okay", "score": 3})
    return (await tools.dispatch(ctx, "end_call", {"summary": "x"}))["say"]


async def test_closing_names_the_real_concerns_and_the_callback(ctx) -> None:
    await confirmed(ctx, "log_dose", {"medicine": "Amlodipine", "taken": False, "time": "evening"})
    await confirmed(
        ctx, "log_symptom", {"symptom": "dizziness", "since": "morning", "severity": "moderate"}
    )
    say = await close(ctx)
    assert "Amlodipine not taken" in say and "dizziness (moderate)" in say
    assert "will call by" in say and "Sunita" in say
    assert "Have a lovely evening" in say and "Aapki shaam achhi guzre" in say  # 6:30 PM IST
    assert "Do not ask a new question" in say


async def test_closing_when_all_is_well(ctx) -> None:
    await confirmed(ctx, "log_dose", {"medicine": "Amlodipine", "taken": True, "time": "evening"})
    say = await close(ctx)
    assert "all is well" in say and "tablets taken: Amlodipine" in say
    assert "nothing more is needed" in say and "will call" not in say


async def test_closing_carries_a_message_without_promising_a_call(ctx) -> None:
    await tools.dispatch(ctx, "remember", {"kind": "message", "note": "Wants Rohit to call"})
    say = await close(ctx)
    assert "pass on: Wants Rohit to call" in say and "do not promise a call" in say


async def test_a_silence_note_is_not_read_out_as_a_concern(ctx) -> None:
    await tools.dispatch(
        ctx, "remember", {"kind": "message", "note": "Went quiet, may need a check"}
    )
    assert "Went quiet" not in await close(ctx)


@pytest.mark.parametrize(
    ("hour_utc", "wish"),
    [(3, "Have a lovely day"), (8, "Enjoy the rest of your afternoon"), (17, "Good night")],
)
async def test_wish_follows_the_time_of_day(ctx, hour_utc, wish) -> None:
    ctx.now = lambda: datetime(2026, 12, 5, hour_utc, 0, tzinfo=UTC)
    assert wish in await close(ctx)


# --- found by code review ---------------------------------------------------------------------


async def test_self_harm_words_raise_the_alert_whatever_kind_the_model_picked(ctx) -> None:
    await tools.dispatch(ctx, "remember", {"kind": "mood", "note": "feels hopeless, no point"})
    alert = (await ctx.store.list_alerts(call_id=ctx.call_id))[0]
    assert alert["level"] == "red" and alert["callback_by"]


async def test_an_amber_message_upgraded_to_red_publishes_and_gets_a_callback(ctx) -> None:
    await tools.dispatch(ctx, "remember", {"kind": "message", "note": "Wants Rohit to call"})
    await tools.dispatch(ctx, "remember", {"kind": "message", "note": "does not want to live"})
    alerts = await ctx.store.list_alerts(call_id=ctx.call_id)
    assert len(alerts) == 1 and alerts[0]["level"] == "red" and alerts[0]["callback_by"]
    assert "Wants Rohit to call" in alerts[0]["reason"]


async def test_private_messages_never_reach_the_family_summary(ctx) -> None:
    from app.integrations import notify

    await tools.dispatch(ctx, "remember", {"kind": "message", "note": "does not want to live"})
    alerts = await ctx.store.list_alerts(call_id=ctx.call_id)
    assert "want to live" not in tools._with_alert_facts("All fine.", alerts)
    assert "want to live" not in notify._template(ctx.elder, "All fine.", [], alerts)


@pytest.mark.parametrize("said", ["a faint headache", "trouble to fall asleep"])
async def test_faint_or_falling_asleep_is_not_an_emergency_word(ctx, said) -> None:
    text = tools._canonical_symptom(said)
    assert "unconscious" not in text and "(fall)" not in text


async def test_a_mild_symptom_logged_twice_is_one_entry(ctx) -> None:
    args = {"symptom": "runny nose", "since": "2 days", "severity": "mild"}
    await tools.dispatch(ctx, "log_symptom", args)
    again = await tools.dispatch(ctx, "log_symptom", args)
    assert again["status"] == "already_logged" and len(await entries(ctx, "symptom")) == 1


async def test_a_question_about_another_medicine_is_not_a_bp_confirmation(ctx) -> None:
    log = speech_log(ctx)
    log.extend([("agent", "Metformin li? Aur pressure kaisa hai?"), ("user", "haan")])
    out = await tools.dispatch(
        ctx, "log_dose", {"medicine": "Amlodipine", "taken": True, "time": "evening"}
    )
    assert out["status"] == "read_back_required"
