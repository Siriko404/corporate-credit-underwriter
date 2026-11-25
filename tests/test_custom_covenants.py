import sys
import unittest
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import verdict  # noqa: E402


def cov(**kw):
    row = {
        "name": "covenant",
        "kind": "covenant",
        "type": "maximum",
        "level": "4.75",
        "reported": "3.30",
    }
    row.update(kw)
    return row


class CustomCountTest(unittest.TestCase):
    def test_custom_counts(self):
        one = verdict.decide([cov(name="one")])
        self.assertNotEqual(one["outcome"], "incomplete (no recommendation)")
        self.assertEqual(len(one["tested"]), 1)

        three = verdict.decide([
            cov(name="one"), cov(name="two"), cov(name="three"),
        ])
        self.assertNotEqual(three["outcome"], "incomplete (no recommendation)")
        self.assertEqual(len(three["tested"]), 3)

        none = verdict.decide([])
        self.assertEqual(none["outcome"], "incomplete (no recommendation)")
        self.assertEqual(none["rule_line"], 4)
        self.assertIsNone(none["binding"])


class SpringingTest(unittest.TestCase):
    def test_springing_matrix(self):
        cases = [
            (True, "yes", True),
            (True, "no", False),
            (True, "unknown", True),
            (False, "yes", True),
            (False, "no", True),
            (False, "unknown", True),
        ]
        for springing, trigger, tested in cases:
            with self.subTest(springing=springing, trigger=trigger):
                row = cov(name="spring", springing=springing, trigger=trigger)
                got = verdict.decide([row])
                names = [item["name"] for item in got["tested"]]
                self.assertEqual("spring" in names, tested)
                untested = [item["name"] for item in got["not_tested"]]
                self.assertEqual("spring" in untested, not tested)

        untriggered = [
            cov(name="a", springing=True, trigger="no"),
            cov(name="b", springing=True, trigger="no"),
        ]
        got_all = verdict.decide(untriggered)
        self.assertEqual(got_all["outcome"], "incomplete (no recommendation)")
        self.assertEqual(got_all["rule_line"], 4)
        self.assertIsNone(got_all["binding"])


if __name__ == "__main__":
    unittest.main()
