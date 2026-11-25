import math
import sys
import unittest
from pathlib import Path

try:
    import numpy as np
    _NO_NUMPY = False
except ImportError:
    _NO_NUMPY = True


def setUpModule():
    if _NO_NUMPY:
        raise unittest.SkipTest("model deps absent")


_HERE = Path(__file__).resolve()
_SRC = str(_HERE.parents[2] / "src")
_TESTS = str(_HERE.parents[0])
for _p in (_SRC, _TESTS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from crmodel import gate, metrics
from _helpers import dist, example


class ScoresTest(unittest.TestCase):
    def test_hand_computed_scores_ten_rows(self):
        proba, y_true, train_y = example()
        s = metrics.scores(proba, y_true, train_y)
        self.assertAlmostEqual(s["F0"], 0.8)
        self.assertAlmostEqual(s["DC"], 1.1)
        self.assertAlmostEqual(s["ADC"], 1.1)
        self.assertAlmostEqual(s["stdY"], 2.981610303, places=6)
        self.assertEqual(list(s["F_table"]), list(range(-20, 21)))
        self.assertAlmostEqual(s["F_table"][0], 0.8)
        self.assertAlmostEqual(s["F_table"][1], 0.1)
        self.assertAlmostEqual(s["F_table"][10], 0.1)
        self.assertAlmostEqual(s["F_table"][-1], 0.0)
        self.assertAlmostEqual(sum(s["F_table"].values()), 1.0)
        self.assertAlmostEqual(s["cat_exact"], 0.9)
        self.assertAlmostEqual(s["cat_w1"], 0.9)
        self.assertAlmostEqual(s["off2plus"], 0.1)
        self.assertAlmostEqual(s["log_loss7"], 0.183258146, places=6)
        self.assertAlmostEqual(s["ece10"], 0.13)
        self.assertAlmostEqual(s["ccc_ratio"], 1.366666667, places=6)
        self.assertAlmostEqual(s["base_log_loss"], 1.470808476, places=6)


class BaselineTest(unittest.TestCase):
    def test_baseline_from_training_notches(self):
        _, _, train_y = example()
        y_true = np.array(train_y)
        b = metrics.baseline(np.array(train_y), y_true)
        self.assertEqual(b["notch"], 9)
        self.assertEqual(b["category"], 2)
        self.assertEqual(b["freq"], [0.0, 0.0, 0.4, 0.1, 0.2, 0.2, 0.1])
        self.assertAlmostEqual(b["F0"], 0.3)
        self.assertAlmostEqual(b["cat_exact"], 0.4)
        self.assertAlmostEqual(b["cat_w1"], 0.5)
        self.assertAlmostEqual(b["ADC"], 4.5)
        self.assertAlmostEqual(b["off2plus"], 0.5)
        self.assertAlmostEqual(b["log_loss7"], 1.470808476, places=6)

    def test_baseline_scores_use_test_labels(self):
        train_y = np.array([9, 9, 10, 12, 15, 18, 18, 20, 9, 15])
        y_true = np.array([15] * 10)
        b = metrics.baseline(train_y, y_true)
        self.assertEqual(b["notch"], 9)
        self.assertEqual(b["category"], 2)
        self.assertAlmostEqual(b["F0"], 0.0)
        self.assertAlmostEqual(b["ADC"], 6.0)
        self.assertAlmostEqual(b["cat_exact"], 0.0)
        self.assertAlmostEqual(b["cat_w1"], 0.0)
        self.assertAlmostEqual(b["off2plus"], 1.0)
        self.assertAlmostEqual(b["log_loss7"], -math.log(0.2), places=6)


class GateTest(unittest.TestCase):
    def setUp(self):
        self.proba, self.y_true, self.train_y = example()
        self.b = metrics.baseline(self.train_y, self.y_true)

    def test_good_model_passes_gate(self):
        s = metrics.scores(self.proba, self.y_true, self.train_y)
        ok, msg = gate.passes("S&P", s, self.b)
        self.assertTrue(ok)
        self.assertEqual(msg, "")

    def test_constant_mode_fails_gate(self):
        proba = [dist({12: 1.0}) for _ in self.y_true]
        s = metrics.scores(proba, self.y_true, self.train_y)
        ok, msg = gate.passes("Moody's", s, self.b)
        self.assertFalse(ok)
        self.assertIn("Moody's: not used (did not beat the baseline; scores ", msg)

    def test_not_used_line(self):
        proba = [dist({12: 1.0}) for _ in self.y_true]
        s = metrics.scores(proba, self.y_true, self.train_y)
        ok, msg = gate.passes("S&P", s, self.b)
        self.assertFalse(ok)
        self.assertTrue(
            msg.startswith("S&P: not used (did not beat the baseline; scores ")
        )

    def test_shuffled_fails_gate(self):
        proba = [dist({17: 0.9, 9: 0.1}) for _ in self.y_true]
        s = metrics.scores(proba, self.y_true, self.train_y)
        ok, _ = gate.passes("S&P", s, self.b)
        self.assertFalse(ok)
