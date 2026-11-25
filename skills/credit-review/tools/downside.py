"""Downside table (s.7.3): earnings shocks applied to covenant ratios."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_EVEN

import verdict

_FALL_KEYS = ("-10%", "-20%", "-30%")
_TWO_PLACES = Decimal("0.01")
_MISSING = "not computed (missing input)"
_RATIO_UNITS = frozenset({"ratio", "x", "times", "turns"})
_GAAP = (
    ("Debt/EBITDA", "maximum", ("Debt/EBITDA", "debt_to_ebitda")),
    ("EBIT/Interest", "minimum", ("EBIT/Interest", "ebit_to_interest")),
)


def _fall_value(label: str) -> Decimal:
    return Decimal(label.rstrip("%").lstrip("-")) / Decimal(100)


def _fmt(value: Decimal) -> str:
    return str(value.quantize(_TWO_PLACES, rounding=ROUND_HALF_EVEN))


def _not_computed(missing: str = "not computed") -> dict:
    return {key: missing for key in _FALL_KEYS}


def _unit(row: dict) -> str:
    value = row.get("unit")
    if value is None:
        return "ratio"
    return str(value).strip().lower()


def _format(value: Decimal, unit: str) -> str:
    text = _fmt(value)
    if unit in _RATIO_UNITS or not unit:
        return text + "x"
    return f"{text} {unit}"


def _falls(reported, direction, unit, missing: str = "not computed") -> dict:
    if reported is None:
        return _not_computed(missing)
    out = {}
    for key in _FALL_KEYS:
        fall = _fall_value(key)
        if direction == "maximum":
            denominator = Decimal(1) - fall
            value = reported / denominator if denominator else None
        else:
            value = reported * (Decimal(1) - fall)
        out[key] = _format(value, unit) if value is not None else missing
    return out


def _ratio_key(text) -> str:
    return str(text or "").replace("_", "").replace("/", "").replace(" ", "").casefold()


def _ratio(ratios, aliases) -> Decimal | None:
    if not isinstance(ratios, dict):
        return None
    wanted = {_ratio_key(alias) for alias in aliases}
    for key, value in ratios.items():
        if _ratio_key(key) in wanted:
            return verdict.to_decimal(value)
    return None


def _gaap_rows(ratios) -> list[dict]:
    rows = []
    for name, direction, aliases in _GAAP:
        reported = _ratio(ratios, aliases)
        missing = reported is None
        rows.append({
            "name": name,
            "falls": _falls(
                reported, direction, "ratio",
                missing=_MISSING if missing else "not computed",
            ),
            "label": _MISSING if missing else "no limit to compare",
        })
    return rows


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
        unit = _unit(row)
        basis = str(row.get("basis") or "").strip().lower()
        not_scaled = (
            basis in ("balance_sheet", "balance sheet", "other")
            or row.get("earnings_scaled") is False
        )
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
            "falls": _not_computed() if not_scaled else _falls(reported, direction, unit),
            "label": label,
        })
    if not rows:
        rows = _gaap_rows(ratios)
    return rows
