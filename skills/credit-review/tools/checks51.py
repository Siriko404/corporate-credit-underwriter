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

_EQUITY_INCLUDES_NCI_TAGS = frozenset({
    "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    "PartnersCapitalIncludingPortionAttributableToNoncontrollingInterest",
})
_MEZZ_INCLUDES_RNCI_TAGS = frozenset({
    "TemporaryEquityCarryingAmountIncludingPortionAttributableToNoncontrollingInterests",
    "RedeemableNoncontrollingInterestEquityCarryingAmount",
    "RedeemableNoncontrollingInterestEquityCommonCarryingAmount",
    "RedeemableNoncontrollingInterestEquityPreferredCarryingAmount",
})
_PRETAX_BEFORE_EQ_TAG = (
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"
)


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


def _tag(fact) -> str | None:
    return fact.get("tag") if isinstance(fact, dict) else None


def _or_zero(value: Decimal | None) -> Decimal:
    return _ZERO if value is None else value


def _plain(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _tie_status(variance: Decimal, tol: Decimal, disclosed: bool) -> str:
    if abs(variance) <= tol:
        return "pass"
    return "variance" if disclosed else "FAIL"


def _row_value(row: dict, field: str) -> Decimal | None:
    raw = row.get(field)
    if raw is None or raw == "":
        return None
    return Decimal(str(raw)) * _scale(row.get("unit"))


def _largest(rows: list[dict], field: str) -> dict | None:
    if not rows:
        return None
    return max(rows, key=lambda row: _or_zero(_row_value(row, field)))


def _filing_unit(debt_row: dict | None, facilities: list[dict]) -> Decimal:
    if debt_row is not None:
        return _scale(debt_row.get("unit"))
    facility_row = _largest(facilities, "commitment")
    if facility_row is not None:
        return _scale(facility_row.get("unit"))
    return Decimal(1000)


def _balance_nci(data: dict) -> Decimal:
    """Balance-sheet noncontrolling interest not already included in total_equity."""
    explicit = _value(data.get("nci"))
    if explicit is not None:
        return explicit
    if _tag(data.get("total_equity")) in _EQUITY_INCLUDES_NCI_TAGS:
        return _ZERO
    return _or_zero(_value(data.get("nci_balance")))


def _balance_redeemable_nci(data: dict) -> Decimal:
    """Redeemable NCI not already included in mezzanine_equity."""
    if _tag(data.get("mezzanine_equity")) in _MEZZ_INCLUDES_RNCI_TAGS:
        return _ZERO
    return _or_zero(_value(data.get("redeemable_nci")))


def _balance_liabilities(data: dict) -> tuple[Decimal | None, bool]:
    """Total liabilities and whether it was bridged from the L+E total.

    Many retailers report "total liabilities and shareholders' equity" but no
    "total liabilities" line.  Liabilities = L+E total - equity - mezzanine - NCI.
    """
    reported = _value(data.get("total_liabilities"))
    if reported is not None:
        return reported, False
    total = _value(data.get("liabilities_and_equity"))
    equity = _value(data.get("total_equity"))
    if total is None or equity is None:
        return None, False
    bridged = (
        total
        - equity
        - _balance_nci(data)
        - _or_zero(_value(data.get("mezzanine_equity")))
        - _balance_redeemable_nci(data)
    )
    return bridged, True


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
        liabilities, bridged = _balance_liabilities(data)
        residual = (
            assets
            - _or_zero(liabilities)
            - _or_zero(_value(data.get("total_equity")))
            - _balance_nci(data)
            - _or_zero(_value(data.get("mezzanine_equity")))
            - _balance_redeemable_nci(data)
            - _or_zero(disc_ops)
        )
        liab_eq = _value(data.get("liabilities_and_equity"))
        bs_total_ties = liab_eq is not None and abs(assets - liab_eq) <= tol
        if abs(residual) <= tol:
            status, text = "pass", "balance ties"
        elif liabilities is None:
            status = "not computed"
            text = f"not computed (no total liabilities line; residual {_plain(residual)})"
        elif disc_ops is not None:
            status, text = "warn", f"balance residual {_plain(residual)}"
        elif bridged:
            status, text = "warn", f"balance residual {_plain(residual)}"
        elif bs_total_ties:
            status = "warn"
            text = f"balance residual {_plain(residual)} (Assets equals LiabilitiesAndStockholdersEquity; unmapped balance-sheet line)"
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
        income_disc = disc_ops if disc_ops is not None else _value(data.get("discontinued_operations"))
        pretax_tag = _tag(data.get("pretax_income"))
        eq_inc_raw = _value(data.get("equity_method_income"))
        eq_inc = eq_inc_raw if pretax_tag == _PRETAX_BEFORE_EQ_TAG else None
        net_tag = _tag(data.get("net_income"))
        nci_fact = data.get("noncontrolling_interest")
        nci_inc = (
            _value(nci_fact)
            if net_tag == "NetIncomeLoss"
            and isinstance(nci_fact, dict)
            and nci_fact.get("tag") == "NetIncomeLossAttributableToNoncontrollingInterest"
            else None
        )
        income_residual = pretax - tax + _or_zero(eq_inc) + _or_zero(income_disc) - _or_zero(nci_inc) - net_income
        if abs(income_residual) > tol and eq_inc is None and eq_inc_raw is not None:
            if abs(income_residual + eq_inc_raw) <= tol:
                income_residual = income_residual + eq_inc_raw
                eq_inc = eq_inc_raw
        cont_ops = _value(data.get("continuing_ops"))
        cont_ties = False
        if cont_ops is not None:
            cont_res = pretax - tax + _or_zero(eq_inc) - cont_ops
            if abs(cont_res) <= tol:
                cont_ties = True
            elif eq_inc is None and eq_inc_raw is not None and abs(cont_res + eq_inc_raw) <= tol:
                cont_ties = True
        sign_inverted = (
            net_income != _ZERO
            and (
                abs(pretax - tax + net_income) <= tol
                or abs(pretax + tax + net_income) <= tol
            )
        )
        if abs(income_residual) <= tol:
            status, text = "pass", "income ties"
        elif income_disc is not None:
            status, text = "warn", f"income residual {_plain(income_residual)}"
        elif cont_ties:
            status = "warn"
            text = f"income residual {_plain(income_residual)} (continuing operations tie)"
        elif sign_inverted:
            status = "warn"
            text = f"income residual {_plain(income_residual)} (XBRL sign inversion)"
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

    by_kind = {}
    for item in kept or []:
        if isinstance(item, dict):
            by_kind.setdefault(item.get("kind"), []).append(item)
    debt_row = _largest(by_kind.get("debt_total", []), "total_debt")
    facilities = by_kind.get("facility", [])
    filing_unit = _filing_unit(debt_row, facilities)

    debt_current = _value(year_row.get("debt_current"))
    debt_noncurrent = _value(year_row.get("debt_noncurrent"))
    bs_debt = _or_zero(debt_current) + _or_zero(debt_noncurrent)
    tol = max(filing_unit, _DEBT_FRACTION * bs_debt)
    lease = _value(year_row.get("lease_or_other_debt"))
    disclosed = lease is not None and lease != _ZERO

    total_debt = _row_value(debt_row, "total_debt") if debt_row is not None else None
    if total_debt is not None:
        issuance_costs = _row_value(debt_row, "issuance_costs")
        discount = _row_value(debt_row, "discount")
    else:
        total_debt = _value(year_row.get("total_debt"))
        if total_debt is None:
            total_debt = _value(year_row.get("debt_total"))
        issuance_costs = _value(year_row.get("issuance_costs"))
        discount = _value(year_row.get("discount"))
    out = []
    if total_debt is None:
        out.append({"check": "carrying", "status": "not computed",
                    "text": "not computed (no debt total row)"})
    elif debt_current is None and debt_noncurrent is None:
        out.append({"check": "carrying", "status": "not computed",
                    "text": "not computed (no balance-sheet debt)"})
    else:
        principal_for_carry = _row_value(debt_row, "principal_total") if debt_row is not None else _value(year_row.get("principal_total"))
        if principal_for_carry is not None and principal_for_carry != total_debt:
            carrying = total_debt
        else:
            carrying = total_debt - _or_zero(issuance_costs) - _or_zero(discount)
        variance = carrying - bs_debt
        out.append({"check": "carrying", "status": _tie_status(variance, tol, disclosed),
                    "variance": variance, "tol": tol})

    maturity_rows = by_kind.get("maturity", [])
    if not maturity_rows:
        out.append({"check": "maturity", "status": "not computed",
                    "text": "not computed (no maturity rows)"})
        return out

    principal = _row_value(debt_row, "principal_total") if debt_row is not None else None
    if principal is None:
        principal = _value(year_row.get("principal_total"))
    if principal is None:
        principal = total_debt
    if principal is None:
        principal = _value(year_row.get("total_debt"))
    if principal is not None:
        maturity_sum = sum((_or_zero(_row_value(item, "amount")) for item in maturity_rows), _ZERO)
        variance = maturity_sum - principal
        out.append({"check": "maturity", "status": _tie_status(variance, tol, disclosed),
                    "variance": variance, "tol": tol})
    return out
