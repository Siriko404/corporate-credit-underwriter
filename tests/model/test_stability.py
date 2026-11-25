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


_SRC = str(Path(__file__).resolve().parents[2] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from crmodel import gate


class StabilityTest(unittest.TestCase):
    def test_2020_all_ccc_fails_stability(self):
        base = {"cat_w1": 0.9}
        per_year = {
            2019: {"cat_w1": 0.9},
            2020: {"cat_w1": 0.3},
        }
        result = gate.stability(per_year, base, [])
        self.assertFalse(result["ok"])
        self.assertAlmostEqual(result["worst_within1"], 0.3)
        self.assertAlmostEqual(result["threshold"], 0.8)
        self.assertIsNotNone(result["warning"])
        self.assertIn("2020", result["warning"])

    def test_refit_drift_zero(self):
        base = {"cat_w1": 0.9}
        per_year = {
            2019: {"cat_w1": 0.9},
            2020: {"cat_w1": 0.85},
        }
        refits = [{"cat_w1": 0.9, "F0": 0.8} for _ in range(3)]
        result = gate.stability(per_year, base, refits)
        self.assertTrue(result["ok"])
        self.assertEqual(f"{result['refit_drift']:.4f}", "0.0000")

    def test_three_refits_drift(self):
        try:
            from sklearn.ensemble import RandomForestClassifier
        except ImportError:
            self.skipTest("model deps absent")

        rng = np.random.RandomState(17)
        x = rng.normal(size=(240, 6))
        y = (
            x[:, 0]
            + 0.4 * x[:, 1]
            - 0.3 * x[:, 2]
            + rng.normal(scale=0.7, size=240)
            > 0
        ).astype(int)

        def score(seed):
            model = RandomForestClassifier(
                n_estimators=16,
                max_depth=4,
                random_state=seed,
                n_jobs=1,
            )
            model.fit(x, y)
            picked = model.predict_proba(x)[np.arange(len(y)), y]
            return {
                "log_loss7": float(-np.log(np.clip(picked, 1e-15, 1.0)).mean())
            }

        per_year = {2020: {"cat_w1": 0.9}}
        base = {"cat_w1": 0.9}
        fixed = gate.stability(per_year, base, [score(0) for _ in range(3)])
        self.assertEqual(f"{fixed['refit_drift']:.4f}", "0.0000")
        loose = gate.stability(per_year, base, [score(None) for _ in range(3)])
        self.assertGreater(loose["refit_drift"], 0.0)
