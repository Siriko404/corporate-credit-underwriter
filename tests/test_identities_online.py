"""Online-filer identities: synthetic KSS-shaped facts (tags and structure only).

The fixture mirrors the XBRL shape where the balance sheet reports a
"Total liabilities and shareholders' equity" line but no "Liabilities" total.
Every number here is invented.
"""
import json
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import checks51
import finish
import spread

ACCN = "0000000001-26-000001"
FY_END = date(2026, 1, 31)
FY_END_S = FY_END.isoformat()
PRIOR_END_S = "2025-01-31"
RULES = Path(_TOOLS) / ".." / "data" / "tag_rules.json"


def f(amount, unit="USD"):
    return {"amount": Decimal(str(amount)), "unit": unit}


def _fact(value, end, start=None, filed="2026-03-19"):
    out = {"end": end, "val": value, "accn": ACCN, "filed": filed}
    if start is not None:
        out["start"] = start
    return out


def kss_shaped_companyfacts():
    """No `Liabilities` tag; only Assets, equity and the L+E total are tagged."""
    balance = {
        "Assets": {FY_END_S: 90000000, PRIOR_END_S: 80000000},
        "LiabilitiesCurrent": {FY_END_S: 20000000, PRIOR_END_S: 15000000},
        "StockholdersEquity": {FY_END_S: 40000000, PRIOR_END_S: 35000000},
        "LiabilitiesAndStockholdersEquity": {FY_END_S: 90000000, PRIOR_END_S: 80000000},
        "LongTermDebtCurrent": {FY_END_S: 5000000, PRIOR_END_S: 3000000},
        "LongTermDebtNoncurrent": {FY_END_S: 15000000, PRIOR_END_S: 12000000},
    }
    taxonomy = {}
    for tag, by_end in balance.items():
        taxonomy[tag] = {"units": {"USD": [
            _fact(value, end) for end, value in by_end.items()
        ]}}
    flows = {
        "RevenueFromContractWithCustomerExcludingAssessedTax": {
            FY_END_S: 60000000, PRIOR_END_S: 55000000},
        "OperatingIncomeLoss": {FY_END_S: 8000000, PRIOR_END_S: 7000000},
        "DepreciationAndAmortization": {FY_END_S: 2000000, PRIOR_END_S: 2000000},
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": {
            FY_END_S: 7000000, PRIOR_END_S: 6000000},
        "IncomeTaxExpenseBenefit": {FY_END_S: 2000000, PRIOR_END_S: 1500000},
        "ProfitLoss": {FY_END_S: 5000000, PRIOR_END_S: 4500000},
    }
    for tag, by_end in flows.items():
        taxonomy[tag] = {"units": {"USD": [
            _fact(value, end, start=(end[:4] + "-02-01")) for end, value in by_end.items()
        ]}}
    return {"us-gaap": taxonomy}


def _rules():
    with open(RULES, encoding="utf-8") as handle:
        return json.load(handle)


def kss_shaped_facts():
    return spread.build(kss_shaped_companyfacts(), FY_END, ACCN, _rules())


def _by_year(facts):
    return finish._facts_by_year(facts)


def _check(facts, year, check="balance"):
    return [c for c in checks51.identities(facts)
            if c["check"] == check and c["year"] == year][0]


class OnlineBalanceIdentityTest(unittest.TestCase):
    def test_kss_shaped_balance_verifies_without_liabilities_tag(self):
        facts = kss_shaped_facts()
        by_year = _by_year(facts)
        for year in ("2026", "2025"):
            with self.subTest(year=year):
                check = _check(by_year, year)
                self.assertEqual(check["status"], "pass")
                self.assertEqual(check["residual"], Decimal(0))
                self.assertNotIn("discontinued", check["text"])
                self.assertIn("total_liabilities", by_year[year])

    def test_planted_one_million_gap_still_fails(self):
        facts = kss_shaped_facts()
        for row in facts["rows"]:
            if row["line"] == "total_assets" and row["period_end"] == FY_END_S:
                row["value"] = row["value"] + 1000000
        check = _check(_by_year(facts), "2026")
        self.assertNotEqual(check["status"], "pass")
        self.assertEqual(check["residual"], Decimal(1000000))

    def test_missing_liabilities_and_bridge_names_the_missing_line(self):
        facts = {"2026": {
            "total_assets": f(100000000),
            "total_equity": f(40000000),
        }}
        check = _check(facts, "2026")
        self.assertEqual(check["status"], "not computed")
        self.assertIn("no total liabilities line", check["text"])
        self.assertNotIn("discontinued operations", check["text"])


class OnlineCarryingCheckTest(unittest.TestCase):
    def test_carrying_uses_a_debt_total_from_facts(self):
        for key in ("total_debt", "debt_total"):
            with self.subTest(key=key):
                facts = {"2026": {
                    "debt_current": f(5000000),
                    "debt_noncurrent": f(15000000),
                    key: f(20000000),
                }}
                carrying = [c for c in checks51.debt_tie(facts, [])
                            if c["check"] == "carrying"][0]
                self.assertEqual(carrying["status"], "pass")
                self.assertEqual(carrying["variance"], Decimal(0))


if __name__ == "__main__":
    unittest.main()
