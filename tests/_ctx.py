import copy
import json
import re
import sys
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import downside
import pricing
import ratios
import verdict
from tests import _pricing

_ACCN = "0000000001-26-000001"
_NAME = "Example Industrial Co"


def _facts():
    values = {
        "revenue": (1000, 950, 900),
        "cost_of_sales": (600, 570, 540),
        "operating_income": (60, 55, 50),
        "dep_amort": (40, 35, 30),
        "impairment": (0, 0, 0),
        "interest_expense": (20, 19, 18),
        "income_tax": (10, 9, 8),
        "debt_current": (50, 45, 40),
        "debt_noncurrent": (450, 430, 420),
        "cash": (50, 45, 40),
        "cfo": (80, 75, 70),
        "capex": (30, 28, 26),
        "current_assets": (300, 280, 260),
        "current_liabilities": (200, 190, 180),
        "receivables": (100, 95, 90),
        "inventory": (100, 90, 80),
        "payables": (80, 75, 70),
        "total_liabilities": (600, 570, 550),
        "total_equity": (400, 380, 360),
    }
    rows = []
    for line, amounts in values.items():
        for year, amount in zip((2025, 2024, 2023), amounts):
            rows.append({
                "id": f"X_{line}_{year}",
                "kind": "xbrl",
                "line": line,
                "value": Decimal(amount) * Decimal(1000000),
                "tag": f"us-gaap:{line}",
                "unit": "USD",
                "accn": _ACCN,
                "period_end": f"{year}-12-31",
            })
    return {"accn": _ACCN, "fy_end": "2025-12-31", "rows": rows}


def _kept():
    return [
        {
            "id": "R1", "kind": "facility", "passage_id": "P1",
            "quote": "The revolving facility has a commitment and a drawn balance.",
            "name": "Revolver", "commitment": 500.0, "drawn": 300.0,
            "rate_text": "SOFR + 175 bps", "maturity_date": "2029-12-31",
            "letters_of_credit": 20.0, "availability": 180.0, "unit": "millions",
        },
        {
            "id": "R2", "kind": "covenant", "passage_id": "P2",
            "quote": "The leverage ratio shall not exceed 4.00x; reported 3.00x.",
            "name": "leverage", "type": "maximum", "basis": "earnings",
            "level": 4.0, "reported": 3.0, "unit": "ratio",
            "period_end": "2025-12-31", "facility": "Revolver",
            "springing": False, "trigger": None, "trigger_met": "unknown",
            "not_reported_reason": None, "filing": "latest",
        },
        {
            "id": "R3", "kind": "covenant", "passage_id": "P2",
            "quote": "Interest coverage shall not be less than 2.00x; reported 2.50x.",
            "name": "interest coverage", "type": "minimum", "basis": "earnings",
            "level": 2.0, "reported": 2.5, "unit": "ratio",
            "period_end": "2025-12-31", "facility": "Revolver",
            "springing": False, "trigger": None, "trigger_met": "unknown",
            "not_reported_reason": None, "filing": "latest",
        },
        {
            "id": "R4", "kind": "maturity", "passage_id": "P3",
            "quote": "Scheduled principal matures in 2029.", "year": 2029,
            "amount": 500.0, "unit": "millions",
        },
        {
            "id": "R5", "kind": "adjusted_ebitda", "passage_id": "P4",
            "quote": "Adjusted EBITDA is reported for the fiscal year.",
            "value": 130.0, "period_end": "2025-12-31", "unit": "millions",
        },
        {
            "id": "R6", "kind": "rating", "passage_id": "P5",
            "quote": "The issuer credit rating is BB+.",
            "agency": "S&P", "grade": "BB+", "what_is_rated": "issuer credit rating",
            "date": "2026-01-15",
        },
        {
            "id": "R7", "kind": "risk", "passage_id": "P6",
            "quote": "Refinancing conditions may tighten.", "text": "Refinancing conditions may tighten.",
        },
        {
            "id": "R8", "kind": "amendment", "passage_id": "P7",
            "quote": "The facility amendment extends maturity.", "date": "2026-02-01",
            "change": "extends maturity",
        },
    ]


def make_ctx(**overrides):
    facts = _facts()
    kept = _kept()
    with open(_ROOT / "skills" / "credit-review" / "data" / "ratio_defs.json", encoding="utf-8") as fh:
        defs = json.load(fh)
    ratio_values = ratios.build(facts, defs)
    args = {
        "as_of": "2026-03-15", "amount": None, "term_years": None,
        "deposits": None, "fees": None, "grade": None,
    }
    ctx = {
        "meta": {
            "name": _NAME, "ticker": "EXM", "latest_accn": _ACCN,
            "latest_filed": "2026-03-01", "fy_end": "2025-12-31",
            "amendments": [], "as_of": args["as_of"],
        },
        "facts": facts,
        "checked": {"round": 1, "kept": kept, "set_aside": []},
        "ratios": ratio_values,
        "identities": [
            {"year": str(year), "check": check, "status": "pass",
             "residual": Decimal(0), "text": f"{check} ties"}
            for year in (2025, 2024, 2023)
            for check in ("balance", "income")
        ],
        "debt_tie": [
            {"check": check, "status": "pass", "variance": Decimal(0),
             "tol": Decimal(5000000)}
            for check in ("carrying", "maturity")
        ],
        "verdict": verdict.decide(kept),
        "downside": downside.table(kept, ratio_values),
        "model": {
            "state": "not available",
            "lines": ["Model grades: not available on this device"],
            "grades": [],
        },
        "pricing": pricing.price(kept, [], args, _pricing.data(), filer_name=_NAME),
        "warnings": [],
        "limits": [
            "Public filings only; no management contact.",
            "Covenant ratios are company-reported; agreement definitions are not recomputed.",
        ],
        "args": args,
    }
    ctx.update(copy.deepcopy(overrides))
    return ctx


def make_sources(ctx, led, md):
    fy_end = str((ctx.get("facts") or {}).get("fy_end") or "")
    year = int(fy_end[:4]) if fy_end else None
    derived = {}
    for name, years in (ctx.get("ratios") or {}).items():
        present = [(int(item_year), value) for item_year, value in years.items() if value is not None]
        for item_year, value in present:
            derived[f"{name}:{item_year}"] = value
        if present:
            current = years.get(year, years.get(str(year))) if year is not None else None
            derived[name] = current if current is not None else max(present)[1]
    decision = ctx.get("verdict") or {}
    for item in list(decision.get("tested") or []) + list(decision.get("not_tested") or []):
        if item.get("headroom") is not None:
            derived[f"hr:{item['name']}"] = item["headroom"]
    for row in ctx.get("downside") or []:
        for fall, text in (row.get("falls") or {}).items():
            match = re.match(r"-?\d[\d,]*(?:\.\d+)?", str(text))
            if match is not None:
                derived[f"ds:{row['name']}:{fall}"] = Decimal(match.group().replace(",", ""))
    for row in ctx.get("debt_tie") or []:
        derived[f"debt_tie:{row['check']}"] = row["variance"]
        derived[f"debt_tie_tol:{row['check']}"] = row["tol"]
    for row in ctx.get("identities") or []:
        derived[f"identity:{row['year']}:{row['check']}"] = row["residual"]
    pricing_result = ctx.get("pricing") or {}
    for name, formula in (
        ("expected_loss", "el"), ("capital_charge", "cc"),
        ("rate_floor", "rate_floor"), ("required_rate", "req_rate"),
        ("roe_at_current", "roe_curr"), ("wc_income", "wc_inc"),
        ("wc_required_rate", "wc_req_rate"), ("wc_roe", "wc_roe"),
    ):
        derived[formula] = pricing_result.get(name)
    derived["policy_window"] = Decimal(3)
    coverage = 0
    if year is not None:
        for offset in range(3):
            current = year - offset
            needed = ["ebit_to_interest"] + (["debt_to_ebitda", "fcf_to_debt"] if offset < 2 else [])
            values = (ctx.get("ratios") or {}).get
            if all(values(name, {}).get(current, values(name, {}).get(str(current))) is not None for name in needed):
                coverage += 1
    derived["policy_years"] = Decimal(coverage)
    args = ctx.get("args") or {}
    labels = {
        "amount": "[user input]" if args.get("amount") is not None else "[desk assumption]",
        "term_years": "[user input]" if args.get("term_years") is not None else "[desk assumption]",
        "grade": "[user input]" if args.get("grade") else "[desk assumption]",
        "LGD": "[desk assumption]",
        "capital_ratio": "[desk assumption]",
        "ROE_target": "[desk assumption]",
        "operating_cost": "[desk assumption]",
        "deposit_margin": "[desk assumption]",
        "funding_cost": "[desk assumption]",
        "deposits": pricing_result.get("deposits_label") or "[labelled example]",
        "fees": pricing_result.get("fees_label") or "[labelled example]",
    }
    lines = md.splitlines()
    literals = [
        f"- {literal}" for literal in (
            "10-K older than 15 months",
            "later 10-Q and 8-K filings were not read",
        ) if f"- {literal}" in lines
    ]
    if "## 8. Policy Check" in md:
        section = md.split("## 8. Policy Check", 1)[1].split("\n## ", 1)[0]
        for line in section.splitlines():
            if (
                line.startswith("| ")
                and line not in ("| Item | Status |", "| --- | --- |")
                and "partial (" not in line
            ):
                literals.append(line)
    data = {f"{name}.json": value for name, value in _pricing.data().items()}
    data["pd_table.json"]["categories"] = data["pd_table.json"]["pd"]
    return {
        "facts": ctx.get("facts") or {},
        "kept": {row["id"]: row for row in (ctx.get("checked") or {}).get("kept", [])},
        "derived": derived,
        "data": data,
        "ledger": led.entries,
        "labels": labels,
        "literals": literals,
    }
