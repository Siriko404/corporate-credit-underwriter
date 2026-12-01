"""XBRL spread: turn an SEC companyfacts document into facts.json rows.

Python standard library only. One row per (line, period); the earliest-filed
fact wins and the other filings/tags that reported the same figure are kept as
alternates. Partial component tags are never added together.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from common import SKILL

TAXONOMY = "us-gaap"
UNIT = "USD"
FY_WINDOW_DAYS = 7
RULES_PATH = SKILL / "data" / "tag_rules.json"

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


def _shift_year(day: str, years: int) -> str:
    value = date.fromisoformat(day)
    try:
        value = value.replace(year=value.year - years)
    except ValueError:
        value = value.replace(year=value.year - years, day=28)
    return value.isoformat()


_ANNUAL_FORMS = frozenset({"10-K", "10-K/A", "10-KT", "10-KT/A", "20-F", "20-F/A"})


def _qualifies(fact: dict, kind: str, end: str, accn: str | None = None) -> bool:
    form = fact.get("form")
    if form is not None and str(form).strip().upper() not in _ANNUAL_FORMS:
        return False
    fact_end = fact.get("end")
    if fact_end is None:
        return False
    if abs((date.fromisoformat(fact_end) - date.fromisoformat(end)).days) > FY_WINDOW_DAYS:
        return False
    if kind == "flow":
        start = fact.get("start")
        if start is None:
            return False
        days = (date.fromisoformat(fact_end) - date.fromisoformat(start)).days
        return 350 <= days <= 380
    return "start" not in fact


def _qualifying(facts: dict, tags: list[str], kind: str, end: str,
                unit: str = UNIT, accn: str | None = None,
                kind_overrides: dict | None = None) -> dict:
    result = {}
    overrides = kind_overrides or {}
    for tag in tags:
        entries = (
            facts.get(TAXONOMY, {})
            .get(tag, {})
            .get("units", {})
            .get(unit, [])
        )
        tag_kind = overrides.get(tag, kind)
        result[tag] = [f for f in entries if _qualifies(f, tag_kind, end, accn)]
    return result


def _ordered(entries: list[dict]) -> list[dict]:
    return sorted(entries, key=lambda f: (f.get("filed") or "9999-12-31",
                                          f.get("accn") or ""))


def _conflicts(entries: list[dict], accn: str) -> bool:
    values = {f["val"] for f in entries if f.get("accn") == accn}
    return len(values) > 1


def _alternates(qualifying: dict, chosen_tag: str, chosen_fact: dict,
                unit: str) -> list[dict]:
    out = []
    for tag, entries in qualifying.items():
        for fact in _ordered(entries):
            if tag == chosen_tag and fact is chosen_fact:
                continue
            out.append({
                "tag": tag,
                "value": fact["val"],
                "accn": fact.get("accn"),
                "filed": fact.get("filed"),
                "unit": unit,
            })
    return out


def _row(line: str, tag: str, fact: dict, end: str, kind: str, accn: str,
         unit: str, alternates: list[dict]) -> dict:
    return {
        "id": "X_{0}_{1}".format(line, end[:4]),
        "kind": "xbrl",
        "line": line,
        "value": fact["val"],
        "taxonomy": TAXONOMY,
        "tag": tag,
        "unit": unit,
        "accn": fact.get("accn", accn),
        "period_end": end,
        "period_start": fact.get("start") if kind == "flow" else None,
        "alternates": alternates,
    }


def _bridge_total_liabilities(rows: list[dict], no_fact: list[list],
                              accn: str) -> list[dict]:
    """Fill total liabilities from a reported L+E total when no Liabilities tag exists.

    Liabilities = LiabilitiesAndStockholdersEquity - equity - mezzanine - redeemable NCI - NCI.
    Both sides are reported totals, so this is a bridge, never a sum of components.
    """
    by_key = {(row["line"], row["period_end"]): row for row in rows}
    bridged = []
    for (line, end), total in list(by_key.items()):
        if line != "liabilities_and_equity":
            continue
        if ("total_liabilities", end) in by_key:
            continue
        equity = by_key.get(("total_equity", end))
        if equity is None or equity.get("unit") != total.get("unit"):
            continue
        value = total["value"] - equity["value"]
        mezz = by_key.get(("mezzanine_equity", end))
        if mezz is not None and mezz.get("unit") == total.get("unit"):
            value -= mezz["value"]
        rnci = by_key.get(("redeemable_nci", end))
        mezz_covers_rnci = mezz is not None and mezz.get("tag") in _MEZZ_INCLUDES_RNCI_TAGS
        if rnci is not None and not mezz_covers_rnci and rnci.get("unit") == total.get("unit"):
            value -= rnci["value"]
        equity_includes_nci = equity.get("tag") in _EQUITY_INCLUDES_NCI_TAGS
        nci_bal = by_key.get(("nci_balance", end))
        nci = by_key.get(("noncontrolling_interest", end))
        if not equity_includes_nci:
            if nci_bal is not None and nci_bal.get("unit") == total.get("unit"):
                value -= nci_bal["value"]
            elif nci is not None and nci.get("period_start") is None and nci.get("unit") == total.get("unit"):
                value -= nci["value"]
        bridged.append({
            "id": "X_total_liabilities_{0}".format(end[:4]),
            "kind": "xbrl",
            "line": "total_liabilities",
            "value": value,
            "taxonomy": TAXONOMY,
            "tag": "derived:LiabilitiesAndStockholdersEquity",
            "unit": total["unit"],
            "accn": total.get("accn", accn),
            "period_end": end,
            "period_start": None,
            "alternates": [],
        })
    for row in bridged:
        rows.append(row)
        missing = ["total_liabilities", row["period_end"]]
        while missing in no_fact:
            no_fact.remove(missing)
    return rows


def build(companyfacts: dict, fy_end: date, accn: str, rules: list[dict]) -> dict:
    rows, no_fact, conflicts = [], [], []
    current = fy_end.isoformat() if isinstance(fy_end, date) else str(fy_end)

    for rule in rules:
        line, kind = rule["line"], rule["kind"]
        unit = rule.get("unit", UNIT)
        if kind == "flow":
            years = [current, _shift_year(current, 1), _shift_year(current, 2)]
        elif kind == "aux":
            years = [current]
        else:
            years = [current, _shift_year(current, 1)]

        tags = rule["tags"]
        overrides = rule.get("kind_overrides", {})
        negate_tags = set(rule.get("negate_if_negative_tags") or ())
        for end in years:
            qualifying = _qualifying(companyfacts, tags, kind, end, unit,
                                     accn, overrides)
            for tag in negate_tags:
                if tag in qualifying:
                    qualifying[tag] = [
                        {**f, "val": -f["val"]}
                        for f in qualifying[tag]
                        if f.get("val") is not None and f["val"] < 0
                    ]
            chosen_tag, chosen_fact = None, None
            for tag in tags:
                if qualifying[tag]:
                    chosen_tag = tag
                    chosen_fact = _ordered(qualifying[tag])[0]
                    break

            if chosen_fact is None:
                no_fact.append([line, end])
                continue
            if _conflicts(qualifying[chosen_tag], chosen_fact.get("accn", accn)):
                conflicts.append([line, end])
                continue

            rows.append(_row(
                line, chosen_tag, chosen_fact, end, kind, accn, unit,
                _alternates(qualifying, chosen_tag, chosen_fact, unit),
            ))

    rows = _bridge_total_liabilities(rows, no_fact, accn)
    return {
        "accn": accn,
        "fy_end": current,
        "rows": rows,
        "no_fact": no_fact,
        "conflicts": conflicts,
        "model_inputs": {},
    }
