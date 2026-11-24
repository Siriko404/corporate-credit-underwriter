"""Downside table (s.7.3): earnings shocks applied to covenant ratios."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_EVEN

import verdict

_FALL_KEYS = ("-10%", "-20%", "-30%")
_TWO_PLACES = Decimal("0.01")
_GAAP = (("Debt/EBITDA", "maximum"), ("EBIT/Interest", "minimum"))


def _fall_value(label: str) -> Decimal:
    return Decimal(label.rstrip("%").lstrip("-")) / Decimal(100)


def _fmt(value: Decimal) -> str:
    return str(value.quantize(_TWO_PLACES, rounding=ROUND_HALF_EVEN))


def _not_computed() -> dict:
    return {key: "not computed" for key in _FALL_KEYS}


def _falls(reported: Decimal | None, direction: str) -> dict:
    if reported is None:
        return _not_computed()
    out = {}
    for key in _FALL_KEYS:
        fall = _fall_value(key)
        if direction == "maximum":
            denominator = Decimal(1) - fall
            value = reported / denominator if denominator else None
        else:
            value = reported * (Decimal(1) - fall)
        out[key] = _fmt(value) if value is not None else "not computed"
    return out


def _ratio(ratios, name: str) -> Decimal | None:
    if not isinstance(ratios, dict):
        return None
    for key, value in ratios.items():
        if str(key).replace(" ", "").lower() == name.replace(" ", "").lower():
            return verdict.to_decimal(value)
    return None


def _gaap_rows(ratios) -> list[dict]:
    return [
        {
            "name": name,
            "falls": _falls(_ratio(ratios, name), direction),
            "label": "no limit to compare",
        }
        for name, direction in _GAAP
    ]


def table(kept: list[dict], ratios: dict) -> list[dict]:
    covenant_rows = [
        row for row in (kept or [])
        if verdict.is_covenant(row)
        and row.get("filing") != "prior"
        and verdict.is_testable(row)
    ]
    rows = []
    for row in covenant_rows:
        reported = verdict.to_decimal(row.get("reported"))
        level = verdict.to_decimal(row.get("level"))
        direction = verdict.direction(row)
        basis = str(row.get("basis") or "").strip().lower()
        not_scaled = basis in ("balance_sheet", "balance sheet", "other") or row.get("earnings_scaled") is False
        breached = (reported is not None and reported <= 0) or (
            level is not None
            and reported is not None
            and (reported > level if direction == "maximum" else reported < level)
        )
        label = (
            "not earnings-scaled" if not_scaled
            else "in breach at 0%" if breached
            else ""
        )
        rows.append({
            "name": verdict._name(row),
            "falls": _not_computed() if not_scaled else _falls(reported, direction),
            "label": label,
        })
    if not rows:
        rows = _gaap_rows(ratios)
    return rows
