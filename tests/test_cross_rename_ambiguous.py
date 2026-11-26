"""L603: a renamed cross covenant matches a kept one by level, direction and quote only when the quote holds that level once."""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
for _p in (str(_ROOT), _TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tests.acceptance import skill_test  # noqa: E402

Q2 = ("The Company must maintain a minimum fixed charge coverage ratio of 1.25 to 1.00 "
      "and a minimum interest coverage ratio of 1.25 to 1.00.")
Q1 = "The Company must maintain a minimum fixed charge coverage ratio of 1.25 to 1.00 at each quarter end."


def _cov(name, quote):
    return {"kind": "covenant", "name": name, "type": "minimum", "level": 1.25,
            "filing": "latest", "quote": quote}


class CrossRenameAmbiguousTest(unittest.TestCase):
    def test_other_covenant_same_level_same_sentence_is_not_a_rename(self):
        res = skill_test.cross_compare([_cov("fixed charge coverage ratio", Q2)],
                                       [_cov("interest coverage ratio", Q2)])
        self.assertFalse(res["pass"])
        self.assertEqual(res["missing"], [("fixed charge coverage ratio", "1.25")])
        self.assertEqual(res["extra"], [("interest coverage ratio", "1.25")])

    def test_rename_with_level_once_in_quote_still_matches(self):
        res = skill_test.cross_compare([_cov("fixed charge coverage ratio", Q1)],
                                       [_cov("FCCR covenant", Q1)])
        self.assertTrue(res["pass"])


if __name__ == "__main__":
    unittest.main()
