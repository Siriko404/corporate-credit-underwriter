"""A802: US-GAAP accounting identity coverage (balance-sheet NCI, redeemable NCI, partnerships, Assets==L+E, continuing ops) with failing controls."""
from __future__ import annotations

import json
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
for _p in (str(_ROOT), _TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import checks51  # noqa: E402
import spread  # noqa: E402
from tests.acceptance import skill_test  # noqa: E402

_RULES = json.loads((_ROOT / "skills" / "credit-review" / "data" / "tag_rules.json").read_text(encoding="utf-8"))


def _bal(val, end="2025-12-31"):
    return {"units": {"USD": [{"end": end, "val": val, "form": "10-K", "filed": "2026-02-20", "accn": "A1"}]}}


def _flow(val, start="2025-01-01", end="2025-12-31"):
    return {"units": {"USD": [{"start": start, "end": end, "val": val, "form": "10-K", "filed": "2026-02-20", "accn": "A1"}]}}


def _to_by_year(out, end="2025-12-31"):
    year = end[:4]
    return {
        year: {
            r["line"]: {"value": r["value"], "unit": r["unit"], "tag": r["tag"]}
            for r in out["rows"]
            if r["period_end"] == end
        }
    }


class A802GaapIdentityCoverageTest(unittest.TestCase):
    def test_balance_nci_not_shadowed_by_flow_nci(self):
        cf = {
            "us-gaap": {
                "Assets": _bal(1000),
                "Liabilities": _bal(600),
                "StockholdersEquity": _bal(350),
                "MinorityInterest": _bal(50),
                "NetIncomeLossAttributableToNoncontrollingInterest": _flow(8),
            }
        }
        out = spread.build(cf, date(2025, 12, 31), "A1", _RULES)
        res = checks51.identities(_to_by_year(out))
        self.assertEqual(res[0]["status"], "pass")
        self.assertEqual(res[0]["residual"], Decimal(0))

    def test_equity_including_nci_does_not_double_count_nci_balance(self):
        cf = {
            "us-gaap": {
                "Assets": _bal(1000),
                "Liabilities": _bal(600),
                "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest": _bal(400),
                "MinorityInterest": _bal(50),
            }
        }
        out = spread.build(cf, date(2025, 12, 31), "A1", _RULES)
        res = checks51.identities(_to_by_year(out))
        self.assertEqual(res[0]["status"], "pass")
        self.assertEqual(res[0]["residual"], Decimal(0))

    def test_temporary_equity_plus_redeemable_nci_closes_balance(self):
        cf = {
            "us-gaap": {
                "Assets": _bal(1000),
                "Liabilities": _bal(500),
                "TemporaryEquityCarryingAmountAttributableToParent": _bal(120),
                "RedeemableNoncontrollingInterestEquityCarryingAmount": _bal(30),
                "StockholdersEquity": _bal(350),
            }
        }
        out = spread.build(cf, date(2025, 12, 31), "A1", _RULES)
        res = checks51.identities(_to_by_year(out))
        self.assertEqual(res[0]["status"], "pass")
        self.assertEqual(res[0]["residual"], Decimal(0))

    def test_partners_capital_and_liabilities_bridge(self):
        cf = {
            "us-gaap": {
                "Assets": _bal(2000),
                "LiabilitiesAndPartnersCapital": _bal(2000),
                "PartnersCapital": _bal(700),
                "MinorityInterest": _bal(100),
            }
        }
        out = spread.build(cf, date(2025, 12, 31), "A1", _RULES)
        by_year = _to_by_year(out)
        self.assertEqual(by_year["2025"]["total_liabilities"]["value"], 1200)
        res = checks51.identities(by_year)
        self.assertEqual(res[0]["status"], "pass")

    def test_assets_equals_l_plus_e_warns_not_unverifiable_and_control_fails(self):
        # Assets == LiabilitiesAndStockholdersEquity, unmapped mezzanine line of 50 -> warn (passes identity_pass)
        facts = {
            "2025": {
                "total_assets": {"value": 1000, "unit": "USD"},
                "liabilities_and_equity": {"value": 1000, "unit": "USD"},
                "total_liabilities": {"value": 600, "unit": "USD"},
                "total_equity": {"value": 350, "unit": "USD"},
            }
        }
        res = checks51.identities(facts)
        self.assertEqual(res[0]["status"], "warn")
        self.assertTrue(skill_test.identity_pass(res))

        # Control: Assets != LiabilitiesAndStockholdersEquity -> STILL unverifiable (fails identity_pass)
        facts_bad = {
            "2025": {
                "total_assets": {"value": 1000, "unit": "USD"},
                "liabilities_and_equity": {"value": 950, "unit": "USD"},
                "total_liabilities": {"value": 600, "unit": "USD"},
                "total_equity": {"value": 350, "unit": "USD"},
            }
        }
        res_bad = checks51.identities(facts_bad)
        self.assertEqual(res_bad[0]["status"], "unverifiable")
        self.assertFalse(skill_test.identity_pass(res_bad))

    def test_discontinued_phaseout_and_continuing_tax_close_income(self):
        cf = {
            "us-gaap": {
                "Assets": _bal(1000),
                "Liabilities": _bal(600),
                "StockholdersEquity": _bal(400),
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": _flow(200),
                "IncomeTaxExpenseBenefitContinuingOperations": _flow(40),
                "DiscontinuedOperationIncomeLossFromDiscontinuedOperationDuringPhaseOutPeriodNetOfTax": _flow(-30),
                "ProfitLoss": _flow(130),
            }
        }
        out = spread.build(cf, date(2025, 12, 31), "A1", _RULES)
        res = {r["check"]: r for r in checks51.identities(_to_by_year(out))}
        self.assertEqual(res["income"]["status"], "pass")
        self.assertEqual(res["income"]["residual"], Decimal(0))

    def test_continuing_ops_bridge_warns_and_control_fails(self):
        facts = {
            "2025": {
                "total_assets": {"value": 1000, "unit": "USD"},
                "total_liabilities": {"value": 600, "unit": "USD"},
                "total_equity": {"value": 400, "unit": "USD"},
                "pretax_income": {"value": 200, "unit": "USD"},
                "income_tax": {"value": 50, "unit": "USD"},
                "continuing_ops": {"value": 150, "unit": "USD"},
                "net_income": {"value": 120, "unit": "USD"},
            }
        }
        res = {r["check"]: r for r in checks51.identities(facts)}
        self.assertEqual(res["income"]["status"], "warn")
        self.assertTrue(skill_test.identity_pass(list(res.values())))

        # Control: pretax - tax != continuing_ops -> STILL unverifiable
        facts_bad = {
            "2025": {
                **facts["2025"],
                "continuing_ops": {"value": 180, "unit": "USD"},
            }
        }
        res_bad = {r["check"]: r for r in checks51.identities(facts_bad)}
        self.assertEqual(res_bad["income"]["status"], "unverifiable")
        self.assertFalse(skill_test.identity_pass(list(res_bad.values())))

    def test_equity_method_fallback_and_control(self):
        facts = {
            "2025": {
                "total_assets": {"value": 1000, "unit": "USD"},
                "total_liabilities": {"value": 600, "unit": "USD"},
                "total_equity": {"value": 400, "unit": "USD"},
                "pretax_income": {
                    "value": 100,
                    "unit": "USD",
                    "tag": "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                },
                "income_tax": {"value": 20, "unit": "USD"},
                "equity_method_income": {"value": 15, "unit": "USD"},
                "net_income": {"value": 95, "unit": "USD"},
            }
        }
        res = {r["check"]: r for r in checks51.identities(facts)}
        self.assertEqual(res["income"]["status"], "pass")

        # Control: altered net_income does not close -> unverifiable
        facts_bad = {"2025": {**facts["2025"], "net_income": {"value": 60, "unit": "USD"}}}
        res_bad = {r["check"]: r for r in checks51.identities(facts_bad)}
        self.assertEqual(res_bad["income"]["status"], "unverifiable")


if __name__ == "__main__":
    unittest.main()
