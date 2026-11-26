import json
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import checks51
import spread

_RULES = json.loads((_ROOT / "skills" / "credit-review" / "data" / "tag_rules.json").read_text())


class C1IdentitiesFixTest(unittest.TestCase):
    def test_bridge_liabilities_excludes_flow_nci_and_subtracts_mezzanine(self):
        cf = {
            "us-gaap": {
                "Assets": {"units": {"USD": [
                    {"end": "2025-12-31", "val": 1000, "form": "10-K", "filed": "2026-02-20", "accn": "A1"}
                ]}},
                "LiabilitiesAndStockholdersEquity": {"units": {"USD": [
                    {"end": "2025-12-31", "val": 1000, "form": "10-K", "filed": "2026-02-20", "accn": "A1"}
                ]}},
                "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest": {"units": {"USD": [
                    {"end": "2025-12-31", "val": 300, "form": "10-K", "filed": "2026-02-20", "accn": "A1"}
                ]}},
                "RedeemableNoncontrollingInterestEquityCarryingAmount": {"units": {"USD": [
                    {"end": "2025-12-31", "val": 50, "form": "10-K", "filed": "2026-02-20", "accn": "A1"}
                ]}},
                "NetIncomeLossAttributableToNoncontrollingInterest": {"units": {"USD": [
                    {"start": "2025-01-01", "end": "2025-12-31", "val": 20, "form": "10-K", "filed": "2026-02-20", "accn": "A1"}
                ]}},
            }
        }
        out = spread.build(cf, date(2025, 12, 31), "A1", _RULES)
        by_line = {r["line"]: r["value"] for r in out["rows"] if r["period_end"] == "2025-12-31"}
        self.assertEqual(by_line["total_liabilities"], 650)

    def test_temporary_equity_excluding_apic_mapped(self):
        cf = {
            "us-gaap": {
                "Assets": {"units": {"USD": [
                    {"end": "2025-12-31", "val": 900, "form": "10-K", "filed": "2026-02-20", "accn": "A1"}
                ]}},
                "Liabilities": {"units": {"USD": [
                    {"end": "2025-12-31", "val": 600, "form": "10-K", "filed": "2026-02-20", "accn": "A1"}
                ]}},
                "StockholdersEquity": {"units": {"USD": [
                    {"end": "2025-12-31", "val": 200, "form": "10-K", "filed": "2026-02-20", "accn": "A1"}
                ]}},
                "TemporaryEquityValueExcludingAdditionalPaidInCapital": {"units": {"USD": [
                    {"end": "2025-12-31", "val": 100, "form": "10-K", "filed": "2026-02-20", "accn": "A1"}
                ]}},
            }
        }
        out = spread.build(cf, date(2025, 12, 31), "A1", _RULES)
        by_year = {"2025": {r["line"]: {"value": r["value"], "unit": r["unit"], "tag": r["tag"]}
                            for r in out["rows"] if r["period_end"] == "2025-12-31"}}
        res = checks51.identities(by_year)
        self.assertEqual(res[0]["status"], "pass")
        self.assertEqual(res[0]["residual"], Decimal(0))

    def test_proxy_form_excluded_from_annual_spread(self):
        cf = {
            "us-gaap": {
                "NetIncomeLoss": {"units": {"USD": [
                    {"start": "2025-03-01", "end": "2026-02-28", "val": -12181, "form": "PRE 14A", "filed": "2026-05-27", "accn": "0001"},
                    {"start": "2025-03-01", "end": "2026-02-28", "val": -12299, "form": "10-K", "filed": "2026-05-27", "accn": "0002"},
                ]}}
            }
        }
        out = spread.build(cf, date(2026, 2, 28), "0002", _RULES)
        ni = [r for r in out["rows"] if r["line"] == "net_income" and r["period_end"] == "2026-02-28"]
        self.assertEqual(len(ni), 1)
        self.assertEqual(ni[0]["value"], -12299)

    def test_equity_method_income_closes_pretax_tag_and_control_fails(self):
        tag_before_eq = "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"
        facts = {
            "2025": {
                "total_assets": {"value": 1000, "unit": "USD"},
                "total_liabilities": {"value": 600, "unit": "USD"},
                "total_equity": {"value": 400, "unit": "USD"},
                "pretax_income": {"value": 100, "unit": "USD", "tag": tag_before_eq},
                "income_tax": {"value": 25, "unit": "USD"},
                "equity_method_income": {"value": 15, "unit": "USD"},
                "net_income": {"value": 90, "unit": "USD"},
            }
        }
        inc = [c for c in checks51.identities(facts) if c["check"] == "income"][0]
        self.assertEqual(inc["status"], "pass")
        self.assertEqual(inc["residual"], Decimal(0))

        # Control: altered net_income still fails (not pass)
        facts["2025"]["net_income"]["value"] = 50
        inc_bad = [c for c in checks51.identities(facts) if c["check"] == "income"][0]
        self.assertNotEqual(inc_bad["status"], "pass")
        self.assertEqual(inc_bad["residual"], Decimal(40))


if __name__ == "__main__":
    unittest.main()
