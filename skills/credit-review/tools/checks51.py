"""Section 5.1 checks: statement identities and debt tie-out.

Pure functions over the FETCH facts and the kept rows. Python standard library only.
"""
from __future__ import annotations

from decimal import Decimal

_ZERO = Decimal(0)
_ONE = Decimal(1)
_TOL_FRACTION = Decimal("0.001")
_DEBT_FRACTION = Decimal("0.01")

_SCALES = {
    "": _ONE, "usd": _ONE, "dollar": _ONE, "dollars": _ONE,
    "unit": _ONE, "units": _ONE,
    "thousand": Decimal(1000), "thousands": Decimal(1000),
    "million": Decimal(1000000), "millions": Decimal(1000000),
    "billion": Decimal(1000000000), "billions": Decimal(1000000000),
}


def _scale(unit) -> Decimal:
    return _SCALES.get(str(unit or "").strip().lower(), _ONE)


def _value(fact) -> Decimal | None:
    if fact is None:
        return None
    if isinstance(fact, dict):
        raw = fact.get("amount", fact.get("val", fact.get("value")))
        unit = fact.get("unit", "USD")
    else:
        raw, unit = fact, "USD"
    if raw is None or raw == "":
        return None
    return Decimal(str(raw)) * _scale(unit)


def _or_zero(value: Decimal | None) -> Decimal:
    return _ZERO if value is None else value


def _plain(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _tie_status(variance: Decimal, tol: Decimal, disclosed: bool) -> str:
    if abs(variance) <= tol:
        return "pass"
    return "variance" if disclosed else "FAIL"


def _label(row: dict) -> str:
    return str(row.get("line", row.get("tag", row.get("name", "")))).strip().lower()


def _first(by_line: dict, *names: str) -> Decimal | None:
    for name in names:
        rows = by_line.get(name)
        if rows:
            return _value(rows[0])
    return None


def identities(facts: dict) -> list[dict]:
    """One balance and (where the inputs exist) one income check per fiscal year."""
    out = []
    for year in sorted(facts):
        data = facts[year]
        if not isinstance(data, dict):
            continue
        assets_fact = data.get("total_assets")
        assets = _value(assets_fact)
        if assets is None:
            continue
        revenue = _value(data.get("revenue"))
        unit = assets_fact.get("unit", "USD") if isinstance(assets_fact, dict) else "USD"
        tol = max(_scale(unit), _TOL_FRACTION * max(abs(assets), abs(revenue or _ZERO)))

        disc_ops = _value(data.get("disc_ops"))
        residual = (
            assets
            - _or_zero(_value(data.get("total_liabilities")))
            - _or_zero(_value(data.get("total_equity")))
            - _or_zero(_value(data.get("nci")))
            - _or_zero(disc_ops)
        )
        if abs(residual) <= tol:
            status, text = "pass", "balance ties"
        elif disc_ops is not None:
            status, text = "warn", f"balance residual {_plain(residual)}"
        else:
            status = "unverifiable"
            text = f"unverifiable (discontinued operations not reported; residual {_plain(residual)})"
        out.append({"year": year, "check": "balance", "status": status,
                    "residual": residual, "text": text})

        pretax = _value(data.get("pretax_income"))
        tax = _value(data.get("income_tax"))
        net_income = _value(data.get("net_income"))
        if pretax is None or tax is None or net_income is None:
            continue
        income_residual = pretax - tax + _or_zero(disc_ops) - net_income
        if abs(income_residual) <= tol:
            status, text = "pass", "income ties"
        elif disc_ops is not None:
            status, text = "warn", f"income residual {_plain(income_residual)}"
        else:
            status = "unverifiable"
            text = f"unverifiable (discontinued operations not reported; residual {_plain(income_residual)})"
        out.append({"year": year, "check": "income", "status": status,
                    "residual": income_residual, "text": text})
    return out


def debt_tie(facts: dict, kept: list[dict]) -> list[dict]:
    """Compare the debt note with the balance sheet and the maturity schedule."""
    year_row = {}
    for key in sorted(facts):
        if isinstance(facts[key], dict):
            year_row = facts[key]
    if not year_row:
        year_row = facts

    debt_facts = [year_row.get("debt_current"), year_row.get("debt_noncurrent")]
    unit = next((item.get("unit", "USD") for item in debt_facts if isinstance(item, dict)), "USD")
    bs_debt = _or_zero(_value(year_row.get("debt_current"))) + _or_zero(_value(year_row.get("debt_noncurrent")))
    tol = max(_scale(unit), _DEBT_FRACTION * bs_debt)

    by_line = {}
    for item in kept or []:
        by_line.setdefault(_label(item), []).append(item)
    disclosed = any("lease" in line or "other debt" in line or "other_debt" in line for line in by_line)

    total_debt = _first(by_line, "total_debt")
    if total_debt is None:
        total_debt = _value(year_row.get("total_debt"))
    principal = _first(by_line, "principal", "total_principal")
    if principal is None:
        principal = total_debt

    out = []
    if total_debt is not None:
        carrying = (
            total_debt
            - _or_zero(_first(by_line, "issuance_costs"))
            - _or_zero(_first(by_line, "discount"))
        )
        variance = carrying - bs_debt
        out.append({"check": "carrying", "status": _tie_status(variance, tol, disclosed),
                    "variance": variance, "tol": tol})

    maturities = [_or_zero(_value(item)) for item in by_line.get("maturity", [])]
    if maturities and principal is not None:
        variance = sum(maturities, _ZERO) - principal
        out.append({"check": "maturity", "status": _tie_status(variance, tol, disclosed),
                    "variance": variance, "tol": tol})
    return out
