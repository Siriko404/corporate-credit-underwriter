import unittest

from tests import _pipe

_TOOLS = str(_pipe._ROOT / "skills" / "credit-review" / "tools")
import sys
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

from tests import _evidence


def _without_covenants(pipe):
    return [row for row in pipe.read_json_rows_fixture() if row["kind"] != "covenant"]


class NoCovenantsTest(unittest.TestCase):
    def setUp(self):
        self.pipe = _pipe.Pipeline()

    def tearDown(self):
        self.pipe.close()

    def test_no_covenants(self):
        rows = _without_covenants(self.pipe)
        code, out, err = self.pipe.full(rows={"rows": rows})
        self.assertEqual(code, 0, (out, err))
        review = (self.pipe.run / "review_KOP.md").read_text(encoding="utf-8")
        self.assertIn("incomplete (no recommendation)", review)
        downside = review.split("| Covenant | -10% | -20% | -30% | Note |", 1)[1]
        self.assertIn("no limit to compare", downside.split("## 4.", 1)[0])
        self.assertEqual(len(self.pipe.read_json("checked.json")["kept"]), len(rows))
        _evidence.write("oos03_no_covenants.json", {"exit_code": code, "rows": len(rows)})

    def test_going_concern_control(self):
        rows = _without_covenants(self.pipe)
        rows.append({
            "passage_id": "P1", "kind": "event",
            "quote": "Our ability to meet those tests can be affected by events beyond our control",
            "event_type": "going_concern",
        })
        code, out, err = self.pipe.full(rows={"rows": rows})
        self.assertEqual(code, 0, (out, err))
        lines = out.splitlines()
        self.assertEqual(lines[0], "verdict: exit or refer to workout (rule line 1)")
        review = (self.pipe.run / "review_KOP.md").read_text(encoding="utf-8")
        self.assertIn("verdict: exit or refer to workout (rule line 1)", review.splitlines())


if __name__ == "__main__":
    unittest.main()
