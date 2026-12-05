from datetime import UTC, datetime, timedelta

from app.rules_engine import evaluate, load_rules

NOW = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)  # 18:30 IST


def entry(kind: str, value: dict, *, days_ago: int = 0, undone: bool = False) -> dict:
    at = NOW - timedelta(days=days_ago)
    return {"type": kind, "value": value, "at": at.isoformat(), "undone": undone}


BP_TAKEN = entry(
    "dose", {"medicine": "Amlodipine", "taken": True, "medicine_class": "antihypertensive"}
)


def bp_missed(days_ago: int) -> dict:
    return entry(
        "dose",
        {"medicine": "Amlodipine", "taken": False, "medicine_class": "antihypertensive"},
        days_ago=days_ago,
    )


def test_default_rules_load() -> None:
    assert [r["id"] for r in load_rules()] == ["R-07", "R-01", "R-03", "R-05"]


def test_green_when_nothing_matches() -> None:
    result = evaluate([BP_TAKEN, entry("mood", {"mood_word": "theek", "score": 4})], NOW)
    assert (result.level, result.rule_id, result.matches) == ("green", None, [])


def test_r07_bp_medicine_plus_dizziness_hinglish() -> None:
    symptom = entry("symptom", {"symptom": "Chakkar aa raha hai", "severity": "moderate"})
    result = evaluate([BP_TAKEN, symptom], NOW)
    assert (result.level, result.rule_id) == ("red", "R-07")


def test_r07_needs_both_parts() -> None:
    assert evaluate([BP_TAKEN], NOW).level == "green"
    assert evaluate([entry("symptom", {"symptom": "dizziness"})], NOW).level == "green"


def test_r01_possible_emergency() -> None:
    result = evaluate([entry("symptom", {"symptom": "chest pain since morning"})], NOW)
    assert (result.level, result.rule_id) == ("red", "R-01")


def test_r03_missed_bp_twice_in_three_days() -> None:
    result = evaluate([bp_missed(0), bp_missed(2)], NOW)
    assert (result.level, result.rule_id) == ("amber", "R-03")
    # outside the 3-day window does not count
    assert evaluate([bp_missed(0), bp_missed(3)], NOW).level == "green"


def test_r05_low_mood() -> None:
    assert evaluate([entry("mood", {"mood_word": "udaas", "score": 2})], NOW).rule_id == "R-05"
    assert evaluate([entry("mood", {"mood_word": "theek", "score": 3})], NOW).level == "green"


def test_highest_level_wins_and_all_matches_listed() -> None:
    entries = [
        entry("mood", {"mood_word": "udaas", "score": 1}),
        BP_TAKEN,
        entry("symptom", {"symptom": "dizziness"}),
    ]
    result = evaluate(entries, NOW)
    assert (result.level, result.rule_id) == ("red", "R-07")
    assert {m.rule_id for m in result.matches} == {"R-07", "R-05"}


def test_undone_entries_are_ignored() -> None:
    symptom = entry("symptom", {"symptom": "dizziness"}, undone=True)
    assert evaluate([BP_TAKEN, symptom], NOW).level == "green"


def test_today_uses_local_india_date() -> None:
    # 20:00 UTC yesterday is 01:30 IST today, so it counts as today in India
    late = datetime(2026, 12, 4, 20, 0, tzinfo=UTC)
    symptom = {"type": "symptom", "value": {"symptom": "fall"}, "at": late.isoformat()}
    assert evaluate([symptom], NOW).rule_id == "R-01"
