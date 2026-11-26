"""G104 (Item 4 DOWNSIDE-NEG): negative base breach flags agree with 0% state; debt_total fallback computes leverage."""
import sys
import unittest
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import downside  # noqa: E402


class DownsideNegTest(unittest.TestCase):
    def test_negative_minimum_coverage_flags_breach_in_all_cells(self):
        cov = {
            "kind": "covenant", "name": "Fixed charge coverage ratio",
            "type": "minimum", "level": "1.15", "reported": "-4.60",
            "basis": "earnings", "unit": "ratio",
        }
        row = downside.table([cov], {})[0]
        self.assertEqual(row["label"], "in breach at 0%")
        self.assertEqual(row["breach"], {"-10%": True, "-20%": True, "-30%": True})

    def test_negative_maximum_leverage_flags_breach_in_all_cells(self):
        cov = {
            "kind": "covenant", "name": "Debt/EBITDA",
            "type": "maximum", "level": "3.00", "reported": "-2.00",
            "basis": "earnings", "unit": "ratio",
        }
        row = downside.table([cov], {})[0]
        self.assertEqual(row["label"], "in breach at 0%")
        self.assertEqual(row["breach"], {"-10%": True, "-20%": True, "-30%": True})

    def test_leverage_uses_debt_total_and_ebitda_when_ratio_missing(self):
        kept = [
            {
                "kind": "covenant", "name": "Funded debt/EBITDA ratio",
                "type": "maximum", "level": "3.00", "reported": None,
                "basis": "earnings", "unit": "ratio",
            },
            {
                "kind": "debt_total", "total_debt": "24000000", "unit": "dollars",
            },
        ]
        row = downside.table(kept, {"ebitda": Decimal("2400000")})[0]
        self.assertEqual(row["falls"], {"-10%": "11.11x", "-20%": "12.50x", "-30%": "14.29x"})
        self.assertEqual(row["breach"], {"-10%": True, "-20%": True, "-30%": True})
        self.assertEqual(row["label"], "in breach at 0%")


if __name__ == "__main__":
    unittest.main()
