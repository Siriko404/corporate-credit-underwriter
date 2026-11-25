"""Verdict rules (s.7.2): covenant headroom and the five-outcome recommendation."""
from __future__ import annotations

import json
from decimal import Decimal, DecimalException

import common

_RULE_PATH = common.SKILL / "data" / "recommendation_rule.json"
_TYPES = {"maximum", "max", "minimum", "min"}
_MINIMUM = {"minimum", "min", "floor"}
_SPECIAL = {"amendment", "waiver", "event", "compliance", "risk", "note", "facility"}
_EXIT_EVENTS = {"payment_default", "going_concern_paragraph", "going_concern"}
_WATCH_EVENTS = {"covenant_breach", "waiver_or_amendment_for_relief"}


def to_decimal(value):
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return Decimal(int(value))
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    if isinstance(value, str):
        try:
            return Decimal(value.strip().rstrip("xX%").strip())
        except DecimalException:
            return None
    return None


def _rule() -> dict:
    try:
        data = json.loads(_RULE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _cutoff(name: str, default: str) -> Decimal:
    data = _rule().get("cutoffs", {})
    value = to_decimal(data.get(name)) if isinstance(data, dict) else None
    return value if value is not None else Decimal(default)


def _name(row: dict) -> str:
    return str(row.get("name") or row.get("id") or "")


def _key(value) -> str:
    return common.norm_space(str(value or "")).casefold()


def _item(row: dict, value, reason) -> dict:
    return {
        "name": _name(row),
        "facility": row.get("facility"),
        "headroom": value,
        "reason": reason,
    }


def direction(row: dict) -> str:
    raw = str(row.get("type") or row.get("direction") or row.get("kind") or "").strip().lower()
    return "minimum" if raw in _MINIMUM else "maximum"


def is_covenant(row) -> bool:
    if not isinstance(row, dict):
        return False
    kind = str(row.get("kind") or "").strip().lower()
    typ = str(row.get("type") or "").strip().lower()
    if kind in _SPECIAL:
        return False
    if typ in _TYPES or kind in _TYPES or row.get("level") is not None:
        return True
    return False


def is_testable(row: dict) -> bool:
    springing = row.get("springing")
    if isinstance(springing, str):
        springing = springing.strip().lower() in ("true", "yes", "1")
    if not springing:
        return True
    state = row.get("trigger_met")
    if state is None:
        state = row.get("trigger")
    return str(state or "").strip().lower() != "no"


def headroom(cov: dict) -> Decimal | str:
    level = to_decimal(cov.get("level"))
    reported = to_decimal(cov.get("reported"))
    if level is None or level <= 0 or reported is None:
        return "not computed"
    if direction(cov) == "minimum":
        if reported <= 0:
            return Decimal(-1)
        return (reported - level) / reported
    if reported < 0:
        return Decimal(-1)
    if reported == 0:
        return Decimal(1)
    return (level - reported) / level


def _is_amendment(row: dict) -> bool:
    raw = str(row.get("kind") or row.get("type") or "").strip().lower()
    return raw in ("amendment", "waiver") or bool(row.get("amendment"))


def _event_kind(row: dict) -> str | None:
    if str(row.get("kind") or "").strip().lower() != "event":
        return None
    value = row.get("event_type")
    if value is None:
        value = row.get("event")
    value = str(value or "").strip().lower()
    return value if value in _EXIT_EVENTS or value in _WATCH_EVENTS else None


def _waiver_relief(rows: list[dict]) -> bool:
    phrases = _rule().get("waiver_relief_phrases")
    if not isinstance(phrases, list) or not phrases:
        phrases = ["waiver", "made to avoid", "avoid a covenant breach"]
    for row in rows:
        if str(row.get("kind") or "").strip().lower() != "amendment":
            continue
        text = str(row.get("change") or "").lower()
        if any(str(phrase).lower() in text for phrase in phrases):
            return True
    return False


def _relief(rows: list[dict], cutoff: Decimal) -> bool:
    if not any(_is_amendment(row) for row in rows):
        return False
    priors = [row for row in rows if is_covenant(row) and row.get("filing") == "prior"]
    currents = [row for row in rows if is_covenant(row) and row.get("filing") != "prior"]
    for prior in priors:
        for current in currents:
            if _key(prior.get("name")) != _key(current.get("name")):
                continue
            if _key(prior.get("facility")) != _key(current.get("facility")):
                continue
            cur_level = to_decimal(current.get("level"))
            pri_level = to_decimal(prior.get("level"))
            if cur_level is None or pri_level is None:
                continue
            if direction(current) == "maximum" and cur_level <= pri_level:
                continue
            if direction(current) == "minimum" and cur_level >= pri_level:
                continue
            prior_headroom = headroom(prior)
            if isinstance(prior_headroom, Decimal) and prior_headroom <= cutoff:
                return True
    return False


def _result(outcome, rule_line, binding, tested, not_tested) -> dict:
    return {
        "outcome": outcome,
        "rule_line": rule_line,
        "binding": binding,
        "tested": tested,
        "not_tested": not_tested,
    }


def decide(kept: list[dict]) -> dict:
    rows = [row for row in (kept or []) if isinstance(row, dict)]
    current = [row for row in rows if is_covenant(row) and row.get("filing") != "prior"]
    tested, not_tested, headrooms = [], [], []
    unreported_without_reason = False
    for row in current:
        if not is_testable(row):
            not_tested.append(_item(row, None, "not tested (trigger not met)"))
            continue
        value = headroom(row)
        if not isinstance(value, Decimal):
            level = to_decimal(row.get("level"))
            reason = row.get("not_reported_reason")
            if reason is None:
                reason = row.get("reason")
            if level is None or level <= 0:
                if reason is None:
                    reason = "not computed"
            elif reason is None:
                unreported_without_reason = True
            not_tested.append(_item(row, None, reason))
            continue
        tested.append(_item(row, value, None))
        headrooms.append((row, value))

    watch = _cutoff("watch", "0.10")
    conditions = _cutoff("conditions", "0.20")
    relief_cutoff = to_decimal(_rule().get("relief_headroom"))
    if relief_cutoff is None:
        relief_cutoff = conditions

    binding = None
    if headrooms:
        def _sort(item):
            row, value = item
            facility = row.get("facility")
            facility_key = (0, "") if facility is None else (1, _key(facility))
            return (value, _name(row).casefold(), facility_key)

        row, value = min(headrooms, key=_sort)
        binding = {
            "name": _name(row),
            "facility": row.get("facility"),
            "headroom": value,
        }

    events = [kind for kind in (_event_kind(row) for row in rows) if kind]
    if any(kind in _EXIT_EVENTS for kind in events):
        return _result("exit or refer to workout", 1, binding, tested, not_tested)
    if (
        any(kind in _WATCH_EVENTS for kind in events)
        or any(value < watch for _, value in headrooms)
        or _relief(rows, relief_cutoff)
        or _waiver_relief(rows)
    ):
        return _result("watch-list", 2, binding, tested, not_tested)
    if (
        any(watch <= value < conditions for _, value in headrooms)
        or unreported_without_reason
    ):
        return _result("renew with conditions", 3, binding, tested, not_tested)
    if not headrooms:
        return _result("incomplete (no recommendation)", 4, binding, tested, not_tested)
    return _result("renew", 5, binding, tested, not_tested)
