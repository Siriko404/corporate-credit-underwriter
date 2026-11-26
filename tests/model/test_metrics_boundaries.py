"""G207 (Item 16 METRICS-TESTS): exact boundary tests for all 5 pass-bar metrics and metrics.py comparisons."""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src"))

from crmodel import gate, metrics  # noqa: E402


def _onehot(notch: int) -> list[float]:
    vec = [0.0] * 21
    vec[notch - 1] = 1.0
    return vec


class MetricsBoundaryTest(unittest.TestCase):
    def test_category_exact_boundaries(self):
        # Every boundary of CATEGORIES = ((1,4), (5,7), (8,10), (11,13), (14,16), (17,19), (20,21))
        expected = {
            1: 0, 4: 0, 5: 1, 7: 1, 8: 2, 10: 2,
            11: 3, 13: 3, 14: 4, 16: 4, 17: 5, 19: 5, 20: 6, 21: 6,
        }
        for notch, cat in expected.items():
            self.assertEqual(metrics.category(notch), cat, f"notch={notch}")
        with self.assertRaises(ValueError):
            metrics.category(0)
        with self.assertRaises(ValueError):
            metrics.category(22)

    def test_scores_exact_distance_boundaries(self):
        # 4 samples with category diffs: 0 (exact), 1 (within-1), 2 (off2plus), 0 (CCC boundary 17)
        # True notches: 5 (cat 1), 5 (cat 1), 5 (cat 1), 17 (cat 5, CCC_LO)
        # Pred notches: 5 (cat 1, diff=0), 8 (cat 2, cat_diff=1), 11 (cat 3, cat_diff=2), 21 (cat 6, cat_diff=1, CCC_HI)
        y_true = [5, 5, 5, 17]
        proba = [_onehot(5), _onehot(8), _onehot(11), _onehot(21)]
        train_y = [5, 5, 8, 17]
        s = metrics.scores(proba, y_true, train_y)
        self.assertAlmostEqual(s["F0"], 1 / 4)
        self.assertAlmostEqual(s["cat_exact"], 1 / 4)
        self.assertAlmostEqual(s["cat_w1"], 3 / 4)      # |p-t| <= 1: diffs 0, 1, 1 pass; diff 2 fails
        self.assertAlmostEqual(s["off2plus"], 1 / 4)    # |p-t| >= 2: only diff 2 counts
        self.assertAlmostEqual(s["ADC"], (0 + 3 + 6 + 4) / 4)
        self.assertAlmostEqual(s["ccc_ratio"], 1.0)     # 1 pred in [17..21], 1 true at 17 (CCC_LO)

    def test_baseline_exact_distance_boundaries(self):
        train_y = [5, 5, 5, 8]  # mode notch=5 (cat 1)
        y_true = [5, 8, 11, 14]  # cats: 1 (diff 0), 2 (diff 1), 3 (diff 2), 4 (diff 3)
        b = metrics.baseline(train_y, y_true)
        self.assertEqual(b["notch"], 5)
        self.assertEqual(b["category"], 1)
        self.assertAlmostEqual(b["F0"], 0.25)
        self.assertAlmostEqual(b["cat_exact"], 0.25)
        self.assertAlmostEqual(b["cat_w1"], 0.50)
        self.assertAlmostEqual(b["off2plus"], 0.50)
        self.assertAlmostEqual(b["ADC"], (0 + 3 + 6 + 9) / 4)

    def test_pass_bar_five_metrics_exact_boundaries(self):
        base = {"F0": 0.30, "cat_exact": 0.50, "cat_w1": 0.80, "ADC": 2.00, "off2plus": 0.20}
        # Strict pass: all 4 strict inequalities beaten, off2plus at exact equality (<=)
        good = {"F0": 0.3001, "cat_exact": 0.5001, "cat_w1": 0.8001, "ADC": 1.9999, "off2plus": 0.20}
        ok, msg = gate.passes("S&P", good, base)
        self.assertTrue(ok, msg)

        # Exact boundary failures for each of the 5 metrics:
        for key, bad_val in (
            ("F0", 0.30),           # must be strictly >
            ("cat_exact", 0.50),    # must be strictly >
            ("cat_w1", 0.80),       # must be strictly >
            ("ADC", 2.00),          # must be strictly <
            ("off2plus", 0.2001),   # must be <=
        ):
            cand = dict(good, **{key: bad_val})
            ok, msg = gate.passes("S&P", cand, base)
            self.assertFalse(ok, f"expected fail at boundary {key}={bad_val}")
            self.assertIn("did not beat the baseline", msg)


if __name__ == "__main__":
    unittest.main()
