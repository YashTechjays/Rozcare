"""The prompt text: every section is used, every placeholder gets filled."""

import re
from datetime import datetime

import pytest

from app.live import prompts
from app.live.prompts import build_system_prompt
from app.seed import ELDERS

MANAGER = {"spoken_name": "Sunita didi"}


def test_every_section_is_in_the_prompt_in_order() -> None:
    full = build_system_prompt("RozCare Care Partners", "hi", ELDERS[0], MANAGER)
    sections = prompts.PERSONA_SECTIONS + prompts.CALL_FLOW_SECTIONS
    assert len(sections) >= 14
    positions = [full.find(s.strip("\n").split("\n")[0][:30]) for s in sections]
    assert -1 not in positions and positions == sorted(positions)


def test_no_placeholder_is_left_unfilled() -> None:
    for lang in ("hi", "en"):
        full = build_system_prompt("RozCare Care Partners", lang, ELDERS[1], MANAGER)
        assert not re.findall(r"\{[a-z_]+\}", full)
    assert not re.findall(r"\{[a-z_]+\}", build_system_prompt("RozCare Care Partners", "en"))


# --- edge cases: every elder x language x time of day x odd input ----------------------------

HOURS = (6, 13, 18, 23)
BACKGROUNDS = (
    "",
    "- Likes: {city} {due} {manager}",
    "- Family: Rohit (son)\n- note with \"quotes\" and 'apostrophes'",
)


def _render(elder, lang, hour, bg=""):
    return build_system_prompt("RozCare", lang, elder, MANAGER, datetime(2026, 12, 6, hour), bg)


@pytest.mark.parametrize("elder", ELDERS, ids=[e["id"] for e in ELDERS])
@pytest.mark.parametrize("lang", ["hi", "en", "xx"])
def test_every_elder_language_hour_background_renders_cleanly(elder, lang) -> None:
    for hour in HOURS:
        for bg in BACKGROUNDS:
            full = _render(elder, lang, hour, bg)
            body = full.replace(bg, "") if bg else full  # the background is data, not template
            assert not re.findall(r"\{[a-z_]+\}", body), (elder["id"], lang, hour)
            assert len(full) < 22_000
            assert elder["name"] in full
            lines = [ln.strip() for ln in full.splitlines() if len(ln.strip()) > 40]
            assert len(lines) == len(set(lines)), "a rule appears twice"


def test_background_text_is_never_expanded_as_a_template() -> None:
    full = _render(ELDERS[0], "en", 18, "- Likes: {city} {due} {manager}")
    assert "- Likes: {city} {due} {manager}" in full


def test_elder_with_empty_care_plan_and_odd_name_does_not_crash() -> None:
    bare = {"id": "x", "name": "", "age": 80, "city": "Pune", "care_plan": {}}
    full = _render(bare, "en", 9)
    assert "- none listed" in full
    odd = {
        "id": "y",
        "name": "Dr. Ana {city}",
        "age": 70,
        "city": "Goa",
        "care_plan": {"medicines": [{"name": "Losartan"}], "notes": "{background}"},
    }
    full = _render(odd, "hi", 9)
    assert "{background}" in full and "Losartan" in full


def test_tablets_are_asked_by_name_and_looks_only_when_asked() -> None:
    full = _render(ELDERS[0], "en", 9)
    tablets = full[full.index("TABLETS:") : full.index("SOUND LIKE")]
    assert "NAME FIRST" in tablets and "Never start with colour or shape" in tablets
    assert "name the medicine, not its colour" in full[full.index("CALL FLOW") :]
    assert not re.search(r"(?i)ask(ed)? .{0,40}(by|with) (its )?(colour|color|look)", full)


def test_language_rules_cover_hindi_words_in_english_and_back() -> None:
    full = _render(ELDERS[0], "en", 9)
    assert "Hindi words inside English" in full
    assert 'In an English call never say "Theek hai ji"' in full
    assert "feminine forms" in full


def test_missing_someone_and_the_closing_are_in_the_prompt() -> None:
    full = _render(ELDERS[0], "hi", 18, "- Family: Rohit (son, Delhi)")
    assert "WHEN THEY MISS SOMEONE" in full and "Connect the dots" in full
    assert 'remember with kind "message" ("Misses Rohit' in full
    assert "call end_call FIRST" in full and "ONE warm closing turn" in full
    assert "- Family: Rohit (son, Delhi)" in full  # the dots it connects
