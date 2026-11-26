"""L501: a named set-aside covenant excuses only itself, not another covenant quoted in the same sentence."""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.acceptance import skill_test  # noqa: E402

Q = ("The Credit Agreement requires us to maintain a maximum total leverage ratio of 3.50 to 1.00 "
     "and a minimum interest coverage ratio of 3.00 to 1.00.")
KEPT = [{"kind": "covenant", "name": "Fixed charge coverage ratio", "level": 1.25, "filing": "latest"}]
SET_ASIDE = [{"kind": "covenant", "passage_id": "P4", "name": "Total leverage ratio", "level": 3.5,
              "quote": Q, "reason": "level does not match quote wording"}]


class CrossSetAsideOtherCovenantTest(unittest.TestCase):
    def test_other_covenant_in_same_quote_is_extra(self):
        cross = KEPT + [{"kind": "covenant", "passage_id": "P4", "name": "Interest coverage ratio",
                         "level": 3.0, "quote": Q, "filing": "latest"}]
        res = skill_test.cross_compare(KEPT, cross, set_aside=SET_ASIDE)
        self.assertFalse(res["pass"], res)
        self.assertEqual(res["set_aside_matches"], [])
        self.assertEqual(len(res["extra"]), 1)

    def test_set_aside_covenant_itself_is_excused(self):
        cross = KEPT + [{"kind": "covenant", "passage_id": "P4", "name": "Total leverage ratio",
                         "level": 3.5, "quote": Q, "filing": "latest"}]
        res = skill_test.cross_compare(KEPT, cross, set_aside=SET_ASIDE)
        self.assertTrue(res["pass"], res)
        self.assertEqual(len(res["set_aside_matches"]), 1)

    def test_same_name_other_level_same_quote_is_excused(self):
        cross = KEPT + [{"kind": "covenant", "passage_id": "P4", "name": "Total leverage ratio",
                         "level": 3.0, "quote": Q, "filing": "latest"}]
        res = skill_test.cross_compare(KEPT, cross, set_aside=SET_ASIDE)
        self.assertTrue(res["pass"], res)
        self.assertEqual(len(res["set_aside_matches"]), 1)


if __name__ == "__main__":
    unittest.main()
