import sys
import unittest
from pathlib import Path

try:
    import numpy  # noqa: F401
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
from _helpers import cat_vector, dist


class CalibrationTest(unittest.TestCase):
    def test_calibrated_passes(self):
        proba = (
            [cat_vector({2: 0.6, 3: 0.4}) for _ in range(3)]
            + [cat_vector({2: 0.6, 3: 0.4}) for _ in range(2)]
            + [cat_vector({4: 0.8, 5: 0.2}) for _ in range(4)]
            + [cat_vector({4: 0.8, 5: 0.2}) for _ in range(1)]
        )
        y_true = [9, 9, 10, 12, 13, 15, 15, 16, 14, 18]
        train_y = list(y_true)
        s = metrics.scores(proba, y_true, train_y)
        b = metrics.baseline(train_y, y_true)
        self.assertAlmostEqual(s["ece10"], 0.0)
        self.assertLess(s["log_loss7"], b["log_loss7"])
        self.assertAlmostEqual(s["ccc_ratio"], 1.0)
        self.assertTrue(gate.calibrated(s, b))

    def test_spikes_fail_calibration(self):
        y_true = [9, 9, 10, 12, 15, 18, 18, 20, 9, 15]
        proba = [dist({1: 0.99, t: 0.01}) for t in y_true]
        train_y = list(y_true)
        s = metrics.scores(proba, y_true, train_y)
        b = metrics.baseline(train_y, y_true)
        self.assertGreater(s["ece10"], 0.10)
        self.assertFalse(gate.calibrated(s, b))

    def test_ccc_5x_fails(self):
        y_true = [9, 9, 10, 12, 15, 9, 9, 9, 9, 18]
        proba = (
            [dist({18: 1.0}) for _ in range(5)]
            + [dist({9: 1.0}) for _ in range(5)]
        )
        train_y = list(y_true)
        s = metrics.scores(proba, y_true, train_y)
        b = metrics.baseline(train_y, y_true)
        self.assertAlmostEqual(s["ccc_ratio"], 5.0)
        self.assertFalse(gate.calibrated(s, b))

    def test_zero_actual_ccc_is_none_and_fails_calibration(self):
        y_true = [9, 9, 10, 12, 15, 9, 9, 9, 9, 9]
        train_y = [9, 9, 10, 12, 15, 18, 18, 20, 9, 15]
        proba = [dist({9: 1.0}) for _ in y_true]
        s = metrics.scores(proba, y_true, train_y)
        b = metrics.baseline(train_y, y_true)
        self.assertIsNone(s["ccc_ratio"])
        self.assertFalse(gate.calibrated(s, b))
