from __future__ import annotations

import re
from datetime import date

from common import norm_space


class Stop(Exception):
    pass


_PINNED = re.compile(r"^([^=\s]+)=(\d+)$")
_SEC_FIELDS = ("cik", "name", "ticker", "exchange")
_DROP_WORDS = frozenset({
    "the", "inc", "incorporated", "corp", "corporation", "co", "company",
    "ltd", "limited", "plc", "holdings", "holding", "group",
})
_FILING_KEYS = ("accessionNumber", "form", "filingDate", "reportDate", "primaryDocument")


def _entries(tickers: dict) -> list[dict]:
    fields = [str(field).strip().lower() for field in tickers.get("fields", _SEC_FIELDS)]
    index = {field: fields.index(field) for field in _SEC_FIELDS if field in fields}

    def value(row: list, field: str):
        at = index.get(field)
        return row[at] if at is not None and at < len(row) else ""

    return [{
        "cik": int(value(row, "cik")),
        "ticker": norm_space(value(row, "ticker")).upper(),
        "name": norm_space(value(row, "name")),
        "exchange": norm_space(value(row, "exchange")),
    } for row in tickers.get("data", [])]


def _norm_name(s: str) -> str:
    text = norm_space(s).casefold().replace("'", "")
    chars = [ch if ch.isalnum() or ch == "&" else " " for ch in text]
    return " ".join("".join(chars).split())


def _bare_name(s: str) -> str:
    words = _norm_name(s).split()
    while words and words[-1] in _DROP_WORDS:
        words.pop()
    if words and words[0] == "the":
        words.pop(0)
    return " ".join(words)


def _norm_ticker(s: str) -> str:
    return norm_space(s).upper().replace(".", "-").replace("/", "-")


def match(query: str, tickers: dict) -> list[dict]:
    entries = _entries(tickers)
    q = norm_space(query)
    pinned = _PINNED.fullmatch(q)
    if pinned:
        label, cik = _norm_ticker(pinned.group(1)), int(pinned.group(2))
        by_ticker = [entry for entry in entries if _norm_ticker(entry["ticker"]) == label]
        if by_ticker and by_ticker[0]["cik"] == cik:
            return [{**by_ticker[0], "ticker": label}]
        raise Stop(f"No SEC filer matches {q}.")
    if q.isdigit():
        return [entry for entry in entries if entry["cik"] == int(q)]
    ticker = _norm_ticker(q)
    hit = [entry for entry in entries if _norm_ticker(entry["ticker"]) == ticker]
    if hit:
        return hit
    name = _norm_name(q)
    hit = [entry for entry in entries if _norm_name(entry["name"]) == name]
    if hit:
        return hit
    bare = _bare_name(q)
    if bare:
        hit = [entry for entry in entries if _bare_name(entry["name"]) == bare]
        if hit:
            return hit
    if not name:
        return []
    word = re.compile(r"(?<![a-z0-9])" + re.escape(name) + r"(?![a-z0-9])")
    return [entry for entry in entries if word.search(_norm_name(entry["name"]))]


def pick(query: str, tickers: dict) -> dict:
    q = norm_space(query)
    matches = match(q, tickers)
    if not matches:
        raise Stop(f"No SEC filer matches {q}.")
    by_cik: dict[int, dict] = {}
    for entry in matches:
        by_cik.setdefault(entry["cik"], entry)
    if len(by_cik) > 1:
        raise Stop("\n".join(
            f"  {entry['ticker']}  CIK {entry['cik']}  {entry['name']} ({entry['exchange']})"
            for entry in by_cik.values()
        ))
    return next(iter(by_cik.values()))


def firm_line(query: str, entry: dict) -> str:
    return f"firm: {norm_space(query)} = {entry['name']}, CIK {entry['cik']}"


def _filings(submissions: dict, as_of: date, form: str) -> list[dict]:
    recent = submissions.get("filings", {}).get("recent", {})
    columns = [recent.get(key, []) for key in _FILING_KEYS]
    cutoff = as_of.isoformat()
    rows = []
    for accn, kind, filed, report, primary in zip(*columns):
        if kind == form and filed <= cutoff:
            rows.append({
                "accn": accn,
                "filed": filed,
                "fy_end": report,
                "primary_doc": primary,
            })
    rows.sort(key=lambda row: (row["filed"], row["accn"]), reverse=True)
    return rows


def annual_filings(submissions: dict, as_of: date) -> list[dict]:
    return _filings(submissions, as_of, "10-K")


def amendments(submissions: dict, as_of: date, selected: dict) -> list[dict]:
    period = selected.get("fy_end") or selected.get("reportDate")
    return [
        row for row in _filings(submissions, as_of, "10-K/A")
        if row["fy_end"] == period
    ]


def latest_10k(submissions: dict, as_of: date) -> dict:
    rows = annual_filings(submissions, as_of)
    if not rows:
        raise Stop("No 10-K found; only US 10-K filers are supported")
    return rows[0]


def scope(submissions: dict, revenue_units: set[str]) -> None:
    raw = submissions.get("sic")
    if raw is None or not str(raw).strip():
        raise Stop("Out of scope: SIC code missing")
    try:
        sic = int(str(raw).strip())
    except ValueError:
        raise Stop("Out of scope: SIC code missing") from None
    if 4900 <= sic <= 4999 or 6000 <= sic <= 6999:
        raise Stop(f"Out of scope: financial or utility SIC {sic}")
    if not revenue_units:
        raise Stop("Out of scope: no USD revenue facts")
    if "USD" not in revenue_units:
        raise Stop("Out of scope: revenue not reported in USD")
def _matches_fy_rev(fact: dict, fy_end: date, window_days: int = 45) -> bool:
    try:
        end = date.fromisoformat(fact["end"])
        start = date.fromisoformat(fact["start"])
    except (KeyError, TypeError, ValueError):
        return False
    return abs((end - fy_end).days) <= window_days and 350 <= (end - start).days <= 380


def revenue_units(companyfacts: dict, fy_end: date, rules: list[dict], window_days: int = 45) -> set[str]:
    tags = next((rule.get("tags", []) for rule in rules if rule.get("line") == "revenue"), [])
    units: set[str] = set()
    facts = companyfacts.get("facts", {}) if isinstance(companyfacts, dict) else {}
    taxonomy = facts.get("us-gaap", {}) if isinstance(facts, dict) else {}
    for tag in tags:
        by_unit = taxonomy.get(tag, {}).get("units", {})
        for unit, entries in by_unit.items():
            if any(isinstance(fact, dict) and _matches_fy_rev(fact, fy_end, window_days) for fact in entries):
                units.add(unit)
    return units


def check_scope(
    submissions: dict,
    as_of: date,
    *,
    companyfacts: dict | None = None,
    rules: list[dict] | None = None,
    min_filed: date | None = None,
) -> tuple[bool, str]:
    """Shared scope predicate used by both FETCH and the skill-test draw."""
    raw = submissions.get("sic") if isinstance(submissions, dict) else None
    if raw is None or not str(raw).strip():
        return False, "SIC code missing"
    try:
        sic = int(str(raw).strip())
    except ValueError:
        return False, "SIC code missing"
    if 4900 <= sic <= 4999 or 6000 <= sic <= 6999:
        return False, f"financial or utility SIC {sic}"
    rows = annual_filings(submissions, as_of)
    if not rows:
        return False, "no 10-K (20-F/40-F only)"
    latest = rows[0]
    filed = latest.get("filed") or ""
    try:
        filed_date = date.fromisoformat(filed)
    except ValueError:
        return False, "no 10-K (20-F/40-F only)"
    if min_filed is not None and filed_date < min_filed:
        return False, "10-K older than 18 months"
    if companyfacts is not None and rules is not None:
        fy_raw = latest.get("fy_end") or ""
        try:
            fy_end = date.fromisoformat(fy_raw)
        except ValueError:
            return False, "no USD revenue facts"
        units = revenue_units(companyfacts, fy_end, rules)
        if not units:
            return False, "no USD revenue facts"
        if "USD" not in units:
            return False, "revenue not reported in USD"
    return True, filed
