"""Function declarations the Live model can call (implementations live in app/tools.py)."""

from __future__ import annotations

from google.genai import types

from app.profile import NOTE_KINDS

_READ_BACK = (
    " If the result is logged, it is saved: say a short warm word and move on. If it is "
    "read_back_required, read it back in one natural sentence with a light check ('theek?', "
    "'right?'), and after the elder says yes call again with the same values to save."
)


def _decl(name: str, description: str, properties: dict | None = None, required=()) -> dict:
    decl: dict = {"name": name, "description": description}
    if properties:
        decl["parameters"] = {
            "type": "OBJECT",
            "properties": properties,
            "required": list(required),
        }
    return decl


DECLARATIONS: list[dict] = [
    _decl(
        "get_care_plan",
        "Get this elder's medicines with their times, conditions, contacts, the care manager's "
        "name, and what has already been logged today. Call once at the start of the call.",
    ),
    _decl(
        "log_dose",
        "Record whether the elder took one medicine." + _READ_BACK,
        {
            "medicine": {"type": "STRING", "description": "Medicine name from the care plan"},
            "taken": {"type": "BOOLEAN", "description": "True if taken, false if missed"},
            "time": {
                "type": "STRING",
                "description": "Which dose: morning, afternoon, evening or night",
            },
        },
        ["medicine", "taken", "time"],
    ),
    _decl(
        "log_symptom",
        "Record a symptom the elder reports." + _READ_BACK + " Once saved, the result includes "
        "the rules check (level green / amber / red).",
        {
            "symptom": {
                "type": "STRING",
                "description": "The symptom in simple English words plus the elder's own words, "
                "e.g. 'dizziness (chakkar)'",
            },
            "since": {"type": "STRING", "description": "Since when, e.g. 'since afternoon'"},
            "severity": {"type": "STRING", "enum": ["mild", "moderate", "severe"]},
        },
        ["symptom", "since", "severity"],
    ),
    _decl(
        "log_mood",
        "Record the elder's mood from how they came across in the call. One call saves it at "
        "once: do not read it back or ask them to confirm it.",
        {
            "mood_word": {"type": "STRING", "description": "The elder's own word for their mood"},
            "score": {
                "type": "INTEGER",
                "description": "1 = very low, 3 = okay, 5 = very good",
            },
        },
        ["mood_word", "score"],
    ),
    _decl(
        "check_rules",
        "Run the clinical rules over today's confirmed entries. Returns level green, amber or "
        "red. You never decide the level yourself.",
    ),
    _decl(
        "raise_alert",
        "Raise an alert to the care manager after check_rules returned amber or red. The level "
        "is re-checked by the rules engine. Returns who will call back and by when.",
        {
            "level": {"type": "STRING", "enum": ["amber", "red"]},
            "reason": {"type": "STRING", "description": "Short reason in English"},
        },
        ["level", "reason"],
    ),
    _decl(
        "request_visit",
        "Ask the care manager to approve a home visit. It is NOT booked until a human approves.",
        {
            "kind": {"type": "STRING", "description": "e.g. 'nurse visit'"},
            "proposed_time": {"type": "STRING", "description": "e.g. 'tomorrow morning'"},
        },
        ["kind", "proposed_time"],
    ),
    _decl(
        "notify_family",
        "Send a short message to the elder's family contact.",
        {"text": {"type": "STRING", "description": "The message, in simple English"}},
        ["text"],
    ),
    _decl(
        "remember",
        "Silently save ONE short fact the elder shared about their own life (family news, what "
        "they like, a worry, a habit) so the next call can be personal. No read-back, and "
        "do not announce it, except kind 'message' (they want someone to call or be told "
        "something): then follow the result's say. Do not save doses or symptoms here (a dose "
        "they are unsure about is fine, as kind health).",
        {
            "kind": {"type": "STRING", "enum": NOTE_KINDS},
            "note": {"type": "STRING", "description": "One short sentence, in English"},
        },
        ["kind", "note"],
    ),
    _decl(
        "undo_last_action",
        "Undo the last entry logged in this call, when the elder says it was wrong.",
    ),
    _decl(
        "end_call",
        "End the call. Every call must end with this. Call it when you are ready to close, or "
        "as soon as the elder says goodbye or has nothing more, BEFORE saying anything; the "
        "result tells you how to close, then give that one warm closing turn.",
        {
            "summary": {
                "type": "STRING",
                "description": "2-3 sentence summary in English. Do not name alert levels; "
                "the server adds the rules engine's alerts.",
            }
        },
        ["summary"],
    ),
]


def live_tools() -> list[types.Tool]:
    return [
        types.Tool(function_declarations=[types.FunctionDeclaration(**d) for d in DECLARATIONS])
    ]
