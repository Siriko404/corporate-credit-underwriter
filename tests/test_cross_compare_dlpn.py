"""G406 (Items 10b DLPN cross_compare & 10c level-less covenants)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.acceptance import skill_test  # noqa: E402

QUOTE_P14 = (
    "The BankUnited Credit Facility contains financial covenants tested semi-annually, "
    "starting on June 30, 2024, on a trailing twelve-month basis, including a minimum "
    "debt service coverage ratio of 1.25x, a maximum funded debt/EBITDA ratio of 3.00x, "
    "and a minimum deposit balance of $2,000,000."
)
QUOTE_P12 = (
    "The BankUnited Credit Facility contains financial covenants tested semi-annually, "
    "on June 30th and December 31st, on a trailing twelve-month basis, requiring a "
    "minimum debt service coverage ratio of 1.25x, maximum funded debt/EBITDA of 3.00x, "
    "and minimum deposit balance of $2,000,000."
)
OTHER_QUOTE = "An unrelated term loan requires minimum unrestricted cash of $2,000,000."


class CrossCompareDlpnTest(unittest.TestCase):
    def _kept_dlpn(self):
        return [
            {"kind": "covenant", "name": "debt service coverage ratio", "type": "minimum",
             "level": 1.25, "filing": "latest", "quote": QUOTE_P14},
            {"kind": "covenant", "name": "funded debt/EBITDA ratio", "type": "maximum",
             "level": 3.0, "filing": "latest", "quote": QUOTE_P14},
            {"kind": "covenant", "name": "liquidity covenant", "type": "minimum",
             "level": 2000000, "filing": "latest", "quote": QUOTE_P14},
        ]

    def _cross_dlpn(self):
        return [
            {"kind": "covenant", "name": "Minimum debt service coverage ratio", "type": "minimum",
             "level": 1.25, "filing": "latest", "quote": QUOTE_P12},
            {"kind": "covenant", "name": "Maximum funded debt/EBITDA ratio", "type": "maximum",
             "level": 3.0, "filing": "latest", "quote": QUOTE_P12},
            {"kind": "covenant", "name": "Minimum deposit balance", "type": "minimum",
             "level": 2000000, "filing": "latest", "quote": QUOTE_P12},
            {"kind": "covenant", "name": "Minimum debt service coverage ratio", "type": "minimum",
             "level": 1.25, "filing": "latest", "quote": QUOTE_P14},
            {"kind": "covenant", "name": "Maximum funded debt/EBITDA ratio", "type": "maximum",
             "level": 3.0, "filing": "latest", "quote": QUOTE_P14},
            {"kind": "covenant", "name": "Minimum deposit balance", "type": "minimum",
             "level": 2000000, "filing": "latest", "quote": QUOTE_P14},
        ]

    def test_dlpn_direction_words_renamed_and_duplicates_pass(self):
        res = skill_test.cross_compare(self._kept_dlpn(), self._cross_dlpn())
        self.assertTrue(res["pass"], res)
        self.assertEqual(res["missing"], [])
        self.assertEqual(res["extra"], [])
        self.assertEqual(len(res["duplicate_cross"]), 3)

    def test_renamed_different_quote_still_fails(self):
        kept = [
            {"kind": "covenant", "name": "liquidity covenant", "type": "minimum",
             "level": 2000000, "filing": "latest", "quote": QUOTE_P14},
        ]
        cross = [
            {"kind": "covenant", "name": "Minimum deposit balance", "type": "minimum",
             "level": 2000000, "filing": "latest", "quote": OTHER_QUOTE},
        ]
        res = skill_test.cross_compare(kept, cross)
        self.assertFalse(res["pass"])
        self.assertTrue(res["missing"])
        self.assertTrue(res["extra"])

    def test_different_level_still_fails(self):
        kept = [
            {"kind": "covenant", "name": "debt service coverage ratio", "type": "minimum",
             "level": 1.25, "filing": "latest", "quote": QUOTE_P14},
        ]
        cross = [
            {"kind": "covenant", "name": "Minimum debt service coverage ratio", "type": "minimum",
             "level": 1.50, "filing": "latest", "quote": QUOTE_P14},
        ]
        res = skill_test.cross_compare(kept, cross)
        self.assertFalse(res["pass"])

    def test_renamed_different_type_still_fails(self):
        kept = [
            {"kind": "covenant", "name": "liquidity covenant", "type": "minimum",
             "level": 2000000, "filing": "latest", "quote": QUOTE_P14},
        ]
        cross = [
            {"kind": "covenant", "name": "Maximum deposit balance", "type": "maximum",
             "level": 2000000, "filing": "latest", "quote": QUOTE_P14},
        ]
        res = skill_test.cross_compare(kept, cross)
        self.assertFalse(res["pass"])

    def test_level_less_kept_covenants_reported_as_uncompared(self):
        kept = [
            {"kind": "covenant", "name": "Maximum senior secured net leverage ratio",
             "type": "maximum", "level": None, "filing": "latest",
             "quote": "Must comply with a maximum senior secured net leverage ratio."},
        ]
        res = skill_test.cross_compare(kept, [])
        self.assertTrue(res["pass"])
        self.assertEqual(len(res["uncompared_kept"]), 1)
        self.assertEqual(res["uncompared_kept"][0]["name"], "Maximum senior secured net leverage ratio")
        self.assertIn("no numeric level", res["uncompared_kept"][0]["reason"])


if __name__ == "__main__":
    unittest.main()
