import sys
import unittest
from pathlib import Path

try:
    import numpy as np
except ImportError:
    raise unittest.SkipTest("model deps absent")

_HERE = Path(__file__).resolve()
_SRC = str(_HERE.parents[2] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from crmodel import models
from tests import _evidence
from tests.model.test_models import PARAMS, _data


class ModelReproTest(unittest.TestCase):
    def test_model_repro(self):
        X, y, keys, years = _data()
        rng = np.random.default_rng(73)
        order = rng.permutation(len(y))
        test_x = X[:47]
        results = {}
        for name in models.REGISTRY:
            with self.subTest(model=name):
                first = models.REGISTRY[name].fit(
                    X, y, seed=0, params=PARAMS[name], years=years,
                    sort_keys=keys)
                second = models.REGISTRY[name].fit(
                    X[order], y[order], seed=0, params=PARAMS[name],
                    years=years[order], sort_keys=keys[order])
                first_proba = first.predict_proba(test_x)
                second_proba = second.predict_proba(test_x)
                max_abs_diff = float(np.max(np.abs(first_proba - second_proba)))
                first_notches = first_proba.argmax(axis=1) + 1
                second_notches = second_proba.argmax(axis=1) + 1
                notch_variance = float(np.var(first_notches))
                results[name] = {
                    "max_abs_diff": max_abs_diff,
                    "identical_argmax_notches": bool(
                        np.array_equal(first_notches, second_notches)),
                    "prediction_variance": float(np.var(first_proba)),
                    "notch_variance": notch_variance,
                    "identical_digests": first.params_digest() == second.params_digest(),
                }
                self.assertLessEqual(max_abs_diff, 1e-6)
                self.assertTrue(np.array_equal(first_notches, second_notches))
                self.assertGreater(float(np.var(first_proba)), 0)
                if name != "baseline":
                    self.assertGreater(notch_variance, 0)
                self.assertEqual(first.params_digest(), second.params_digest())

        unpinned_first = models.REGISTRY["random_forest"].fit(
            X, y, seed=None, params=PARAMS["random_forest"], years=years,
            sort_keys=keys)
        unpinned_second = models.REGISTRY["random_forest"].fit(
            X, y, seed=None, params=PARAMS["random_forest"], years=years,
            sort_keys=keys)
        first_proba = unpinned_first.predict_proba(test_x)
        second_proba = unpinned_second.predict_proba(test_x)
        control_diff = float(np.max(np.abs(first_proba - second_proba)))
        notches_changed = not np.array_equal(
            first_proba.argmax(axis=1), second_proba.argmax(axis=1))
        results["unpinned_random_forest_control"] = {
            "max_abs_diff": control_diff,
            "argmax_notches_changed": bool(notches_changed),
        }
        self.assertTrue(control_diff > 1e-6 or notches_changed)
        _evidence.write("rep02_model_repro.json", results)


if __name__ == "__main__":
    unittest.main()
