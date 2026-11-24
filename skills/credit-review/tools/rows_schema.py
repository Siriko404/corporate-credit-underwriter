"""Structural validation for the row kinds READ emits into rows.json (s.4.3, Q-3).

A row is valid when its kind is known, every required field is present and non-empty, and its
kind-specific scalar fields have legal values. Semantic checks against the filing live in check.py.
"""
from __future__ import annotations

KINDS = frozenset({
    "covenant", "facility", "rating", "event", "risk", "compliance",
    "spread", "ratio", "fact", "note",
})

REQUIRED = {
    "covenant": ("type", "unit", "value"),
    "facility": ("unit", "value"),
    "rating": ("agency", "grade"),
    "event": ("event",),
    "risk": ("label",),
    "compliance": ("status",),
    "spread": ("unit", "value"),
    "ratio": ("unit", "value"),
    "fact": ("unit", "value"),
    "note": ("text",),
}

_BASE = ("kind", "passage_id", "quote")
_COVENANT_TYPES = frozenset({"maximum", "minimum"})
_QUOTED_KINDS = frozenset({"covenant", "facility"})


def validate(row: dict) -> str | None:
    """Return a reason why the row is structurally invalid, or None when it is well formed."""
    if not isinstance(row, dict):
        return "row is not an object"
    kind = row.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        return f"unknown kind: {kind!r}"
    for field in _BASE + REQUIRED[kind]:
        value = row.get(field)
        if value is None:
            return f"missing {field}"
        if isinstance(value, str) and not value.strip():
            return f"empty {field}"
    if kind == "covenant" and row["type"] not in _COVENANT_TYPES:
        return "invalid covenant type"
    if kind not in _QUOTED_KINDS and (
        "reported_quote" in row or "reported_passage_id" in row
    ):
        return "reported quote only allowed on covenant and facility"
    return None
