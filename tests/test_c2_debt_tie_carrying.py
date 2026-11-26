import sys
import unittest
from decimal import Decimal
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import checks51


class C2DebtTieCarryingTest(unittest.TestCase):
    def test_net_carrying_total_debt_not_double_discounted(self):
        facts = {
            "2026": {
                "debt_current": {"value": 605000, "unit": "USD"},
                "debt_noncurrent": {"value": 2430000, "unit": "USD"},
            }
        }
        kept = [{
            "kind": "debt_total",
            "total_debt": Decimal("3035"),
            "principal_total": Decimal("3027"),
            "current_portion": Decimal("605"),
            "discount": Decimal("101"),
            "issuance_costs": None,
            "unit": "thousands",
        }]
        res = [c for c in checks51.debt_tie(facts, kept) if c["check"] == "carrying"][0]
        self.assertEqual(res["status"], "pass")
        self.assertEqual(res["variance"], Decimal(0))

    def test_altered_net_carrying_still_fails(self):
        facts = {
            "2026": {
                "debt_current": {"value": 605000, "unit": "USD"},
                "debt_noncurrent": {"value": 2430000, "unit": "USD"},
            }
        }
        kept = [{
            "kind": "debt_total",
            "total_debt": Decimal("3150"),
            "principal_total": Decimal("3027"),
            "discount": Decimal("101"),
            "issuance_costs": None,
            "unit": "thousands",
        }]
        res = [c for c in checks51.debt_tie(facts, kept) if c["check"] == "carrying"][0]
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(res["variance"], Decimal("115000"))


if __name__ == "__main__":
    unittest.main()
