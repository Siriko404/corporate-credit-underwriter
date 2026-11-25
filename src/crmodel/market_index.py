"""CRSP daily value-weighted market return and monthly reconciliation (private VM only)."""
from __future__ import annotations

import collections
import datetime as dt
from decimal import Decimal, InvalidOperation

_COMMON_STOCKS = {10, 11}
_TOLERANCE = Decimal("0.001")


def _dec(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    text = str(value).strip()
    if not text or text.casefold() in ("nan", "none", "null"):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _day(value):
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value)[:10])


def daily_vw(dsf_rows):
    """Value-weighted daily return from legacy DSF rows, using prior-day market cap."""
    by_stock = collections.defaultdict(list)
    for row in dsf_rows:
        try:
            code = int(row.get("shrcd"))
        except (TypeError, ValueError):
            continue
        if code not in _COMMON_STOCKS:
            continue
        by_stock[str(row.get("permno", ""))].append(row)

    contributions = collections.defaultdict(list)
    for rows in by_stock.values():
        rows.sort(key=lambda row: _day(row["date"]))
        for index in range(1, len(rows)):
            current, prior = rows[index], rows[index - 1]
            ret = _dec(current.get("ret"))
            price = _dec(prior.get("prc"))
            shares = _dec(prior.get("shrout"))
            if ret is None or price is None or shares is None:
                continue
            mcap = abs(price) * shares
            if mcap <= 0:
                continue
            contributions[_day(current["date"])].append((ret, mcap))

    out = []
    for day in sorted(contributions):
        items = contributions[day]
        denominator = sum((weight for _, weight in items), Decimal(0))
        if denominator <= 0:
            continue
        numerator = sum((ret * weight for ret, weight in items), Decimal(0))
        out.append((day, numerator / denominator))
    return out


def monthly_check(daily, msi_rows):
    """Return months whose compounded daily return differs from the monthly index."""
    compounded = collections.defaultdict(lambda: Decimal(1))
    for day, ret in daily:
        compounded[_day(day).strftime("%Y-%m")] *= Decimal(1) + ret

    bad = []
    for row in msi_rows or []:
        month = str(row.get("month") or row.get("date") or "")[:7]
        expected = _dec(row.get("vwretd"))
        if not month or expected is None:
            continue
        actual = compounded[month] - Decimal(1)
        if abs(actual - expected) > _TOLERANCE:
            bad.append(month)
    return bad
