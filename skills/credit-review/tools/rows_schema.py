"""Structural validation of rows.json against spec s.4.3, amended by Part 3 Q3.

Every row carries `passage_id`, `kind`, and a verbatim `quote`. Absent values are JSON null,
never the empty string. Optional second quotes (`reported_passage_id`, `reported_quote`) exist
only on covenant and facility rows (Q3). Filing-text checks live in check.py.
"""
from __future__ import annotations

import math
import re
from datetime import date

_MONEY_UNITS = frozenset({"dollars", "thousands", "millions", "billions"})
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
        "trigger_met": ("enum_or_null", frozenset({"yes", "no", "unknown"})),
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
        "principal_total": "number_or_null",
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
_DEFAULT_UNITS = {("covenant", "unit"): "ratio"}


def _date(value) -> bool:
    if not isinstance(value, str) or not _ISO_DATE.match(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _reason(name: str, value, rule) -> str | None:
    """The exact set-aside reason for one bad field, or None when it is valid."""
    if isinstance(rule, tuple):
        if rule[0] == "enum_or_null" and value is None:
            return None
        if not isinstance(value, str):
            return f"invalid type for {name}"
        if value not in rule[1]:
            return f"invalid value for {name}"
        return None
    if rule == "text":
        if not isinstance(value, str):
            return f"invalid type for {name}"
        if not value.strip():
            return f"empty string field: {name}"
    elif rule == "text_or_null":
        if value is None:
            return None
        if not isinstance(value, str):
            return f"invalid type for {name}"
        if not value.strip():
            return f"empty string field: {name}"
    elif rule in ("number", "number_or_null"):
        if value is None:
            return None if rule == "number_or_null" else f"invalid type for {name}"
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return f"invalid type for {name}"
        if isinstance(value, float) and not math.isfinite(value):
            return f"invalid value for {name}"
    elif rule == "boolean":
        if not isinstance(value, bool):
            return f"invalid type for {name}"
    elif rule == "date_or_null":
        if value is None:
            return None
        if not isinstance(value, str):
            return f"invalid type for {name}"
        if not _date(value):
            return f"invalid date: {name}"
    elif rule == "year":
        if value == "thereafter":
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            return f"invalid type for {name}"
        if not 1900 <= value <= 2200:
            return f"invalid value for {name}"
    return None


def field_names(kind: str) -> frozenset[str]:
    """Fields listed for ``kind`` in s.4.3; keys outside this set are ignored by CHECK."""
    return frozenset(_SPEC.get(kind, {}))


def default(kind: str, field: str):
    return _DEFAULT_UNITS.get((kind, field))


def validate(row: dict) -> str | None:
    """Return the exact reason why the row is structurally invalid, or None when it matches s.4.3."""
    if not isinstance(row, dict):
        return "unknown kind"
    if "kind" not in row:
        return "missing field: kind"
    kind = row.get("kind")
    if not isinstance(kind, str) or kind not in _SPEC:
        return "unknown kind"
    for name in ("passage_id", "quote"):
        if name not in row:
            return f"missing field: {name}"
    passage_id = row["passage_id"]
    if not isinstance(passage_id, str):
        return "invalid type for passage_id"
    if not _PASSAGE_ID.match(passage_id):
        return "invalid value for passage_id"
    quote = row["quote"]
    if not isinstance(quote, str):
        return "invalid type for quote"
    if not quote.strip():
        return "empty string field: quote"
    for field, rule in _SPEC[kind].items():
        if field not in row:
            if (kind, field) in _DEFAULT_UNITS:
                continue
            return "missing unit" if field == "unit" else f"missing field: {field}"
        reason = _reason(field, row[field], rule)
        if reason is not None:
            return "invalid unit" if field == "unit" else reason
    if kind in _QUOTED_KINDS:
        reported_id = row.get("reported_passage_id")
        reported_quote = row.get("reported_quote")
        if (reported_id is None) != (reported_quote is None):
            return "reported quote incomplete"
        if reported_id is not None:
            if not isinstance(reported_id, str) or not _PASSAGE_ID.match(reported_id):
                return "invalid value for reported_passage_id"
            if not isinstance(reported_quote, str) or not reported_quote.strip():
                return "empty string field: reported_quote"
    return None
