import json
import sys
import unittest

from tests import _pipe

_TOOLS = str(_pipe._ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import common
from tests import _evidence

NO_RATING = "Agency ratings stated in the 10-K: no agency rating stated in the 10-K"
NO_MODEL = "Model grades: not available on this device"


class UnratedFilersTest(unittest.TestCase):
    def setUp(self):
        self.pipe = _pipe.Pipeline()

    def tearDown(self):
        self.pipe.close()

    def test_unrated_filers(self):
        rows = [row for row in self.pipe.read_json_rows_fixture() if row["kind"] != "rating"]
        code, out, err = self.pipe.full(rows={"rows": rows})
        self.assertEqual(code, 0, (out, err))
        review = (self.pipe.run / "review_KOP.md").read_text(encoding="utf-8")
        ratings = review.split("## 6. Ratings & Model Grades", 1)[1].split("## 7.", 1)[0]
        self.assertIn(NO_RATING, ratings)
        self.assertIn(NO_MODEL, ratings)
        self.assertIn("not computed (no grade)", review)
        self.assertTrue((self.pipe.run / "termsheet_KOP.md").is_file())

        rated = json.loads((self.pipe.run / "passages.json").read_text(encoding="utf-8"))
        rated["passages"].append({
            "id": "P999", "text": "S&P rated the issuer BB+.", "filing": "latest",
            "form": "10-K", "accn": "0001315257-26-000012", "filed": "2026-02-26",
            "line_start": 1, "line_end": 1, "category": "financial",
        })
        common.write_json(self.pipe.run / "passages.json", rated)
        self.pipe.refresh_manifest()
        rows.append({
            "passage_id": "P999", "kind": "rating",
            "quote": "S&P rated the issuer BB+.",
            "agency": "S&P", "grade": "BB+", "what_is_rated": "issuer credit rating",
            "date": "2026-01-15",
        })
        common.write_json(self.pipe.run / "rows.json", {"rows": rows})
        self.assertEqual(self.pipe.do_check()[0], 0)
        code, out, err = self.pipe.do_finish()
        self.assertEqual(code, 0, (out, err))
        control = (self.pipe.run / "review_KOP.md").read_text(encoding="utf-8")
        self.assertNotIn(NO_RATING, control)
        self.assertIn("- S&P: BB+ (issuer credit rating, 2026-01-15) [R10]", control)
        _evidence.write("oos04_unrated_filers.json", {
            "unrated_literal_printed": True, "rated_control_literal_absent": True,
        })


if __name__ == "__main__":
    unittest.main()
