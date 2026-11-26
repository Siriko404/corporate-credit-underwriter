from __future__ import annotations

import hashlib
import json

import numpy as np
from scipy.optimize import minimize
from scipy.stats import norm
try:
    from sklearn.ensemble import BaggingClassifier, RandomForestClassifier
    from sklearn.multiclass import OneVsRestClassifier
    from sklearn.neural_network import MLPClassifier
    from sklearn.preprocessing import StandardScaler
    from sklearn.svm import SVC
    from sklearn.tree import DecisionTreeClassifier
    HAS_SKLEARN = True
except ImportError:
    HAS_SKLEARN = False
    BaggingClassifier = RandomForestClassifier = OneVsRestClassifier = None
    MLPClassifier = SVC = DecisionTreeClassifier = None

    class StandardScaler:
        """Minimal numpy StandardScaler fallback so scipy oprobit works without sklearn."""
        def fit(self, X, y=None):
            X = np.asarray(X, dtype=float)
            self.mean_ = X.mean(axis=0)
            self.scale_ = X.std(axis=0)
            self.scale_[self.scale_ == 0] = 1.0
            return self

        def transform(self, X):
            return (np.asarray(X, dtype=float) - self.mean_) / self.scale_

        def fit_transform(self, X, y=None):
            return self.fit(X, y).transform(X)

N_NOTCHES = 21


def _prepare(X, y, years=None, sort_keys=None):
    X = np.asarray(X, dtype=float)
    y = np.asarray(y, dtype=int)
    years = None if years is None else np.asarray(years)
    if sort_keys is not None:
        keys = np.asarray(sort_keys, dtype=object)
        order = sorted(range(len(y)), key=lambda i: (keys[i, 0], keys[i, 1]))
        X = X[order]
        y = y[order]
        if years is not None:
            years = years[order]
    return X, y, years


def _plain(value):
    if isinstance(value, np.ndarray):
        return [_plain(item) for item in value.tolist()]
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _rounded(value):
    if isinstance(value, np.ndarray):
        return _rounded(value.tolist())
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(item) for item in value]
    if isinstance(value, (float, np.floating)):
        result = round(float(value), 12)
        return 0.0 if result == 0 else result
    return _plain(value)


def _scaler_weights(scaler):
    return {"mean": scaler.mean_, "scale": scaler.scale_}


def _tree_weights(estimator):
    tree = estimator.tree_
    return {
        "classes": estimator.classes_,
        "feature": tree.feature,
        "threshold": tree.threshold,
        "children_left": tree.children_left,
        "children_right": tree.children_right,
        "impurity": tree.impurity,
        "n_node_samples": tree.n_node_samples,
        "weighted_n_node_samples": tree.weighted_n_node_samples,
        "value": tree.value,
    }


def _svm_weights(estimator):
    return {
        "classes": estimator.classes_,
        "support": estimator.support_,
        "support_vectors": estimator.support_vectors_,
        "dual_coef": estimator.dual_coef_,
        "intercept": estimator.intercept_,
        "prob_a": estimator.probA_,
        "prob_b": estimator.probB_,
    }


class Model:
    def __init__(self, params, seen):
        self.params = _plain(dict(params or {}))
        self.seen_ = np.unique(np.asarray(seen, dtype=int))

    def predict(self, X):
        return self.predict_proba(X).argmax(axis=1) + 1

    def _normalize(self, proba):
        mask = np.zeros(N_NOTCHES, dtype=bool)
        mask[self.seen_ - 1] = True
        proba = np.where(mask, np.maximum(np.nan_to_num(proba, nan=0.0, posinf=0.0, neginf=0.0), 0), 0)
        total = proba.sum(axis=1, keepdims=True)
        # A row with no mass on any seen notch (all mass outside the training notches, or a
        # non-finite score) falls back to uniform over the seen notches instead of 0/0 = NaN.
        empty = ~(total > 0)
        if empty.any():
            uniform = mask.astype(float) / mask.sum()
            proba = np.where(empty, uniform, proba)
            total = proba.sum(axis=1, keepdims=True)
        return proba / total

    def params_digest(self):
        payload = {"params": self.params, "weights": _rounded(self._weights())}
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()

    def _weights(self):
        raise NotImplementedError


class Baseline(Model):
    @classmethod
    def fit(cls, X, y, seed=0, params: dict | None = None,
            years: np.ndarray | None = None,
            sort_keys: np.ndarray | None = None):
        _, y, _ = _prepare(X, y, years, sort_keys)
        counts = np.bincount(y, minlength=N_NOTCHES + 1)[1:]
        return cls({}, y, counts)

    def __init__(self, params, seen, counts):
        super().__init__(params, seen)
        self.counts_ = counts

    def predict_proba(self, X):
        rows = len(X)
        return np.tile(self.counts_ / self.counts_.sum(), (rows, 1))

    def _weights(self):
        return self.counts_


class _SklearnModel(Model):
    def __init__(self, params, seen, estimator, scaler):
        super().__init__(params, seen)
        self.estimator = estimator
        self.scaler_ = scaler

    def predict_proba(self, X):
        X = self.scaler_.transform(np.asarray(X, dtype=float))
        raw = self.estimator.predict_proba(X)
        proba = np.zeros((len(X), N_NOTCHES))
        for column, notch in enumerate(self.estimator.classes_):
            proba[:, int(notch) - 1] = raw[:, column]
        return self._normalize(proba)

    def _weights(self):
        return {
            "scaler": _scaler_weights(self.scaler_),
            "estimator": self._estimator_weights(),
        }

    def _estimator_weights(self):
        raise NotImplementedError


def _fit_sklearn(model_class, X, y, seed, params, years, sort_keys, estimator,
                 effective):
    X, y, _ = _prepare(X, y, years, sort_keys)
    scaler = StandardScaler()
    scaled = scaler.fit_transform(X)
    estimator.fit(scaled, y)
    return model_class(effective, y, estimator, scaler)


class BaggedTrees(_SklearnModel):
    @classmethod
    def fit(cls, X, y, seed=0, params: dict | None = None,
            years: np.ndarray | None = None,
            sort_keys: np.ndarray | None = None):
        params = dict(params or {})
        effective = {
            "n_estimators": params.get("n_estimators", 100),
            "max_depth": params.get("max_depth"),
            "random_state": seed,
        }
        estimator = BaggingClassifier(
            estimator=DecisionTreeClassifier(
                max_depth=effective["max_depth"], random_state=seed),
            n_estimators=effective["n_estimators"],
            random_state=seed,
            n_jobs=1,
        )
        return _fit_sklearn(
            cls, X, y, seed, params, years, sort_keys, estimator, effective)

    def _estimator_weights(self):
        return [_tree_weights(estimator)
                for estimator in self.estimator.estimators_]


class RandomForest(_SklearnModel):
    @classmethod
    def fit(cls, X, y, seed=0, params: dict | None = None,
            years: np.ndarray | None = None,
            sort_keys: np.ndarray | None = None):
        params = dict(params or {})
        effective = {
            "n_estimators": params.get("n_estimators", 300),
            "max_features": params.get("max_features", "sqrt"),
            "min_samples_leaf": params.get("min_samples_leaf", 1),
            "random_state": seed,
        }
        estimator = RandomForestClassifier(
            n_estimators=effective["n_estimators"],
            max_features=effective["max_features"],
            min_samples_leaf=effective["min_samples_leaf"],
            random_state=seed,
            n_jobs=1,
        )
        return _fit_sklearn(
            cls, X, y, seed, params, years, sort_keys, estimator, effective)

    def _estimator_weights(self):
        return [_tree_weights(estimator)
                for estimator in self.estimator.estimators_]


class MLP(_SklearnModel):
    @classmethod
    def fit(cls, X, y, seed=0, params: dict | None = None,
            years: np.ndarray | None = None,
            sort_keys: np.ndarray | None = None):
        params = dict(params or {})
        effective = {
            "hidden_layer_sizes": tuple(params.get("hidden_layer_sizes", (32,))),
            "alpha": params.get("alpha", 1e-4),
            "max_iter": 500,
            "solver": "adam",
            "shuffle": False,
            "random_state": seed,
        }
        estimator = MLPClassifier(**effective)
        return _fit_sklearn(
            cls, X, y, seed, params, years, sort_keys, estimator, effective)

    def _estimator_weights(self):
        return {"coefs": self.estimator.coefs_, "intercepts": self.estimator.intercepts_}


class SvmOvr(_SklearnModel):
    @classmethod
    def fit(cls, X, y, seed=0, params: dict | None = None,
            years: np.ndarray | None = None,
            sort_keys: np.ndarray | None = None):
        params = dict(params or {})
        effective = {
            "C": params.get("C", 1),
            "gamma": "scale",
            "kernel": "rbf",
            "probability": True,
            "random_state": seed,
        }
        estimator = OneVsRestClassifier(
            SVC(**effective), n_jobs=1)
        return _fit_sklearn(
            cls, X, y, seed, params, years, sort_keys, estimator, effective)

    def _estimator_weights(self):
        return [_svm_weights(estimator)
                for estimator in self.estimator.estimators_]


class SvmOvo(_SklearnModel):
    @classmethod
    def fit(cls, X, y, seed=0, params: dict | None = None,
            years: np.ndarray | None = None,
            sort_keys: np.ndarray | None = None):
        params = dict(params or {})
        effective = {
            "C": params.get("C", 1),
            "gamma": "scale",
            "kernel": "rbf",
            "probability": True,
            "decision_function_shape": "ovo",
            "random_state": seed,
        }
        estimator = SVC(**effective)
        return _fit_sklearn(
            cls, X, y, seed, params, years, sort_keys, estimator, effective)

    def _estimator_weights(self):
        return _svm_weights(self.estimator)


class OrderedProbit(Model):
    @classmethod
    def fit(cls, X, y, seed=0, params: dict | None = None,
            years: np.ndarray | None = None,
            sort_keys: np.ndarray | None = None):
        X, y, years = _prepare(X, y, years, sort_keys)
        scaler = StandardScaler()
        scaled = scaler.fit_transform(X)
        if years is None:
            years = np.zeros(len(y), dtype=int)
        unique_years = np.unique(years)
        year_codes = np.searchsorted(unique_years, years)
        n_features = scaled.shape[1]
        n_years = len(unique_years)
        counts = np.bincount(y, minlength=N_NOTCHES + 1)[1:]
        cumulative = np.cumsum(counts) / counts.sum()
        initial_cuts = norm.ppf(np.clip(cumulative[:-1], 1e-4, 1 - 1e-4))
        for i in range(1, len(initial_cuts)):
            initial_cuts[i] = max(initial_cuts[i], initial_cuts[i - 1] + 0.05)
        initial = np.zeros(n_features + n_years + N_NOTCHES - 1)
        initial[0] = 1.0
        initial[-N_NOTCHES + 1] = initial_cuts[0]
        initial[-N_NOTCHES + 2:] = np.log(np.diff(initial_cuts))

        def objective(theta):
            raw_beta = theta[:n_features]
            beta_norm = np.linalg.norm(raw_beta)
            beta = raw_beta / beta_norm
            intercepts = theta[n_features:n_features + n_years]
            raw_cuts = theta[-N_NOTCHES + 1:]
            gaps = np.exp(np.clip(raw_cuts[1:], -20, 20))
            cutpoints = np.concatenate((raw_cuts[:1], raw_cuts[0] + np.cumsum(gaps)))
            eta = scaled @ beta + intercepts[year_codes]
            lo = np.full(len(y), -np.inf)
            hi = np.full(len(y), np.inf)
            finite_lo = y > 1
            finite_hi = y < N_NOTCHES
            lo[finite_lo] = cutpoints[y[finite_lo] - 2] - eta[finite_lo]
            hi[finite_hi] = cutpoints[y[finite_hi] - 1] - eta[finite_hi]
            probability = norm.cdf(hi) - norm.cdf(lo)
            probability = np.clip(probability, 1e-12, None)
            pdf_lo = np.where(np.isfinite(lo), norm.pdf(lo), 0)
            pdf_hi = np.where(np.isfinite(hi), norm.pdf(hi), 0)
            deta = (pdf_lo - pdf_hi) / probability
            grad_beta = scaled.T @ deta
            grad_raw_beta = (grad_beta - beta * np.dot(beta, grad_beta)) / beta_norm
            grad_intercepts = np.bincount(
                year_codes, weights=deta, minlength=n_years)
            grad_cuts = np.zeros(N_NOTCHES - 1)
            np.add.at(grad_cuts, y[finite_hi] - 1,
                      pdf_hi[finite_hi] / probability[finite_hi])
            np.add.at(grad_cuts, y[finite_lo] - 2,
                      -pdf_lo[finite_lo] / probability[finite_lo])
            grad_raw = np.empty_like(raw_cuts)
            grad_raw[0] = grad_cuts.sum()
            grad_raw[1:] = gaps * np.cumsum(grad_cuts[:0:-1])[::-1]
            gradient = np.concatenate((grad_raw_beta, grad_intercepts, grad_raw))
            return -np.log(probability).sum(), -gradient

        result = minimize(
            objective, initial, method="BFGS", jac=True,
            options={"maxiter": 1000, "gtol": 1e-6})
        theta = result.x
        model = cls({}, y, scaler)
        model.coef_ = theta[:n_features] / np.linalg.norm(theta[:n_features])
        model.year_intercepts_ = {
            year: theta[n_features + i] for i, year in enumerate(unique_years)}
        model.last_year_ = unique_years[-1]
        raw_cuts = theta[-N_NOTCHES + 1:]
        model.cutpoints_ = np.concatenate((
            raw_cuts[:1],
            raw_cuts[0] + np.cumsum(np.exp(np.clip(raw_cuts[1:], -20, 20))),
        ))
        return model

    def __init__(self, params, seen, scaler):
        super().__init__(params, seen)
        self.scaler_ = scaler

    def predict_proba(self, X):
        X = self.scaler_.transform(np.asarray(X, dtype=float))
        eta = X @ self.coef_ + self.year_intercepts_[self.last_year_]
        bounds = np.concatenate(([-np.inf], self.cutpoints_, [np.inf]))
        proba = (norm.cdf(bounds[1:] - eta[:, None])
                 - norm.cdf(bounds[:-1] - eta[:, None]))
        return self._normalize(proba)

    def _weights(self):
        return {
            "scaler": _scaler_weights(self.scaler_),
            "coef": self.coef_,
            "cutpoints": self.cutpoints_,
            "year_intercepts": [
                [year, intercept]
                for year, intercept in self.year_intercepts_.items()
            ],
            "last_year": self.last_year_,
        }


REGISTRY = {
    "baseline": Baseline,
    "ordered_probit": OrderedProbit,
    "bagged_trees": BaggedTrees,
    "random_forest": RandomForest,
    "mlp": MLP,
    "svm_ovr": SvmOvr,
    "svm_ovo": SvmOvo,
}


class TemperatureCalibrator:
    """Post-hoc temperature scaling fitted on validation probabilities only (never test)."""

    def __init__(self, temperature: float = 1.0):
        self.temperature = max(float(temperature), 1e-3)

    @classmethod
    def fit(cls, val_proba, val_y):
        from scipy.optimize import minimize_scalar
        from . import metrics
        proba = np.clip(np.asarray(val_proba, dtype=float), 1e-15, 1.0)
        log_p = np.log(proba)
        true_cat = [metrics.category(int(y)) for y in val_y]

        def _nll(temp):
            scaled = log_p / temp
            scaled -= scaled.max(axis=1, keepdims=True)
            p = np.exp(scaled)
            p /= p.sum(axis=1, keepdims=True)
            loss = 0.0
            for vec, tc in zip(p, true_cat):
                cp = metrics.category_probs(vec)
                loss -= np.log(max(cp[tc], 1e-15))
            return loss / len(true_cat)

        res = minimize_scalar(_nll, bounds=(0.25, 5.0), method="bounded")
        return cls(float(res.x))

    def transform(self, proba):
        arr = np.clip(np.asarray(proba, dtype=float), 1e-15, 1.0)
        scaled = np.log(arr) / self.temperature
        scaled -= scaled.max(axis=1, keepdims=True)
        out = np.exp(scaled)
        out /= out.sum(axis=1, keepdims=True)
        return out
