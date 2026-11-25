import json
import sys
import tempfile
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
        self.assertEqual(
            led.entries, [(marker, "1,879.2", Decimal("1879.25"), "num", 1)]
        )

    def test_usd_m_raw_usd(self):
        led = ledger.Ledger()
        marker = "[x:revenue:2025-12-31]"
        self.assertEqual(
            led.fig(Decimal("1879300000"), 1, marker, "usd_m"),
            "1,879.3 " + marker,
        )
        self.assertEqual(
            led.fig(Decimal("1879300000"), 2, marker, "usd_m"),
            "1,879.30 " + marker,
        )

    def test_pct_bps(self):
        led = ledger.Ledger()
        self.assertEqual(
            led.fig(Decimal("0.0646375"), 2, "[f:req_rate]", "pct"),
            "6.46% [f:req_rate]",
        )
        self.assertEqual(
            led.fig(Decimal("0.0175"), 0, "[R3]", "bps"), "175 bps [R3]"
        )

    def test_ledger_entries_tuple(self):
        led = ledger.Ledger()
        led.fig(Decimal("0.0646375"), 2, "[f:req_rate]", "pct")
        self.assertEqual(
            led.entries[0],
            ("[f:req_rate]", "6.46%", Decimal("0.0646375"), "pct", 2),
        )
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "ledger.json"
            led.dump(path)
            data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(
            data, [["[f:req_rate]", "6.46%", "0.0646375", "pct", 2]]
        )


if __name__ == "__main__":
    unittest.main()
