"""Downside table (s.7.3): earnings shocks applied to covenant ratios."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_EVEN

import verdict

_FALL_KEYS = ("-10%", "-20%", "-30%")
_TWO_PLACES = Decimal("0.01")
_MISSING = "not computed (missing input)"
_NO_BASE = "not computed (no reported or computed value)"
_NOT_EBITDA = "not applicable (not EBITDA-based)"
_RATIO_UNITS = frozenset({"ratio", "x", "times", "turns"})
_NON_EBITDA_BASIS = frozenset({
    "balance_sheet", "balance sheet", "other", "net_worth", "net worth",
    "liquidity", "capex",
})
_LEVERAGE = ("Debt/EBITDA", "Net Debt/EBITDA", "debt_to_ebitda", "net_debt_to_ebitda")
_COVERAGE = (
    "EBITDA/Interest", "EBIT/Interest", "ebitda_to_interest",
    "ebit_to_interest", "fixed_charge_cover",
)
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


def _scaled_falls(base: Decimal, direction: str, unit: str, level: Decimal | None) -> tuple[dict, dict]:
    falls, breach = {}, {}
    for key in _FALL_KEYS:
        fall = _fall_value(key)
        if direction == "maximum":
            denominator = Decimal(1) - fall
            value = base / denominator if denominator else None
        else:
            value = base * (Decimal(1) - fall)
        falls[key] = _format(value, unit) if value is not None else "not computed"
        if value is None:
            breach[key] = False
        elif base <= 0:
            breach[key] = True
        elif level is None:
            continue
        else:
            breach[key] = value > level if direction == "maximum" else value < level
    return falls, breach


def _ratio_key(text) -> str:
    return str(text or "").replace("_", "").replace("/", "").replace(" ", "").casefold()


_DEBT_UNITS = {
    "dollar": Decimal(1), "dollars": Decimal(1),
    "thousand": Decimal(1000), "thousands": Decimal(1000),
    "million": Decimal(1000000), "millions": Decimal(1000000),
    "billion": Decimal(1000000000), "billions": Decimal(1000000000),
}


def _debt_to_ebitda_fallback(kept: list[dict], ratios: dict) -> Decimal | None:
    ebitda = _ratio(ratios, ("ebitda",))
    if ebitda is None or ebitda == 0:
        return None
    debt_rows = [
        row for row in (kept or [])
        if isinstance(row, dict) and row.get("kind") == "debt_total"
        and verdict.to_decimal(row.get("total_debt")) is not None
    ]
    if not debt_rows:
        return None
    best = max(
        debt_rows,
        key=lambda r: verdict.to_decimal(r.get("total_debt"))
        * _DEBT_UNITS.get(str(r.get("unit") or "dollars").strip().lower(), Decimal(1)),
    )
    debt = verdict.to_decimal(best.get("total_debt")) * _DEBT_UNITS.get(
        str(best.get("unit") or "dollars").strip().lower(), Decimal(1)
    )
    return debt / ebitda

def _ratio(ratios, aliases) -> Decimal | None:
    if not isinstance(ratios, dict):
        return None
    by_key = {_ratio_key(key): value for key, value in ratios.items()}
    for alias in aliases:
        val = verdict.to_decimal(by_key.get(_ratio_key(alias)))
        if val is not None:
            return val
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


def _omitted_reason(direction: str, missing_inputs: set[str] | None) -> str | None:
    if not missing_inputs:
        return None
    if direction == "maximum":
        needed = [k for k in ("dep_amort", "operating_income", "debt_noncurrent", "debt_current") if k in missing_inputs]
    else:
        needed = [k for k in ("interest_expense", "operating_income", "dep_amort") if k in missing_inputs]
    if not needed:
        return None
    return f"not computed (filing omits {', '.join(needed)})"


def table(kept: list[dict], ratios: dict, *, missing_inputs: set[str] | None = None) -> list[dict]:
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
            basis in _NON_EBITDA_BASIS
            or row.get("earnings_scaled") is False
        )
        base = reported if reported is not None else _ratio(
            ratios, _LEVERAGE if direction == "maximum" else _COVERAGE,
        )
        if base is None and direction == "maximum":
            base = _debt_to_ebitda_fallback(kept, ratios)
        breached = (base is not None and base <= 0) or (
            level is not None
            and base is not None
            and (base > level if direction == "maximum" else base < level)
        )
        if not_scaled:
            falls, breach, label = _not_computed(_NOT_EBITDA), {}, "not earnings-scaled"
        elif base is None:
            reason = _omitted_reason(direction, missing_inputs)
            if not reason and missing_inputs is not None and reported is None:
                reason = "not computed (filing omits reported ratio and GAAP coverage/leverage inputs)"
            reason = reason or _NO_BASE
            falls, breach, label = _not_computed(reason), {}, reason
        else:
            falls, breach = _scaled_falls(base, direction, unit, level)
            label = "in breach at 0%" if breached else ""
        rows.append({
            "name": verdict._name(row),
            "falls": falls,
            "breach": breach,
            "label": label,
        })
    if not rows:
        rows = _gaap_rows(ratios)
    return rows
