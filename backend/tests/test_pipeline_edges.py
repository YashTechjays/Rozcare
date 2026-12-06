"""Edge cases in the live pipeline (fake Gemini connection, no network, no credit)."""

import pytest
from google.genai import types

from app.live.session import _says_again
from tests.test_session import AGENT_AUDIO, audio_msg, content_msg, run_session


def speech_msg(text: str) -> types.LiveServerMessage:
    """One chunk carrying audio and its transcript together, as Gemini sends it."""
    part = types.Part(inline_data=types.Blob(data=AGENT_AUDIO, mime_type="audio/pcm;rate=24000"))
    return content_msg(
        model_turn=types.Content(role="model", parts=[part]),
        output_transcription=types.Transcription(text=text),
    )


def agent_text(session) -> str:
    return " ".join(t["text"] for t in session.transcript if t["speaker"] == "agent")


# the exact loop heard on the Mary call: sentence, pause, same sentence again
LOOP = [
    speech_msg("It's the small green "),
    speech_msg("round tablet for your"),
    speech_msg(" blood pressure."),
    audio_msg(),  # the pause
    speech_msg("It's the small green round tablet for your"),
    speech_msg(" blood pressure."),
    audio_msg(),
    content_msg(turn_complete=True),
]


def test_repeat_in_one_turn_is_cut_before_the_caller_hears_it_all() -> None:
    session, _, audio_out, events = run_session([LOOP])
    assert [e["type"] for e in events].count("flush") == 1
    assert len(audio_out) == 4  # the sentence (3 chunks) and the pause; the repeat never plays
    assert agent_text(session) == "It's the small green round tablet for your blood pressure."
    assert any(e["type"] == "turn_complete" for e in events)  # the turn still closes normally


def test_cut_resets_so_the_next_turn_speaks_normally() -> None:
    nxt = [
        speech_msg("Did you take "),
        speech_msg("your tablet today?"),
        content_msg(turn_complete=True),
    ]
    session, _, _, _ = run_session([LOOP, nxt], after_greeting=lambda s: None)
    assert agent_text(session).endswith("Did you take your tablet today?")


@pytest.mark.parametrize(
    "chunks",
    [
        ["Losartan. ", "L, O, S, A, ", "R, T, A, N."],  # spelling: repeated letters
        ["Ha ha ha ha ", "ha ha ha."],  # a laugh
        ["One, two, three, four, five, six, seven, eight."],  # counting
        ["Take one in the morning and ", "one in the evening."],  # same shape, different words
    ],
)
def test_normal_speech_is_never_cut(chunks: list[str]) -> None:
    turn = [speech_msg(c) for c in chunks] + [content_msg(turn_complete=True)]
    session, _, audio_out, events = run_session([turn])
    assert "flush" not in [e["type"] for e in events]
    assert len(audio_out) == len(chunks)


def test_same_question_in_a_new_turn_is_not_the_guard_s_job() -> None:
    q = "Did you take your Losartan this morning?"
    turns = [
        [speech_msg(q), content_msg(turn_complete=True)],
        [speech_msg(q), content_msg(turn_complete=True)],
    ]
    _, _, _, events = run_session(turns, after_greeting=lambda s: None)
    assert "flush" not in [e["type"] for e in events]


def test_sentence_repeated_after_a_barge_in_is_not_cut() -> None:
    turn = [
        speech_msg("Did you take your Losartan this morning?"),
        content_msg(interrupted=True),
        speech_msg("Did you take your Losartan this morning?"),
        content_msg(turn_complete=True),
    ]
    _, _, audio_out, events = run_session([turn])
    assert "flush" not in [e["type"] for e in events]
    assert len(audio_out) == 2


def test_markup_and_bare_dashes_stay_out_of_the_transcript() -> None:
    turn = [speech_msg("<ctrl46>Hello ji"), speech_msg("---"), content_msg(turn_complete=True)]
    session, _, _, _ = run_session([turn])
    assert agent_text(session) == "Hello ji"


def test_says_again_unit_cases() -> None:
    assert _says_again("it's the small green round tablet. ", "it's the small green round tablet")
    assert not _says_again("", "it's the small green round")
    assert not _says_again("a b c d e f", "a a a a a")  # one-word run
    assert not _says_again("go on, go on", "go on")  # too short to judge
