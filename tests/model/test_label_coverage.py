import json
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import numpy  # noqa: F401
except ImportError:
    raise unittest.SkipTest("model deps absent")

_HERE = Path(__file__).resolve()
_SRC = str(_HERE.parents[2] / "src")
_TESTS = str(_HERE.parents[0])
for _p in (_SRC, _TESTS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from crmodel import split
from synth import panel as m1_panel
from synth_split import make_panel

AGENCY = "S&P"
SPLIT_YEAR = 2018


class CoverageTest(unittest.TestCase):
    def test_floors_met(self):
        rows = make_panel(AGENCY, 600, 6, 120, 250, ncats=7,
                          split_year=SPLIT_YEAR)
        cov = split.coverage(rows, SPLIT_YEAR)[AGENCY]
        self.assertTrue(cov["ok"])
        self.assertEqual(cov["train_n"], 600)
        self.assertEqual(cov["train_years"], 6)
        self.assertEqual(cov["train_firms"], 120)
        self.assertEqual(cov["test_n"], 250)
        self.assertEqual(cov["cats_train"], 7)
        self.assertEqual(cov["cats_test"], 7)

    def test_floors(self):
        rows = make_panel(AGENCY, 50, 2, 10, 30, ncats=4,
                          split_year=SPLIT_YEAR)
        cov = split.coverage(rows, SPLIT_YEAR)[AGENCY]
        self.assertFalse(cov["ok"])
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "below_floor.json"
            split.owner_report({AGENCY: cov}, path)
            report = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(report, {AGENCY: cov})
        self.assertIn(AGENCY, report)
        self.assertEqual(report[AGENCY]["train_n"], cov["train_n"])
        self.assertFalse(report[AGENCY]["ok"])

        isolated = make_panel(AGENCY, 400, 6, 120, 250, ncats=7,
                              split_year=SPLIT_YEAR)
        self.assertFalse(split.coverage(isolated, SPLIT_YEAR)[AGENCY]["ok"])

    def test_four_categories_fail(self):
        few_train = make_panel(AGENCY, 600, 6, 120, 250, ncats=4,
                               test_ncats=7, split_year=SPLIT_YEAR)
        cov = split.coverage(few_train, SPLIT_YEAR)[AGENCY]
        self.assertEqual(cov["cats_train"], 4)
        self.assertEqual(cov["cats_test"], 7)
        self.assertFalse(cov["ok"])

        few_test = make_panel(AGENCY, 600, 6, 120, 250, ncats=7,
                              test_ncats=4, split_year=SPLIT_YEAR)
        cov = split.coverage(few_test, SPLIT_YEAR)[AGENCY]
        self.assertEqual(cov["cats_train"], 7)
        self.assertEqual(cov["cats_test"], 4)
        self.assertFalse(cov["ok"])

    def test_m1_rows(self):
        cov = split.coverage(m1_panel(120, 11, 0), 2020)["S&P"]
        self.assertTrue(cov["ok"])
        self.assertEqual(cov["train_n"], 720)
        self.assertEqual(cov["train_years"], 6)
        self.assertEqual(cov["train_firms"], 120)

    def test_duplicates_do_not_inflate_counts(self):
        rows = make_panel(AGENCY, 400, 6, 120, 250, split_year=SPLIT_YEAR)
        doubled = [dict(r) for r in rows for _ in range(2)]
        cov = split.coverage(doubled, SPLIT_YEAR)[AGENCY]
        self.assertEqual(cov["train_n"], 400)
        self.assertEqual(cov["test_n"], 250)
        self.assertFalse(cov["ok"])

    def test_temporal_strict(self):
        rows = make_panel(AGENCY, 600, 6, 120, 250, split_year=SPLIT_YEAR)
        train, test = split.temporal(rows, SPLIT_YEAR)
        self.assertEqual(len(train), 600)
        self.assertEqual(len(test), 250)
        self.assertLess(max(r["filed"] for r in train),
                        min(r["filed"] for r in test))
        broken = [dict(r) for r in rows]
        broken[-1]["filed"] = min(r["filed"] for r in train)
        with self.assertRaises(AssertionError):
            split.temporal(broken, SPLIT_YEAR)


if __name__ == "__main__":
    unittest.main()
