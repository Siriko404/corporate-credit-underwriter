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
    "dollar": Decimal(1),
    "dollars": Decimal(1),
    "thousand": Decimal(1000),
    "thousands": Decimal(1000),
    "million": Decimal(1000000),
    "millions": Decimal(1000000),
    "billion": Decimal(1000000000),
    "billions": Decimal(1000000000),
}
_RATE = Decimal("0.0000001")
_USD = Decimal(1)
_NUMBER = r"[+-]?\d+(?:\.\d+)?"
_FLOATING_RATE = re.compile(
    rf"^\s*(?:term\s+)?(?:sofr|libor|prime|base\s+rate)\s*\+\s*({_NUMBER})\s*(%|bps)\s*$",
    re.I,
)
_FIXED_RATE = re.compile(rf"^\s*({_NUMBER})\s*%\s*$")
_ISSUER_POSITIVE = (
    "issuer", "corporate credit", "corporate family", "issuer default", "the company",
)
_ISSUER_NEGATIVE = (
    "note", "bond", "debenture", "term loan", "facility", "revolv", "secured", "senior",
)
_LEGAL_SUFFIXES = {
    "inc", "incorporated", "corp", "corporation", "co", "company", "llc", "ltd",
    "limited", "plc", "ag", "sa",
}

_NO_RATE = "ROE at current rate: not computed (no single current rate)"
_NO_RATE_WC = "not computed (no single current rate)"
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


_RANGE_OR_GRID_RE = re.compile(
    r"\b(?:ranging\s+from|varying\s+from|between\s+\d|depending\s+on|based\s+upon|varies|pricing\s+grid|grid|higher\s+of|greater\s+of|highest\s+of|respectively)\b"
    r"|\d+(?:\.\d+)?\s*(?:%|percent|bps|basis\s+points)?\s*(?:to|-)\s*\d+(?:\.\d+)?\s*(?:%|percent|bps|basis\s+points)",
    re.I,
)
_BENCHMARK_RE = re.compile(
    r"\b(?:sofr|secured\s+overnight\s+financing\s+rate|libor|prime|base\s+rate|euribor|sonia)\b",
    re.I,
)
_SPREAD_RE = re.compile(
    rf"(?:\+|\bplus\b)\s*(?:(?:an?|the|applicable|fixed|interest\s+rate|credit)\s+)*"
    rf"(?:(?:margin|spread)\s+(?:of\s+)?)?"
    rf"({_NUMBER})\s*(%|(?:percent|bps|basis\s+points)\b)",
    re.I,
)
_FIXED_SINGLE_RE = re.compile(
    rf"^\s*({_NUMBER})\s*(%|percent)(?:\s*(?:per\s+annum|p\.a\.|fixed(?:\s+rate)?))?\.?\s*$",
    re.I,
)


def _current_rate(text, funding_cost: Decimal) -> tuple[Decimal | None, str | None]:
    raw = str(text or "").strip()
    if not raw or _RANGE_OR_GRID_RE.search(raw):
        return None, None
    match = _FLOATING_RATE.match(raw)
    if match:
        spread = _decimal(match.group(1))
        spread /= Decimal(10000) if match.group(2).lower() == "bps" else Decimal(100)
        return _rate(funding_cost + spread), _FLOATING_LABEL
    match = _FIXED_RATE.match(raw) or _FIXED_SINGLE_RE.match(raw)
    if match:
        return _rate(_decimal(match.group(1)) / Decimal(100)), None
    if _BENCHMARK_RE.search(raw):
        spreads = _SPREAD_RE.findall(raw)
        if len(spreads) == 1:
            num, unit = spreads[0]
            spread = _decimal(num)
            spread /= Decimal(10000) if unit.lower().startswith("b") else Decimal(100)
            return _rate(funding_cost + spread), _FLOATING_LABEL
    return None, None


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


def _name_key(filer_name) -> str:
    if not filer_name:
        return ""
    tokens = re.sub(r"[^a-z0-9\s]", " ", str(filer_name).casefold()).split()
    while tokens and tokens[-1] in _LEGAL_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def _is_issuer_rating(what, name_key: str) -> bool:
    text = str(what or "").casefold()
    positive = (name_key and name_key in text) or any(
        token in text for token in _ISSUER_POSITIVE
    )
    negative = any(token in text for token in _ISSUER_NEGATIVE)
    return bool(positive) and not negative


def _issuer_grade(
    kept: list[dict], messages: list[str], name_key: str
) -> tuple[int, str, str] | None:
    best = None
    for row in kept:
        if not isinstance(row, dict) or row.get("kind") != "rating":
            continue
        grade = str(row.get("grade") or "")
        what = str(row.get("what_is_rated") or "")
        if not _is_issuer_rating(what, name_key):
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


def price(
    kept: list[dict],
    model_grades: list[dict] | None,
    args: dict,
    data: dict,
    filer_name: str | None = None,
) -> dict:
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

    info = []
    facility = _largest_facility(kept)
    amount_arg = _money_arg(args.get("amount"))
    if amount_arg is not None:
        result["amount"] = amount_arg
        result["amount_label"] = _USER_LABEL
    elif facility is not None:
        result["amount"] = _usd_value(facility, "commitment")
        if _usd_value(facility, "drawn") == 0:
            result["amount_label"] = _FULL_COMMITMENT
            info.append(_FULL_COMMITMENT)
        else:
            result["amount_label"] = str(facility.get("name") or "")
    no_amount = result["amount"] is None or result["amount"] <= 0

    rate_text = facility.get("rate_text") if facility else None
    result["current_rate_text"] = rate_text or None
    current_rate, rate_label = _current_rate(
        rate_text, _decimal(assumptions["funding_cost"])
    )
    result["current_rate"] = current_rate
    no_rate = current_rate is None

    defaulted = any(
        is_default(str(row.get("grade") or ""))
        for row in kept
        if isinstance(row, dict) and row.get("kind") == "rating"
    ) or is_default(str(args.get("grade") or ""))

    selected = _issuer_grade(kept, info, _name_key(filer_name))
    if selected is None:
        selected = _model_grade(model_grades)
    if selected is None and args.get("grade") and not is_default(str(args["grade"])):
        grade = str(args["grade"])
        number = notch("S&P", grade)
        if number is None:
            raise ValueError(f"invalid grade: {grade!r}")
        selected = (number, grade, _USER_LABEL)
    no_grade = selected is None and not defaulted
    if selected is not None:
        number, grade, grade_label = selected
        result["grade"] = grade
        result["grade_label"] = grade_label
        result["category"] = notch_category(number) or "unrated"

    filled = bool(pd_table.get("filled"))
    categories = pd_table.get("categories")
    if categories is None:
        categories = pd_table.get("pd")
    category = result["category"]
    pd_value = categories.get(category) if (filled and categories and category) else None
    pd_not_filled = not filled or (bool(category) and pd_value is None)

    messages = []
    if pd_not_filled:
        messages.append("not computed (PD table not filled)")
    if no_amount:
        messages.append("not computed (no amount)")
    if no_grade:
        messages.append("not computed (no grade)")
    if defaulted:
        messages.append("not computed (defaulted rating)")
    if no_rate:
        messages.extend((_NO_RATE, _NO_RATE_WC))
    elif rate_label:
        messages.append(rate_label)
    messages.extend(info)
    result["messages"] = messages

    if pd_not_filled or no_amount or no_grade or defaulted:
        return result

    pd = _decimal(pd_value)
    lgd = _decimal(assumptions["LGD"])
    capital_ratio = _decimal(assumptions["capital_ratio"])
    roe_target = _decimal(assumptions["ROE_target"])
    operating_cost = _decimal(assumptions["operating_cost"])
    deposit_margin = _decimal(assumptions["deposit_margin"])
    funding_cost = _decimal(assumptions["funding_cost"])
    risk_weight = _decimal(weights["weights"].get(
        category, weights["weights"]["unrated"]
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
