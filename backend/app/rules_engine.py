"""Deterministic alert rules (JSON) over care-log entries. The LLM never decides alert levels.

Rule shapes supported (exactly these, see rules/default.json):
- {"all": [cond, ...]}  every condition matches some entry from today
- {"any": [cond, ...]}  at least one condition matches some entry from today
- {"count": {cond..., "days": N, "at_least": K}}  K+ matching entries in the last N days

A condition matches an entry when ``type`` is equal and every other key holds:
``medicine_class`` / ``taken`` equal the entry value, ``any_of`` (a word list) appears in the
entry's symptom text, ``score_lte`` is >= the entry's mood score.

Rules are placeholders, to be authored with a clinician partner.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

RULES_DIR = Path(__file__).parent / "rules"
LEVEL_ORDER = {"green": 0, "amber": 1, "red": 2}
_WINDOW_KEYS = {"days", "at_least"}


@dataclass
class RuleMatch:
    rule_id: str
    level: str
    reason: str


@dataclass
class RuleResult:
    level: str = "green"
    rule_id: str | None = None
    reason: str = "No rule matched"
    matches: list[RuleMatch] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@lru_cache
def load_rules(path: str | None = None) -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = []
    files = [Path(path)] if path else sorted(RULES_DIR.glob("*.json"))
    for file in files:
        rules.extend(json.loads(file.read_text(encoding="utf-8")))
    return rules


def evaluate(
    entries: list[dict[str, Any]],
    now: datetime,
    tz: str = "Asia/Kolkata",
    rules: list[dict[str, Any]] | None = None,
) -> RuleResult:
    """Evaluate rules over an elder's care-log entries. Undone entries are ignored.

    Highest level wins; ties keep the rule listed first.
    """
    zone = ZoneInfo(tz)
    local_now = now.astimezone(zone)
    live = [e for e in entries if not e.get("undone")]
    today = [e for e in live if _local_date(e, zone) == local_now.date()]

    result = RuleResult()
    for rule in rules if rules is not None else load_rules():
        if _rule_matches(rule["when"], today, live, local_now, zone):
            match = RuleMatch(rule["id"], rule["level"], rule["reason"])
            result.matches.append(match)
            if LEVEL_ORDER[match.level] > LEVEL_ORDER[result.level]:
                result.level, result.rule_id, result.reason = (
                    match.level,
                    match.rule_id,
                    match.reason,
                )
    return result


def _rule_matches(
    when: dict[str, Any],
    today: list[dict[str, Any]],
    live: list[dict[str, Any]],
    local_now: datetime,
    zone: ZoneInfo,
) -> bool:
    if "all" in when:
        return all(any(_cond_matches(c, e) for e in today) for c in when["all"])
    if "any" in when:
        return any(any(_cond_matches(c, e) for e in today) for c in when["any"])
    if "count" in when:
        spec = when["count"]
        cond = {k: v for k, v in spec.items() if k not in _WINDOW_KEYS}
        first_day = (local_now - timedelta(days=spec["days"] - 1)).date()
        recent = [e for e in live if _local_date(e, zone) >= first_day]
        return sum(_cond_matches(cond, e) for e in recent) >= spec["at_least"]
    raise ValueError(f"unsupported rule shape: {sorted(when)}")


def _cond_matches(cond: dict[str, Any], entry: dict[str, Any]) -> bool:
    if entry.get("type") != cond.get("type"):
        return False
    value = entry.get("value") or {}
    for key, expected in cond.items():
        if key == "type":
            continue
        if key == "any_of":
            text = str(value.get("symptom", "")).lower()
            if not any(word.lower() in text for word in expected):
                return False
        elif key == "score_lte":
            score = value.get("score")
            if score is None or score > expected:
                return False
        elif value.get(key) != expected:
            return False
    return True


def _local_date(entry: dict[str, Any], zone: ZoneInfo):
    return datetime.fromisoformat(entry["at"]).astimezone(zone).date()
