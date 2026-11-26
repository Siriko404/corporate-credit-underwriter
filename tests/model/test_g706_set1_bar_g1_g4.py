import csv
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

_ROOT = Path(__file__).resolve().parents[2]
_SRC = str(_ROOT / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from crmodel import features, gate, infer, metrics, models, run_agency


class G706Set1BarG1G4Test(unittest.TestCase):
    def test_g1_shared_normalize_accounting_derives_ebit_and_current_only_debt(self):
        # Derived operating_income = pretax_income + interest_expense
        vals = {
            "pretax_income": 100.0,
            "interest_expense": 20.0,
            "debt_current": 50.0,
            "total_assets": 500.0,
            "revenue": 400.0,
        }
        norm = features.normalize_accounting(vals)
        self.assertEqual(norm["operating_income"], 120.0)
        self.assertEqual(norm["long_term_debt"], 0.0)
        s1 = features.set1([norm], None)
        self.assertAlmostEqual(s1["ltd_ta"], 0.0)
        self.assertAlmostEqual(s1["td_ta"], 0.1)
        # Train-serve parity: infer._current_values uses the same shared function
        facts = {"rows": [{"line": k, "value": v, "period_end": "2025-12-31"} for k, v in vals.items()]}
        cv = infer._current_values(facts, "2025-12-31")
        self.assertEqual(cv["operating_income"], 120.0)
        self.assertEqual(infer._critical_missing(cv), [])

    def test_w6_run_agency_build_fit_argv_defaults_to_set1(self):
        argv = run_agency.build_fit_argv(agency="sp", panel_path="p.csv", out_dir="out", dev=True)
        self.assertIn("--input-set", argv)
        idx = argv.index("--input-set")
        self.assertEqual(argv[idx + 1], "set1")

    def test_w6_temperature_calibrator_fits_on_val_only_and_improves_or_keeps_log_loss(self):
        rng = np.random.default_rng(7)
        y_val = np.array([3, 6, 9, 12, 15, 18] * 10, dtype=int)
        # Overconfident logits
        proba = np.full((len(y_val), 21), 1e-4)
        for i, y in enumerate(y_val):
            proba[i, y - 1] = 0.99 if i % 3 != 0 else 0.01
            if i % 3 == 0:
                proba[i, max(0, y - 4)] = 0.98
        proba /= proba.sum(axis=1, keepdims=True)
        before = metrics.scores(proba, y_val, y_val)["log_loss7"]
        cal = models.TemperatureCalibrator.fit(proba, y_val)
        after_p = cal.transform(proba)
        after = metrics.scores(after_p, y_val, y_val)["log_loss7"]
        self.assertTrue(np.allclose(after_p.sum(axis=1), 1.0, atol=1e-9))
        self.assertLessEqual(after, before + 1e-6)

    def test_w7_four_criterion_bar_pass_and_control_fail(self):
        base = {"F0": 0.10, "F_w1": 0.30, "cat_w1": 0.50, "log_loss7": 1.80, "brier7": 0.75,
                "ece10": 0.08, "auc_ig_hy": 0.5, "auc_weakest": 0.5}
        oprobit = {"F0": 0.25, "F_w1": 0.55, "cat_w1": 0.75, "log_loss7": 1.20, "brier7": 0.50,
                   "ece10": 0.07, "auc_ig_hy": 0.85, "auc_weakest": 0.80}
        good = {
            "F0": 0.35, "F_w1": 0.65, "cat_w1": 0.85,
            "log_loss7": 0.95, "brier7": 0.40, "ece10": 0.05,
            "auc_ig_hy": 0.91, "auc_weakest": 0.88,
        }
        res = gate.evaluate_bar("S&P", good, base, oprobit, chosen_name="rf")
        self.assertTrue(res["passed"])
        self.assertEqual(len(res["bar_sha256"]), 64)

        # Control: poor calibration fails bar
        bad_cal = {**good, "log_loss7": 2.10}
        res_bad = gate.evaluate_bar("S&P", bad_cal, base, oprobit, chosen_name="rf")
        self.assertFalse(res_bad["passed"])
        self.assertFalse(res_bad["criteria"]["calibration"]["pass"])

    def test_g4_version_mismatch_refused(self):
        mismatch = infer.check_versions({"scikit-learn": "0.0.0-fake"})
        self.assertIsNotNone(mismatch)
        self.assertIn("version mismatch", mismatch)
        self.assertIsNone(infer.check_versions(infer.runtime_versions()))


if __name__ == "__main__":
    unittest.main()
