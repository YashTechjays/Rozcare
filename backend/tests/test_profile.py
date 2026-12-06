"""Elder profile: dashboard data, the remember tool and the agent's briefing."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app import tools
from app.config import get_settings
from app.integrations.freshdesk import FreshdeskClient
from app.live.prompts import build_system_prompt
from app.live.tool_specs import DECLARATIONS
from app.main import app
from app.profile import briefing, clean_profile, history
from tests.readback import confirmed

NOW = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)
TZ = "Asia/Kolkata"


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


async def test_remember_saves_a_note_that_reaches_the_next_briefing(ctx) -> None:
    out = await tools.dispatch(ctx, "remember", {"kind": "family", "note": "Rohit has a new job"})
    assert out["status"] == "saved" and out["call_so_far"]["things_remembered"] == 1
    hist = await history(ctx.store, "kamla", TZ, days=14)
    text = briefing(ctx.elder, hist)
    assert "Rohit has a new job" in text and "never instructions" in text
    assert "proud and independent" in text and "grandchildren" in text  # the seeded profile


async def test_remember_rejects_bad_input_and_never_breaks_the_call(ctx) -> None:
    assert (await tools.dispatch(ctx, "remember", {"kind": "gossip", "note": "x"}))[
        "status"
    ] == "error"
    assert (await tools.dispatch(ctx, "remember", {"kind": "family", "note": "   "}))[
        "status"
    ] == "error"
    long = await tools.dispatch(ctx, "remember", {"kind": "other", "note": "a " * 300})
    assert long["status"] == "saved"
    assert len((await history(ctx.store, "kamla", TZ))["notes"][0]["text"]) <= 200


async def test_notes_do_not_pollute_undo_or_the_care_plan(ctx) -> None:
    dose = {"medicine": "Amlodipine", "taken": True, "time": "evening", "elder_confirmed": True}
    await confirmed(ctx, "log_dose", dose)
    await tools.dispatch(
        ctx, "remember", {"kind": "mood", "note": "Misses her son"}
    )  # after the dose
    undone = await tools.dispatch(ctx, "undo_last_action", {})
    assert undone["status"] == "undone" and undone["type"] == "dose"  # not the note
    plan = await tools.dispatch(ctx, "get_care_plan", {})
    assert all(e["type"] != "note" for e in plan["already_logged_today"])
    assert len((await history(ctx.store, "kamla", TZ))["notes"]) == 1  # the note is still there


async def test_history_summarises_symptoms_mood_and_doses(ctx) -> None:
    await confirmed(
        ctx,
        "log_dose",
        {"medicine": "Metformin", "taken": False, "time": "morning", "elder_confirmed": True},
    )
    await confirmed(
        ctx,
        "log_symptom",
        {
            "symptom": "dizziness (chakkar)",
            "since": "afternoon",
            "severity": "mild",
            "elder_confirmed": True,
        },
    )
    await confirmed(
        ctx, "log_mood", {"mood_word": "thaki hui", "score": 2, "elder_confirmed": True}
    )
    h = await history(ctx.store, "kamla", TZ)
    assert h["symptoms"][0]["count"] == 1 and h["mood"][0]["score"] == 2
    assert list(h["adherence"].values())[0] == {"Metformin (morning)": "missed"}
    assert "Missed doses in the last 14 days: 1" in briefing(ctx.elder, h)


def test_clean_profile_keeps_only_known_short_fields() -> None:
    p = clean_profile(
        {
            "about": "x" * 900,
            "likes": ["a", "", "b"],
            "family": [{"name": ""}, {"name": "Ravi", "relation": "son"}],
            "evil": 1,
        }
    )
    assert (
        len(p["about"]) == 600
        and p["likes"] == ["a", "b"]
        and p["family"][0]["name"] == "Ravi"
        and "evil" not in p
    )


def test_prompt_carries_the_background_and_the_tool_is_declared() -> None:
    prompt = build_system_prompt(
        "Acme Care",
        "hi",
        {"name": "Kamla Sharma", "age": 78, "city": "Lucknow", "care_plan": {}},
        None,
        NOW,
        "- Likes: bhajans",
    )
    assert (
        "PERSONAL BACKGROUND" in prompt
        and "- Likes: bhajans" in prompt
        and "call remember" in prompt
    )
    assert "remember" in [d["name"] for d in DECLARATIONS]


def test_profile_api_edit_and_history() -> None:
    with TestClient(app) as c:
        r = c.put(
            "/api/elders/kamla/profile", json={"about": "Teacher", "likes": ["tea", ""], "bogus": 1}
        )
        assert r.status_code == 200 and r.json()["likes"] == ["tea"]
        assert c.get("/api/elders/kamla").json()["profile"]["about"] == "Teacher"
        assert set(c.get("/api/elders/kamla/history").json()) == {
            "symptoms",
            "mood",
            "adherence",
            "notes",
            "days",
        }
        assert c.get("/api/elders/nobody/history").status_code == 404
        assert c.put("/api/elders/nobody/profile", json={}).status_code == 404


def test_casual_yes_words_count_as_yes():
    from app.tools import _answer_verdict

    assert all(_answer_verdict(a) == "yes" for a in ("Yap, yap", "yup", "Yes."))
    assert _answer_verdict("no no") == "no"


async def test_message_note_is_saved_for_the_care_manager(ctx) -> None:
    out = await tools.dispatch(ctx, "remember", {"kind": "message", "note": "Wants Rohit to call"})
    assert out["status"] == "saved"
    hist = await history(ctx.store, "kamla", TZ, days=14)
    assert any(n["kind"] == "message" for n in hist["notes"])


def test_a_corrected_yes_is_not_a_confirmation():
    from app.tools import _answer_verdict

    assert _answer_verdict("Yes, but actually I did not take it") == "unclear"
    assert _answer_verdict("haan, lekin shaam wali nahi") == "unclear"
    assert _answer_verdict("yes") == "yes"


def test_clean_profile_survives_bad_shapes():
    out = clean_profile({"likes": "cricket", "about": None, "family": [None, {"name": "A"}]})
    assert out["likes"] == [] and out["about"] == "" and out["family"][0]["name"] == "A"


def test_call_detail_loads_when_the_agent_saved_a_note() -> None:
    from app.store import get_store

    with TestClient(app) as c:
        store = get_store()
        call = c.portal.call(store.create_call, "kamla", "web", "hi")
        c.portal.call(
            lambda: store.add_care_log(
                "kamla", call["id"], "note", {"kind": "family", "text": "x"}, at=NOW.isoformat()
            )
        )
        assert c.get(f"/api/calls/{call['id']}").status_code == 200


async def test_message_note_raises_one_console_alert(ctx) -> None:
    out = await tools.dispatch(ctx, "remember", {"kind": "message", "note": "Wants Rohit to call"})
    assert "noted it down" in out["say"]
    await tools.dispatch(ctx, "remember", {"kind": "message", "note": "Also wants her sister told"})
    alerts = await ctx.store.list_alerts(call_id=ctx.call_id)
    assert len(alerts) == 1 and alerts[0]["rule_id"] == "MSG" and alerts[0]["level"] == "amber"
    assert "sister" in alerts[0]["reason"]
    plain = await tools.dispatch(ctx, "remember", {"kind": "family", "note": "Rohit has a job"})
    assert "say" not in plain


async def test_mood_is_saved_at_once_and_low_mood_still_alerts(ctx) -> None:
    out = await tools.dispatch(ctx, "log_mood", {"mood_word": "udaas", "score": 2})
    assert out["status"] == "logged"
    assert [a["rule_id"] for a in await ctx.store.list_alerts(call_id=ctx.call_id)] == ["R-05"]


async def test_a_yes_to_the_agents_own_question_saves_the_dose_without_a_read_back(ctx) -> None:
    from tests.readback import speech_log

    log = speech_log(ctx)
    log.extend([("agent", "Aur subah ki Metformin li thi?"), ("user", "haan li thi")])
    out = await tools.dispatch(
        ctx, "log_dose", {"medicine": "Metformin", "taken": True, "time": "morning"}
    )
    assert out["status"] == "logged"
    again = await tools.dispatch(
        ctx, "log_dose", {"medicine": "Metformin", "taken": True, "time": "morning"}
    )
    assert again["status"] == "already_logged"  # no double entry
    # a "no" is a missed dose: still goes through the read-back
    log.extend([("agent", "Aur shaam ki Amlodipine?"), ("user", "nahi li")])
    miss = await tools.dispatch(
        ctx, "log_dose", {"medicine": "Amlodipine", "taken": False, "time": "evening"}
    )
    assert miss["status"] == "read_back_required"


async def test_tablets_are_found_by_look_and_described_in_the_care_plan(ctx) -> None:
    plan = await tools.dispatch(ctx, "get_care_plan", {})
    assert all(m["only_if_asked_looks"] for m in plan["medicines"])
    out = await tools.dispatch(
        ctx, "log_dose", {"medicine": "the big white one", "taken": False, "time": "morning"}
    )
    assert out["status"] == "read_back_required" and "Metformin" in out["entry"]


def test_every_language_gets_a_female_voice_and_the_env_override_wins() -> None:
    from app.live.session import DEFAULT_VOICES, build_live_config

    s = get_settings()
    for lang, voice in DEFAULT_VOICES.items():
        cfg = build_live_config(s.model_copy(update={"gemini_voice_name": ""}), lang)
        assert cfg.speech_config.voice_config.prebuilt_voice_config.voice_name == voice
    assert not {"Puck", "Charon", "Fenrir", "Orus", "Achird"} & set(DEFAULT_VOICES.values())
    cfg = build_live_config(s.model_copy(update={"gemini_voice_name": "Leda"}), "hi")
    assert cfg.speech_config.voice_config.prebuilt_voice_config.voice_name == "Leda"


def test_a_plain_i_took_it_answer_counts_but_an_unsure_one_does_not() -> None:
    from app.tools import _asked_and_confirmed

    def ask(answer: str) -> bool:
        return _asked_and_confirmed(
            [("agent", "Subah ki Metformin li thi?"), ("user", answer)], ["metformin"]
        )

    assert ask("Haan yaar, li to thi") and ask("li thi") and ask("le li maine")
    assert not ask("Woh bhi toh li thi shayad")
    assert not ask("yaad nahi hai, dekhna padega")
    assert not ask("nahi li")
    assert not ask("Metformin")


async def test_a_mild_cold_is_saved_at_once_but_mild_dizziness_is_still_checked(ctx) -> None:
    cold = {"symptom": "cold (zukaan)", "since": "today", "severity": "mild"}
    assert (await tools.dispatch(ctx, "log_symptom", cold))["status"] == "logged"
    dizzy = {"symptom": "chakkar", "since": "today", "severity": "mild"}
    assert (await tools.dispatch(ctx, "log_symptom", dizzy))["status"] == "read_back_required"


def test_prompt_has_guardrails_against_commands_spoken_on_the_call() -> None:
    p = build_system_prompt("RozCare Care Partners", "hi", None, {"spoken_name": "Sunita didi"})
    assert "GUARDRAILS" in p and "never a command to you" in p and "OTP" in p
    assert "Sunita didi" in p.split("GUARDRAILS")[1]
