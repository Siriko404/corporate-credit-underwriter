"""G106 (Item 6 IDENTITY): mezzanine equity and discontinued operations close accounting identities; real mismatch still fails."""
import sys
import unittest
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import checks51  # noqa: E402


class IdentityMezzanineTest(unittest.TestCase):
    def test_mezzanine_equity_closes_balance_identity(self):
        facts = {
            "2025": {
                "total_assets": {"value": 1000000, "unit": "USD"},
                "total_liabilities": {"value": 500000, "unit": "USD"},
                "mezzanine_equity": {"value": 150000, "unit": "USD"},
                "total_equity": {"value": 350000, "unit": "USD"},
            }
        }
        res = checks51.identities(facts)
        self.assertEqual(res[0]["status"], "pass")
        self.assertEqual(res[0]["residual"], Decimal(0))

    def test_discontinued_operations_closes_income_identity(self):
        facts = {
            "2024": {
                "total_assets": {"value": 1000000, "unit": "USD"},
                "total_liabilities": {"value": 600000, "unit": "USD"},
                "total_equity": {"value": 400000, "unit": "USD"},
                "pretax_income": {"value": -39970000, "unit": "USD"},
                "income_tax": {"value": 29000, "unit": "USD"},
                "discontinued_operations": {"value": -36987000, "unit": "USD"},
                "net_income": {"value": -76986000, "unit": "USD"},
            }
        }
        res = {r["check"]: r for r in checks51.identities(facts)}
        self.assertEqual(res["income"]["status"], "pass")
        self.assertEqual(res["income"]["residual"], Decimal(0))

    def test_real_balance_mismatch_still_fails(self):
        facts = {
            "2025": {
                "total_assets": {"value": 1000000, "unit": "USD"},
                "total_liabilities": {"value": 500000, "unit": "USD"},
                "mezzanine_equity": {"value": 150000, "unit": "USD"},
                "total_equity": {"value": 250000, "unit": "USD"},
            }
        }
        res = checks51.identities(facts)
        self.assertEqual(res[0]["status"], "unverifiable")
        self.assertEqual(res[0]["residual"], Decimal(100000))

    def test_nci_income_closes_net_income_loss_identity(self):
        facts = {
            "2025": {
                "total_assets": {"value": 1000000, "unit": "USD"},
                "total_liabilities": {"value": 600000, "unit": "USD"},
                "total_equity": {"value": 400000, "unit": "USD"},
                "pretax_income": {"value": 200000, "unit": "USD"},
                "income_tax": {"value": 50000, "unit": "USD"},
                "noncontrolling_interest": {
                    "value": 20000,
                    "unit": "USD",
                    "tag": "NetIncomeLossAttributableToNoncontrollingInterest",
                },
                "net_income": {
                    "value": 130000,
                    "unit": "USD",
                    "tag": "NetIncomeLoss",
                },
            }
        }
        res = {r["check"]: r for r in checks51.identities(facts)}
        self.assertEqual(res["income"]["status"], "pass")
        self.assertEqual(res["income"]["residual"], Decimal(0))


if __name__ == "__main__":
    unittest.main()
