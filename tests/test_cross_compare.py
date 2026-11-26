"""G107 (Item 7 CROSS-COMPARE): numeric level compare, multi-covenant quotes, and real disagreement control."""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
for _p in (str(_ROOT), _TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import check  # noqa: E402
from tests.acceptance import skill_test  # noqa: E402


class CrossCompareTest(unittest.TestCase):
    def test_numeric_level_equivalence_and_prefix_normalization(self):
        kept = [
            {"kind": "covenant", "name": "Fixed charge coverage ratio", "level": 1.0, "filing": "latest"},
            {"kind": "covenant", "name": "Senior funded indebtedness to EBITDA", "level": 2.5, "filing": "latest"},
        ]
        cross = [
            {"kind": "covenant", "name": "Fixed charge coverage ratio", "level": 1, "filing": "latest"},
            {"kind": "covenant", "name": "Ratio of senior funded indebtedness to EBITDA", "level": 2.50, "filing": "latest"},
        ]
        res = skill_test.cross_compare(kept, cross)
        self.assertTrue(res["pass"], res)

    def test_real_disagreement_still_fails(self):
        kept = [{"kind": "covenant", "name": "Leverage Ratio", "level": 3.75, "filing": "latest"}]
        cross = [{"kind": "covenant", "name": "Leverage Ratio", "level": 4.25, "filing": "latest"}]
        res = skill_test.cross_compare(kept, cross)
        self.assertFalse(res["pass"])

    def test_check_accepts_not_more_than_and_multi_covenant_quotes(self):
        q_multi = (
            "The facility requires us not to permit (i) the Leverage Ratio to exceed 3.75 to 1.00 "
            "and (ii) the Interest Coverage Ratio to be less than 3.00 to 1.00."
        )
        r_max = {"kind": "covenant", "name": "Leverage Ratio", "type": "maximum", "level": 3.75}
        r_min = {"kind": "covenant", "name": "Interest Coverage Ratio", "type": "minimum", "level": 3.0}
        self.assertEqual(check._direction_for_row(r_max, q_multi), "maximum")
        self.assertEqual(check._direction_for_row(r_min, q_multi), "minimum")

        q_nmt = "Maintain a ratio of senior funded indebtedness to EBITDA of not more than 2.50 to 1.00."
        self.assertEqual(check._direction_for_row({"name": "Senior debt to EBITDA", "level": 2.5}, q_nmt), "maximum")

        q_impl = "The Company agreed to maintain a Consolidated Total Net Leverage Ratio of 5.00x."
        self.assertEqual(check._direction_for_row({"name": "Consolidated Total Net Leverage Ratio", "level": 5.0}, q_impl), "maximum")


if __name__ == "__main__":
    unittest.main()
