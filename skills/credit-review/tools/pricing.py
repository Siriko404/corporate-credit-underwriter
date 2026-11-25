"""Loan pricing add-on (s.8, Q-7, P4): standardised margin and whole-client return."""
from __future__ import annotations

import json
import re
from decimal import Decimal, ROUND_HALF_EVEN
from pathlib import Path

from common import parse_money
from scale import category as notch_category, is_default, notch

_DATA = Path(__file__).parents[1] / "data"
_UNITS = {
    "dollars": Decimal(1),
    "thousands": Decimal(1000),
    "millions": Decimal(1000000),
}
_RATE = Decimal("0.0000001")
_USD = Decimal(1)
_PCT = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*%")
_BPS = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*bps", re.I)
_FLOATING = re.compile(r"sofr|libor|base rate", re.I)
_NON_ISSUER = re.compile(r"notes?|bonds?|facilit|term loan|revolver", re.I)

_NO_RATE = "ROE at current rate: not computed (no single current rate)"
_FLOATING_LABEL = "floating spread over desk base rate"
_FULL_COMMITMENT = "priced on full commitment; no CCF applied"
_MODEL_LABEL = "model grade (approximation to agency default table)"
_10K_LABEL = "10-K stated rating"
_USER_LABEL = "user-stated"


def _decimal(value) -> Decimal:
    return Decimal(str(value))


def _rate(value: Decimal) -> Decimal:
    return value.quantize(_RATE, rounding=ROUND_HALF_EVEN)


def _dollars(value: Decimal) -> Decimal:
    return value.quantize(_USD, rounding=ROUND_HALF_EVEN)


def _load(name: str) -> dict:
    with open(_DATA / name, encoding="utf-8") as fh:
        return json.load(fh)


def _blank() -> dict:
    return {
        "amount": None,
        "amount_label": None,
        "term_years": 5,
        "grade": None,
        "grade_label": None,
        "category": None,
        "pd": None,
        "lgd": None,
        "expected_loss": None,
        "risk_weight": None,
        "capital_per_dollar": None,
        "capital_charge": None,
        "rate_floor": None,
        "required_rate": None,
        "current_rate": None,
        "current_rate_text": None,
        "roe_at_current": None,
        "wc_income": None,
        "wc_required_rate": None,
        "wc_floored": False,
        "wc_roe": None,
        "deposits": None,
        "fees": None,
        "deposits_label": None,
        "fees_label": None,
        "messages": [],
    }


def _money_arg(value) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, str):
        return Decimal(parse_money(value))
    return _decimal(value)


def _usd_value(row: dict, field: str) -> Decimal:
    value = row.get(field)
    if value is None:
        return Decimal(0)
    unit = str(row.get("unit") or "dollars").lower()
    return _decimal(value) * _UNITS.get(unit, Decimal(1))


def _largest_facility(kept: list[dict]) -> dict | None:
    facilities = [
        row for row in kept
        if isinstance(row, dict) and row.get("kind") == "facility"
    ]
    if not facilities:
        return None
    return sorted(facilities, key=lambda row: (
        -_usd_value(row, "commitment"),
        -_usd_value(row, "drawn"),
        str(row.get("name") or ""),
    ))[0]


def _current_rate(text, funding_cost: Decimal) -> tuple[Decimal | None, list[str]]:
    if not text or "grid" in str(text).lower():
        return None, [_NO_RATE]
    match = _BPS.search(str(text))
    if match:
        spread = _decimal(match.group(1)) / Decimal(10000)
    else:
        match = _PCT.search(str(text))
        if match is None:
            return None, [_NO_RATE]
        if not _FLOATING.search(str(text)):
            return _rate(_decimal(match.group(1)) / Decimal(100)), []
        spread = _decimal(match.group(1)) / Decimal(100)
    return _rate(funding_cost + spread), [_FLOATING_LABEL]


def _model_grade(model_grades) -> tuple[int, str, str] | None:
    if not model_grades:
        return None
    best = None
    for row in model_grades:
        if isinstance(row, str):
            grade, agency = row, "S&P"
        elif isinstance(row, dict):
            if row.get("passed") is False or row.get("passing") is False:
                continue
            grade, agency = row.get("grade"), row.get("agency") or "S&P"
        else:
            continue
        number = notch(agency, grade)
        if number is None:
            continue
        if best is None or number > best[0]:
            best = (number, str(grade))
    if best is None:
        return None
    return best[0], best[1], _MODEL_LABEL


def _issuer_grade(kept: list[dict], messages: list[str]) -> tuple[int, str, str] | None:
    best = None
    for row in kept:
        if not isinstance(row, dict) or row.get("kind") != "rating":
            continue
        grade = str(row.get("grade") or "")
        what = str(row.get("what_is_rated") or "")
        if _NON_ISSUER.search(what):
            messages.append(f"Notes/bonds/facility ratings listed, not used: {grade} ({what})")
            continue
        number = notch(row.get("agency"), grade)
        if number is None:
            continue
        if best is None or number > best[0]:
            best = (number, grade)
    if best is None:
        return None
    return best[0], best[1], _10K_LABEL


def price(kept: list[dict], model_grades: list[dict] | None, args: dict, data: dict) -> dict:
    """Price the largest facility (or ``--amount``) and return Decimal figures."""
    result = _blank()
    args = args or {}
    kept = kept or []
    data = data or {}
    assumptions = data.get("pricing_assumptions") or _load("pricing_assumptions.json")
    weights = data.get("risk_weights") or _load("risk_weights.json")
    pd_table = data.get("pd_table") or _load("pd_table.json")

    deposits_arg = _money_arg(args.get("deposits"))
    fees_arg = _money_arg(args.get("fees"))
    if (deposits_arg is not None and deposits_arg < 0) or (fees_arg is not None and fees_arg < 0):
        raise ValueError("deposits and fees cannot be negative")
    if deposits_arg is None and fees_arg is None:
        result["deposits"] = _decimal(assumptions["example_deposits"])
        result["fees"] = _decimal(assumptions["example_fees"])
        result["deposits_label"] = "[labelled example]"
        result["fees_label"] = "[labelled example]"
    else:
        result["deposits"] = deposits_arg if deposits_arg is not None else Decimal(0)
        result["fees"] = fees_arg if fees_arg is not None else Decimal(0)
        result["deposits_label"] = "[user input]"
        result["fees_label"] = "[user input]"

    result["term_years"] = int(args.get("term_years") or 5)

    amount_arg = _money_arg(args.get("amount"))
    facility = _largest_facility(kept)
    if amount_arg is not None:
        result["amount"] = amount_arg
        result["amount_label"] = _USER_LABEL
    else:
        if facility is None:
            result["messages"].append("not computed (no amount)")
            return result
        result["amount"] = _usd_value(facility, "commitment")
        if _usd_value(facility, "drawn") == 0:
            result["amount_label"] = _FULL_COMMITMENT
            result["messages"].append(_FULL_COMMITMENT)
        else:
            result["amount_label"] = str(facility.get("name") or "")

    if result["amount"] <= 0:
        result["messages"].append("not computed (no amount)")
        return result

    rate_text = facility.get("rate_text") if facility else None
    result["current_rate_text"] = rate_text or None
    current_rate, rate_messages = _current_rate(rate_text, _decimal(assumptions["funding_cost"]))
    result["current_rate"] = current_rate
    result["messages"].extend(rate_messages)

    if any(
        is_default(str(row.get("grade") or ""))
        for row in kept
        if isinstance(row, dict) and row.get("kind") == "rating"
    ) or is_default(str(args.get("grade") or "")):
        result["messages"].append("not computed (defaulted rating)")
        return result

    selected = _model_grade(model_grades)
    if selected is None:
        selected = _issuer_grade(kept, result["messages"])
    if selected is None and args.get("grade"):
        grade = str(args["grade"])
        number = notch("S&P", grade)
        if number is None:
            raise ValueError(f"invalid grade: {grade!r}")
        selected = (number, grade, _USER_LABEL)
    if selected is None:
        result["messages"].append("not computed (no grade)")
        return result
    number, grade, grade_label = selected
    band = notch_category(number)
    result["grade"] = grade
    result["grade_label"] = grade_label
    result["category"] = band or "unrated"

    if not pd_table.get("filled"):
        result["messages"].append("not computed (PD table not filled)")
        return result
    pd_value = pd_table["pd"].get(result["category"])
    if pd_value is None:
        result["messages"].append("not computed (PD table not filled)")
        return result
    pd = _decimal(pd_value)
    lgd = _decimal(assumptions["LGD"])
    capital_ratio = _decimal(assumptions["capital_ratio"])
    roe_target = _decimal(assumptions["ROE_target"])
    operating_cost = _decimal(assumptions["operating_cost"])
    deposit_margin = _decimal(assumptions["deposit_margin"])
    funding_cost = _decimal(assumptions["funding_cost"])
    risk_weight = _decimal(weights["weights"].get(
        result["category"], weights["weights"]["unrated"]
    ))

    expected_loss = _rate(pd * lgd)
    capital_per_dollar = _rate(risk_weight * capital_ratio)
    capital_charge = _rate(capital_per_dollar * (roe_target - funding_cost))
    rate_floor = _rate(funding_cost + expected_loss)
    required_rate = _rate(max(
        rate_floor, funding_cost + expected_loss + capital_charge + operating_cost
    ))
    result.update({
        "pd": pd,
        "lgd": lgd,
        "expected_loss": expected_loss,
        "risk_weight": risk_weight,
        "capital_per_dollar": capital_per_dollar,
        "capital_charge": capital_charge,
        "rate_floor": rate_floor,
        "required_rate": required_rate,
    })

    if current_rate is not None and capital_per_dollar != 0:
        margin = current_rate - funding_cost - expected_loss - operating_cost
        result["roe_at_current"] = _rate(funding_cost + margin / capital_per_dollar)
        result["wc_income"] = _dollars(
            result["amount"] * margin + deposit_margin * result["deposits"] + result["fees"]
        )

    addon = _rate(
        (deposit_margin * result["deposits"] + result["fees"]) / result["amount"]
    )
    result["wc_floored"] = required_rate - addon < rate_floor
    result["wc_required_rate"] = _rate(max(rate_floor, required_rate - addon))
    if result["wc_floored"]:
        result["messages"].append("(floored at funding cost + expected loss)")
    if current_rate is not None and capital_per_dollar != 0:
        margin = (
            current_rate - funding_cost - expected_loss - operating_cost + addon
        )
        result["wc_roe"] = _rate(funding_cost + margin / capital_per_dollar)
    return result
