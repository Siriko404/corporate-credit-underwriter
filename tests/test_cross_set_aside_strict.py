"""L403: a cross covenant is excused by a CHECK set-aside only when it is the same covenant, not merely the same passage."""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.acceptance import skill_test  # noqa: E402

KEPT = [{"kind": "covenant", "name": "Senior debt to EBITDA", "level": 2.5, "filing": "latest"}]
SET_ASIDE = [{"kind": "covenant", "passage_id": "P10",
              "quote": "maintain a fixed charge coverage ratio of not less than 1.2 to 1.0",
              "reason": "covenant type does not match quote wording"}]


class CrossSetAsideStrictTest(unittest.TestCase):
    def test_other_covenant_in_same_passage_is_still_extra(self):
        cross = KEPT + [{"kind": "covenant", "passage_id": "P10", "name": "Total net leverage ratio",
                         "level": 4.0, "quote": "a total net leverage ratio not to exceed 4.00 to 1.00",
                         "filing": "latest"}]
        res = skill_test.cross_compare(KEPT, cross, set_aside=SET_ASIDE)
        self.assertFalse(res["pass"], res)
        self.assertEqual(res["set_aside_matches"], [])
        self.assertEqual(len(res["extra"]), 1)

    def test_same_covenant_by_quote_is_excused(self):
        cross = KEPT + [{"kind": "covenant", "passage_id": "P10", "name": "Fixed charge coverage ratio",
                         "level": 1.2, "quote": SET_ASIDE[0]["quote"], "filing": "latest"}]
        res = skill_test.cross_compare(KEPT, cross, set_aside=SET_ASIDE)
        self.assertTrue(res["pass"], res)


if __name__ == "__main__":
    unittest.main()
