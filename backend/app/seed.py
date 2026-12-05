"""Synthetic seed data: 5 elders, their care plans and contacts, and 1 care manager.

Every name, phone number and medicine here is invented. Phone numbers use the reserved-looking
+91-90000-xxxxx pattern and do not belong to anyone.

    uv run python -m app.seed          # upsert seed data into the configured store
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from app.store import Store, get_store

CONSENT = {"given": True, "at": "2026-11-20T10:00:00+05:30", "by": "family, recorded on call"}


def _med(name: str, dose: str, times: list[str], medicine_class: str) -> dict:
    return {"name": name, "dose": dose, "times": times, "medicine_class": medicine_class}


ELDERS = [
    {
        "id": "kamla",
        "name": "Kamla Sharma",
        "age": 78,
        "city": "Lucknow",
        "language": "hi",
        "phone": "+91-90000-10001",
        "call_window": "18:30-19:30",
        "consent": CONSENT,
        "care_plan": {
            "medicines": [
                _med("Metformin", "500 mg", ["morning"], "antidiabetic"),
                _med("Amlodipine", "5 mg", ["evening"], "antihypertensive"),
            ],
            "conditions": ["hypertension", "type 2 diabetes"],
            "notes": "Lives alone. Hard of hearing in the left ear; speak slowly.",
        },
        "contacts": [
            {"name": "Rohit Sharma", "relation": "son", "phone": "+91-90000-20001", "order": 1},
            {"name": "Neha Sharma", "relation": "daughter", "phone": "+91-90000-20002", "order": 2},
        ],
    },
    {
        "id": "ramesh",
        "name": "Ramesh Iyer",
        "age": 81,
        "city": "Chennai",
        "language": "en",
        "phone": "+91-90000-10002",
        "call_window": "18:00-19:00",
        "consent": CONSENT,
        "care_plan": {
            "medicines": [
                _med("Metoprolol", "25 mg", ["morning"], "antihypertensive"),
                _med("Atorvastatin", "10 mg", ["night"], "statin"),
            ],
            "conditions": ["hypertension", "high cholesterol"],
            "notes": "Prefers English. Walks every morning.",
        },
        "contacts": [
            {"name": "Anand Iyer", "relation": "son", "phone": "+91-90000-20003", "order": 1},
        ],
    },
    {
        "id": "shanti",
        "name": "Shanti Devi",
        "age": 74,
        "city": "Patna",
        "language": "hi",
        "phone": "+91-90000-10003",
        "call_window": "19:00-20:00",
        "consent": CONSENT,
        "care_plan": {
            "medicines": [
                _med("Levothyroxine", "50 mcg", ["morning"], "thyroid"),
                _med("Telmisartan", "40 mg", ["evening"], "antihypertensive"),
            ],
            "conditions": ["hypothyroidism", "hypertension"],
            "notes": "Missed her BP tablet earlier this week.",
        },
        "contacts": [
            {
                "name": "Pooja Kumari",
                "relation": "daughter",
                "phone": "+91-90000-20004",
                "order": 1,
            },
        ],
    },
    {
        "id": "harbhajan",
        "name": "Harbhajan Singh",
        "age": 83,
        "city": "Amritsar",
        "language": "hi",
        "phone": "+91-90000-10004",
        "call_window": "17:30-18:30",
        "consent": CONSENT,
        "care_plan": {
            "medicines": [
                _med("Metformin", "500 mg", ["morning", "evening"], "antidiabetic"),
                _med("Aspirin", "75 mg", ["afternoon"], "antiplatelet"),
            ],
            "conditions": ["type 2 diabetes", "past heart attack"],
            "notes": "Speaks Hindi and Punjabi; Hindi is fine.",
        },
        "contacts": [
            {"name": "Gurpreet Singh", "relation": "son", "phone": "+91-90000-20005", "order": 1},
        ],
    },
    {
        "id": "mary",
        "name": "Mary D'Souza",
        "age": 76,
        "city": "Pune",
        "language": "en",
        "phone": "+91-90000-10005",
        "call_window": "18:00-19:00",
        "consent": CONSENT,
        "care_plan": {
            "medicines": [
                _med("Losartan", "50 mg", ["morning"], "antihypertensive"),
                _med("Calcium with Vitamin D", "500 mg", ["afternoon"], "supplement"),
            ],
            "conditions": ["hypertension", "osteoporosis"],
            "notes": "Mixes English and Hindi.",
        },
        "contacts": [
            {
                "name": "Clara D'Souza",
                "relation": "daughter",
                "phone": "+91-90000-20006",
                "order": 1,
            },
        ],
    },
]

CARE_MANAGER = {
    "id": "sunita",
    "name": "Sunita Verma",
    "spoken_name": "Sunita didi",
    "phone": "+91-90000-30001",
}


def _history(now: datetime) -> list[dict]:
    """A missed BP dose two days ago for Shanti, so one more miss today trips amber rule R-03."""
    return [
        {
            "id": "seed_shanti_missed_bp",
            "elder_id": "shanti",
            "call_id": "seed",
            "type": "dose",
            "value": {
                "medicine": "Telmisartan",
                "taken": False,
                "time": "evening",
                "medicine_class": "antihypertensive",
            },
            "at": (now - timedelta(days=2)).isoformat(),
            "confirmed": True,
            "undone": False,
        }
    ]


async def seed(store: Store) -> None:
    for elder in ELDERS:
        await store.put_elder(elder)
    await store.put_care_manager(CARE_MANAGER)
    for entry in _history(datetime.now(UTC)):
        await store.db.put("care_log", entry["id"], entry)


async def seed_if_empty(store: Store) -> bool:
    if await store.list_elders():
        return False
    await seed(store)
    return True


if __name__ == "__main__":
    asyncio.run(seed(get_store()))
    print(f"seeded {len(ELDERS)} elders and 1 care manager")
