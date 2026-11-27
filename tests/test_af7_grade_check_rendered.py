"""A final AF7: model_grade_check compares the recomputed lines as the review prints them (data markers rendered as
[model grade]); a wrong grade still fails."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for p in (str(_ROOT), str(_ROOT / "skills" / "credit-review" / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

from tests.acceptance import skill_test  # noqa: E402
from tests.test_af2_model_grade_check import _boundary, _run  # noqa: E402

RAW = ("Model grades: S&P predicted AA- as of FY2024 (licensed market data ends 2024-12-30) "
       "(notch 4, category AAA-AA) [data:model_grades.json#S&P.notch]")
SHOWN = ("Model grades: S&P predicted AA- as of FY2024 (licensed market data ends 2024-12-30) "
         "(notch 4, category AAA-AA) [model grade]")
NOPRICE_SHOWN = ("Model grades: not computed for FY end 2025-12-31 "
                 "(no licensed market data for any fiscal year to 2024) [model grade]")


class RenderedCompareTest(unittest.TestCase):
    def test_rendered_grade_line_passes(self):
        payload = {"state": "graded", "reason": "", "lines": [RAW],
                   "grades": [{"agency": "S&P", "notch": 4, "grade": "AA-", "category": "AAA-AA"}]}
        with tempfile.TemporaryDirectory() as tmp:
            r = skill_test.model_grade_check(_run(Path(tmp) / "p", SHOWN), "TST", env=_boundary(tmp, payload))
            self.assertTrue(r["pass"], r)

    def test_rendered_no_price_line_passes(self):
        payload = {"state": "no price", "grades": [], "date": "2025-12-31", "lines": [],
                   "reason": "no licensed market data for any fiscal year to 2024"}
        with tempfile.TemporaryDirectory() as tmp:
            r = skill_test.model_grade_check(_run(Path(tmp) / "p", NOPRICE_SHOWN), "TST", env=_boundary(tmp, payload))
            self.assertTrue(r["pass"], r)

    def test_wrong_grade_still_fails(self):
        payload = {"state": "graded", "reason": "", "lines": [RAW.replace("AA-", "A+")],
                   "grades": [{"agency": "S&P", "notch": 5, "grade": "A+", "category": "A"}]}
        with tempfile.TemporaryDirectory() as tmp:
            r = skill_test.model_grade_check(_run(Path(tmp) / "p", SHOWN), "TST", env=_boundary(tmp, payload))
            self.assertFalse(r["pass"], r)


if __name__ == "__main__":
    unittest.main()
