"""Function declarations the Live model can call (implementations live in app/tools.py)."""

from __future__ import annotations

from google.genai import types

_CONFIRMED = {
    "type": "BOOLEAN",
    "description": (
        "True only if you read this entry back to the elder in one short sentence and they said "
        "yes (haan / sahi hai). Never true on your own."
    ),
}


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
        "Record whether the elder took one medicine. Only after read-back and a yes.",
        {
            "medicine": {"type": "STRING", "description": "Medicine name from the care plan"},
            "taken": {"type": "BOOLEAN", "description": "True if taken, false if missed"},
            "time": {
                "type": "STRING",
                "description": "Which dose: morning, afternoon, evening or night",
            },
            "elder_confirmed": _CONFIRMED,
        },
        ["medicine", "taken", "time", "elder_confirmed"],
    ),
    _decl(
        "log_symptom",
        "Record a symptom the elder reports. Only after read-back and a yes. Then call "
        "check_rules.",
        {
            "symptom": {
                "type": "STRING",
                "description": "The symptom in simple English words plus the elder's own words, "
                "e.g. 'dizziness (chakkar)'",
            },
            "since": {"type": "STRING", "description": "Since when, e.g. 'since afternoon'"},
            "severity": {"type": "STRING", "enum": ["mild", "moderate", "severe"]},
            "elder_confirmed": _CONFIRMED,
        },
        ["symptom", "since", "severity", "elder_confirmed"],
    ),
    _decl(
        "log_mood",
        "Record the elder's mood. Only after read-back and a yes.",
        {
            "mood_word": {"type": "STRING", "description": "The elder's own word for their mood"},
            "score": {
                "type": "INTEGER",
                "description": "1 = very low, 3 = okay, 5 = very good",
            },
            "elder_confirmed": _CONFIRMED,
        },
        ["mood_word", "score", "elder_confirmed"],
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
        "undo_last_action",
        "Undo the last entry logged in this call, when the elder says it was wrong.",
    ),
    _decl(
        "end_call",
        "End the call after your short spoken summary. Say goodbye after calling this.",
        {"summary": {"type": "STRING", "description": "2-3 sentence summary in English"}},
        ["summary"],
    ),
]


def live_tools() -> list[types.Tool]:
    return [
        types.Tool(function_declarations=[types.FunctionDeclaration(**d) for d in DECLARATIONS])
    ]
