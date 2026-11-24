"""Structural validation of rows.json against spec s.4.3, amended by Part 3 Q3.

Every row carries `passage_id`, `kind`, and a verbatim `quote`. Absent values are JSON null,
never the empty string. Optional second quotes (`reported_passage_id`, `reported_quote`) exist
only on covenant and facility rows (Q3). Filing-text checks live in check.py.
"""
from __future__ import annotations

import math
import re
from datetime import date

_MONEY_UNITS = frozenset({"dollars", "thousands", "millions"})
_COVENANT_UNITS = _MONEY_UNITS | {"ratio", "percent"}
_PASSAGE_ID = re.compile(r"^P\d+$")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_SPEC = {
    "covenant": {
        "name": "text",
        "type": ("enum", frozenset({"maximum", "minimum"})),
        "basis": ("enum", frozenset({"earnings", "balance_sheet", "other"})),
        "level": "number_or_null",
        "reported": "number_or_null",
        "unit": ("enum", _COVENANT_UNITS),
        "period_end": "date_or_null",
        "facility": "text_or_null",
        "springing": "boolean",
        "trigger": "text_or_null",
        "trigger_met": ("enum", frozenset({"yes", "no", "unknown"})),
        "not_reported_reason": "text_or_null",
        "filing": ("enum", frozenset({"latest", "prior"})),
    },
    "facility": {
        "name": "text",
        "commitment": "number_or_null",
        "drawn": "number_or_null",
        "rate_text": "text_or_null",
        "maturity_date": "date_or_null",
        "letters_of_credit": "number_or_null",
        "availability": "number_or_null",
        "unit": ("enum", _MONEY_UNITS),
    },
    "maturity": {
        "year": "year",
        "amount": "number",
        "unit": ("enum", _MONEY_UNITS),
    },
    "debt_total": {
        "total_debt": "number_or_null",
        "current_portion": "number_or_null",
        "issuance_costs": "number_or_null",
        "discount": "number_or_null",
        "unit": ("enum", _MONEY_UNITS),
    },
    "rating": {
        "agency": ("enum", frozenset({"S&P", "Moody's", "Fitch"})),
        "grade": "text",
        "what_is_rated": "text",
        "date": "date_or_null",
    },
    "compliance": {"statement": "text"},
    "event": {
        "event_type": ("enum", frozenset({
            "payment_default", "going_concern", "covenant_breach",
            "waiver_or_amendment_for_relief",
        })),
    },
    "amendment": {"date": "date_or_null", "change": "text"},
    "risk": {"text": "text"},
    "adjusted_ebitda": {
        "value": "number",
        "period_end": "date_or_null",
        "unit": ("enum", _MONEY_UNITS),
    },
}

_QUOTED_KINDS = frozenset({"covenant", "facility"})


def _number(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return isinstance(value, int) or math.isfinite(value)


def _date(value) -> bool:
    if not isinstance(value, str) or not _ISO_DATE.match(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _valid(value, rule) -> bool:
    if isinstance(rule, tuple):
        return value in rule[1]
    if rule == "text":
        return isinstance(value, str) and bool(value.strip())
    if rule == "text_or_null":
        return value is None or (isinstance(value, str) and bool(value.strip()))
    if rule == "number":
        return _number(value)
    if rule == "number_or_null":
        return value is None or _number(value)
    if rule == "boolean":
        return isinstance(value, bool)
    if rule == "date_or_null":
        return value is None or _date(value)
    if rule == "year":
        return value == "thereafter" or (isinstance(value, int) and not isinstance(value, bool)
                                        and 1900 <= value <= 2200)
    return False


def validate(row: dict) -> str | None:
    """Return a reason why the row is structurally invalid, or None when it matches s.4.3."""
    if not isinstance(row, dict):
        return "row is not an object"
    kind = row.get("kind")
    if not isinstance(kind, str) or kind not in _SPEC:
        return f"unknown kind: {kind!r}"
    passage_id = row.get("passage_id")
    if not isinstance(passage_id, str) or not _PASSAGE_ID.match(passage_id):
        return "invalid passage_id"
    quote = row.get("quote")
    if not isinstance(quote, str) or not quote.strip():
        return "missing or empty quote"
    for field, rule in _SPEC[kind].items():
        if field not in row:
            return f"missing {field}"
        if not _valid(row[field], rule):
            return f"invalid {field}"
    if kind not in _QUOTED_KINDS and ("reported_quote" in row or "reported_passage_id" in row):
        return "reported quote only allowed on covenant and facility"
    if "reported_quote" in row or "reported_passage_id" in row:
        reported_id = row.get("reported_passage_id")
        reported_quote = row.get("reported_quote")
        if not isinstance(reported_id, str) or not _PASSAGE_ID.match(reported_id):
            return "invalid reported_passage_id"
        if not isinstance(reported_quote, str) or not reported_quote.strip():
            return "missing or empty reported_quote"
    return None
