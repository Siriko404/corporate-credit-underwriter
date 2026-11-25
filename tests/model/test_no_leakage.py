import sys
import unittest
from datetime import date, timedelta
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
from synth_split import make_panel

AGENCY = "Fitch"
SPLIT_YEAR = 2018


def _filed(row):
    return date.fromisoformat(row["filed"])


def fit_log_from(train, folds):
    """Record fit steps and the train row indices they used."""
    return [{"step": "scaler", "rows": list(fit_idx)}
            for fit_idx, _ in folds]


class NoLeakageTest(unittest.TestCase):
    def setUp(self):
        self.rows = make_panel(AGENCY, 900, 9, 120, 250,
                               split_year=SPLIT_YEAR)
        self.train, self.test = split.temporal(self.rows, SPLIT_YEAR)
        self.folds = split.folds(self.train)

    def test_initial_window_five_years(self):
        fys = sorted({r["fy"] for r in self.train})
        self.assertEqual(len(self.folds), len(fys) - 5)
        for offset, (fit_idx, val_idx) in enumerate(self.folds):
            self.assertEqual({self.train[i]["fy"] for i in fit_idx},
                             set(fys[:5 + offset]))
            self.assertEqual({self.train[i]["fy"] for i in val_idx},
                             {fys[5 + offset]})

    def test_embargo(self):
        self.assertGreaterEqual(len(self.folds), 2)
        for fit_idx, val_idx in self.folds:
            fit = [self.train[i] for i in fit_idx]
            val = [self.train[i] for i in val_idx]
            gap = min(_filed(r) for r in val) - max(_filed(r) for r in fit)
            self.assertGreater(gap, timedelta(days=365))

    def test_embargo_break_detected(self):
        train = [dict(r) for r in self.train]
        fys = sorted({r["fy"] for r in train})
        val_fy = fys[5]
        latest_prior = max(_filed(r) for r in train if r["fy"] < val_fy)
        for row in train:
            if row["fy"] == val_fy:
                row["filed"] = (latest_prior + timedelta(days=100)).isoformat()
        kept = split.folds(train)
        self.assertNotIn(val_fy, {train[i]["fy"] for _, vi in kept
                                  for i in vi})
        fit_idx = [i for i, r in enumerate(train) if r["fy"] < val_fy]
        val_idx = [i for i, r in enumerate(train) if r["fy"] == val_fy]
        report = split.audit(train, self.test, [(fit_idx, val_idx)], [])
        self.assertEqual(report["embargo_breaks"], 1)

    def test_clean_audit_zero(self):
        log = fit_log_from(self.train, self.folds)
        self.assertTrue(self.folds)
        self.assertEqual(
            split.audit(self.train, self.test, self.folds, log),
            {"leaked": 0, "embargo_breaks": 0, "test_fit_calls": 0})

    def test_leak_control(self):
        log = fit_log_from(self.train, self.folds)
        self.assertEqual(
            split.audit(self.train, self.test, self.folds, log)["leaked"], 0)
        shifted = [dict(r) for r in self.test]
        shifted[0]["filed"] = (_filed(shifted[0])
                               - timedelta(days=180)).isoformat()
        report = split.audit(self.train, shifted, self.folds, log)
        self.assertGreaterEqual(report["leaked"], 1)

    def test_scaler_on_train_only(self):
        train_only = fit_log_from(self.train, self.folds)
        self.assertEqual(
            split.audit(self.train, self.test, self.folds,
                        train_only)["test_fit_calls"], 0)
        with_test = train_only + [{"step": "model",
                                   "rows": [len(self.train)]}]
        self.assertGreaterEqual(
            split.audit(self.train, self.test, self.folds,
                        with_test)["test_fit_calls"], 1)

    def test_reject_unknown_fit_step(self):
        log = fit_log_from(self.train, self.folds)
        log[0]["step"] = "unknown"
        with self.assertRaises(ValueError):
            split.audit(self.train, self.test, self.folds, log)

    def test_canary(self):
        for row in self.test:
            row["score"] = 999.0
            row["category"] = "AAA-AA"
        fit_log = fit_log_from(self.train, self.folds)
        self.assertEqual(
            split.audit(self.train, self.test, self.folds, fit_log),
            {"leaked": 0, "embargo_breaks": 0, "test_fit_calls": 0})


if __name__ == "__main__":
    unittest.main()
