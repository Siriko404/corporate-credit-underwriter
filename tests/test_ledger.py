import sys
import unittest
from decimal import Decimal
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import ledger


class LedgerTest(unittest.TestCase):
    def test_ledger_format(self):
        led = ledger.Ledger()
        marker = "[x:revenue:2025-12-31]"
        self.assertEqual(led.fig(Decimal("1879.25"), 1, marker), f"1,879.2 {marker}")
        self.assertEqual(led.entries, [(marker, "1,879.2")])


if __name__ == "__main__":
    unittest.main()
