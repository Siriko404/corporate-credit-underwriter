import hashlib
import json
import sys
import unittest
from functools import lru_cache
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


PARAMS = {
    "baseline": {},
    "ordered_probit": {},
    "bagged_trees": {"n_estimators": 100, "max_depth": 10},
    "random_forest": {
        "n_estimators": 300,
        "max_features": "sqrt",
        "min_samples_leaf": 1,
    },
    "mlp": {"hidden_layer_sizes": (32,), "alpha": 1e-2, "max_iter": 500},
    "svm_ovr": {"C": 1},
    "svm_ovo": {"C": 1},
}


def _data(seed=17):
    rng = np.random.default_rng(seed)
    y = np.tile(np.array([1, 11, 21]), 140)
    signal = (y - 11) / 5.0
    X = rng.normal(size=(len(y), 4))
    X[:, 0] += 0.9 * signal
    X[:, 1] -= 0.6 * signal
    X[:, 2] += 0.25 * np.sin(signal)
    keys = np.array([(i // 3, 2014 + i % 3) for i in range(len(y))], dtype=object)
    rng.shuffle(keys)
    order = rng.permutation(len(y))
    return X[order], y[order], keys[order], keys[order, 1].astype(int)


@lru_cache(maxsize=1)
def _fitted_models():
    X, y, keys, years = _data()
    return {
        name: models.REGISTRY[name].fit(
            X, y, seed=0, params=PARAMS[name], years=years, sort_keys=keys)
        for name in models.REGISTRY
    }


class ModelsTest(unittest.TestCase):
    def test_registry_names(self):
        self.assertEqual(set(models.REGISTRY), {
            "baseline", "ordered_probit", "bagged_trees", "random_forest",
            "mlp", "svm_ovr", "svm_ovo",
        })

    def test_proba_shape_sum(self):
        X, _, _, _ = _data()
        for name, model in _fitted_models().items():
            with self.subTest(model=name):
                proba = model.predict_proba(X[:19])
                self.assertEqual(proba.shape, (19, 21))
                self.assertTrue(np.isfinite(proba).all())
                self.assertTrue((proba >= 0).all())
                np.testing.assert_allclose(proba.sum(axis=1), 1.0, atol=1e-9)
                np.testing.assert_array_equal(
                    model.predict(X[:19]), proba.argmax(axis=1) + 1)

    def test_unseen_notches_have_zero_probability(self):
        X, y, keys, years = _data()
        y = y.copy()
        y[y == 21] = 20
        for name in models.REGISTRY:
            with self.subTest(model=name):
                model = models.REGISTRY[name].fit(
                    X, y, seed=0, params=PARAMS[name], years=years,
                    sort_keys=keys)
                self.assertTrue(np.all(model.predict_proba(X[:19])[:, 20] == 0))

    def test_baseline_uses_empirical_notch_frequencies_and_mode(self):
        X = np.zeros((4, 2))
        y = np.array([1, 1, 5, 21])
        model = models.REGISTRY["baseline"].fit(X, y)
        expected = np.zeros(21)
        expected[[0, 4, 20]] = [0.5, 0.25, 0.25]
        np.testing.assert_array_equal(model.predict_proba(X), np.tile(expected, (4, 1)))
        np.testing.assert_array_equal(model.predict(X), np.ones(4, dtype=int))

    def test_scaler_is_frozen_after_fit(self):
        X, _, _, _ = _data()
        test_x = X[:23]
        outlier = np.full((1, X.shape[1]), 1e9)
        for name, model in _fitted_models().items():
            if name == "baseline":
                continue
            with self.subTest(model=name):
                before = model.predict_proba(test_x)
                after = model.predict_proba(np.vstack([test_x, outlier]))[:23]
                np.testing.assert_allclose(after, before, rtol=0, atol=1e-12)

    def test_mlp_training_config(self):
        model = _fitted_models()["mlp"]
        params = model.estimator.get_params()
        self.assertEqual(params["solver"], "adam")
        self.assertFalse(params["shuffle"])
        self.assertEqual(params["random_state"], 0)
        self.assertEqual(params["max_iter"], 500)
        self.assertEqual(params["hidden_layer_sizes"], (32,))
        self.assertEqual(params["alpha"], 1e-2)

    def test_svm_config(self):
        ovr = _fitted_models()["svm_ovr"].estimator
        ovo = _fitted_models()["svm_ovo"].estimator
        self.assertIsInstance(ovr, models.OneVsRestClassifier)
        self.assertEqual(ovr.estimator.kernel, "rbf")
        self.assertTrue(ovr.estimator.probability)
        self.assertEqual(ovr.estimator.C, 1)
        self.assertEqual(ovo.kernel, "rbf")
        self.assertTrue(ovo.probability)
        self.assertEqual(ovo.decision_function_shape, "ovo")
        self.assertEqual(ovo.C, 1)

    def test_tuning_parameters_change_digest(self):
        X, y, keys, years = _data()
        first = models.REGISTRY["random_forest"].fit(
            X, y, seed=0, params={"min_samples_leaf": 1},
            years=years, sort_keys=keys)
        second = models.REGISTRY["random_forest"].fit(
            X, y, seed=0, params={"min_samples_leaf": 5},
            years=years, sort_keys=keys)
        self.assertNotEqual(first.params_digest(), second.params_digest())

    def test_params_digest_is_sha256_of_sorted_json(self):
        model = models.REGISTRY["baseline"].fit(
            np.zeros((4, 1)), np.array([1, 1, 5, 21]))
        weights = [2] + [0] * 3 + [1] + [0] * 15 + [1]
        payload = {"params": {}, "weights": weights}
        expected = hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
        self.assertEqual(model.params_digest(), expected)

    def test_params_digest_rounds_ndarray_weights_to_12_dp(self):
        class ArrayWeightsModel(models.Model):
            def __init__(self, value):
                super().__init__({}, [1])
                self.value = value

            def _weights(self):
                return {"coef": self.value}

        first = ArrayWeightsModel(np.array([1.0]))
        second = ArrayWeightsModel(np.array([1.0 + 1e-13]))
        self.assertEqual(first.params_digest(), second.params_digest())

    def test_altered_row_changes(self):
        X, y, keys, years = _data()
        altered = y.copy()
        altered[0] = 21 if altered[0] != 21 else 1
        for name in models.REGISTRY:
            with self.subTest(model=name):
                first = models.REGISTRY[name].fit(
                    X, y, seed=0, params=PARAMS[name], years=years,
                    sort_keys=keys)
                second = models.REGISTRY[name].fit(
                    X, altered, seed=0, params=PARAMS[name], years=years,
                    sort_keys=keys)
                self.assertNotEqual(first.params_digest(), second.params_digest())

    def test_probit_recovers(self):
        rng = np.random.default_rng(41)
        X = rng.normal(size=(4200, 2))
        latent = 1.2 * X[:, 0] - 0.7 * X[:, 1] + rng.normal(scale=0.5, size=len(X))
        cuts = np.linspace(-1.8, 1.8, 20)
        y = np.searchsorted(cuts, latent) + 1
        years = 2015 + np.arange(len(y)) % 4
        model = models.REGISTRY["ordered_probit"].fit(X, y, years=years)
        self.assertGreater(model.coef_[0], 0)
        self.assertLess(model.coef_[1], 0)
        self.assertGreater(abs(model.coef_[0]), abs(model.coef_[1]))
        self.assertTrue(np.all(np.diff(model.cutpoints_) > 0))
        self.assertAlmostEqual(float(np.linalg.norm(model.coef_)), 1.0, places=10)

    def test_probit_cutpoints_satisfy_likelihood_score(self):
        rng = np.random.default_rng(43)
        X = rng.normal(size=(2400, 2))
        years = 2015 + np.arange(len(X)) % 4
        latent = X[:, 0] - 0.5 * X[:, 1] + rng.normal(scale=0.5, size=len(X))
        cuts = np.array([-2.5, -1.8, -1.2, -0.8, -0.1, 0.3, 0.9, 1.4,
                         1.8, 2.1, 2.4, 2.7, 3.0, 3.3, 3.6, 3.9, 4.2,
                         4.5, 4.8, 5.1])
        y = np.searchsorted(cuts, latent) + 1
        model = models.REGISTRY["ordered_probit"].fit(X, y, years=years)
        eta = model.scaler_.transform(X) @ model.coef_
        eta += np.array([model.year_intercepts_[year] for year in years])
        bounds = np.concatenate(([-np.inf], model.cutpoints_, [np.inf]))
        probability = (models.norm.cdf(bounds[1:] - eta[:, None])
                       - models.norm.cdf(bounds[:-1] - eta[:, None]))
        selected = probability[np.arange(len(y)), y - 1]
        pdf_lo = models.norm.pdf(bounds[y - 1] - eta)
        pdf_hi = models.norm.pdf(bounds[y] - eta)
        finite_lo = y > 1
        finite_hi = y < 21
        score = np.zeros(20)
        np.add.at(score, y[finite_hi] - 1,
                  pdf_hi[finite_hi] / selected[finite_hi])
        np.add.at(score, y[finite_lo] - 2,
                  -pdf_lo[finite_lo] / selected[finite_lo])
        self.assertLess(float(np.max(np.abs(score))), 1e-3)

    def test_probit_carries_last_year_intercept_forward(self):
        rng = np.random.default_rng(42)
        X = rng.normal(size=(2400, 2))
        years = 2015 + np.arange(len(X)) % 4
        shifts = np.array([-0.6, -0.2, 0.2, 0.6])
        latent = X[:, 0] + shifts[years - 2015] + rng.normal(scale=0.4, size=len(X))
        cuts = np.linspace(-1.8, 1.8, 20)
        y = np.searchsorted(cuts, latent) + 1
        model = models.REGISTRY["ordered_probit"].fit(X, y, years=years)
        test_x = X[:31]
        eta = model.scaler_.transform(test_x) @ model.coef_
        eta += model.year_intercepts_[model.last_year_]
        bounds = np.concatenate(([-np.inf], model.cutpoints_, [np.inf]))
        expected = np.column_stack([
            models.norm.cdf(bounds[1:] - eta[:, None])
            - models.norm.cdf(bounds[:-1] - eta[:, None])
        ])
        np.testing.assert_allclose(model.predict_proba(test_x), expected, atol=1e-10)


if __name__ == "__main__":
    unittest.main()
