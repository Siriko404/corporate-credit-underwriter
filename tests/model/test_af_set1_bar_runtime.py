"""A final (operator fixes AF1, AF2): fixed relative bar, validation-only calibration, fiscal-year means,
and the Amendment 2 run-time rule (grade from the latest fiscal year the licensed prices cover).

Synthetic data only: a seeded set1 panel and a seeded price file; no licensed value.
"""
import csv
import json
import math
import random
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for p in (str(_ROOT / "src"), str(_ROOT / "skills" / "credit-review" / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

from crmodel import build_panel, gate, grade_cli, infer, metrics, r2_fit  # noqa: E402
import model_gate  # noqa: E402

FIELDS = ["cik", "stock_key", "filing_date", "fiscal_year", "agency", "notch",
          "n_years", "disclosure", "coverage_1", "coverage_2", "coverage_3",
          "coverage_4", "op_margin", "ltd_ta", "td_ta", "size", "beta", "se",
          "missing_size", "missing_beta", "missing_se", "missing_inputs", "interest_proxy"]
CIK = "0009000001"


def _panel(path, firms=320):
    rng = random.Random("af-synth")
    rows = []
    for firm in range(firms):
        q = rng.gauss(0, 1)
        for i, fy in enumerate(range(2009, 2025)):
            qq = q + rng.gauss(0, 0.25)
            cov = max(0.0, math.exp(1.6 + 0.7 * qq + rng.gauss(0, 0.4)))
            ltd = min(0.95, max(0.0, 0.32 - 0.08 * qq + rng.gauss(0, 0.06)))
            rows.append({
                "cik": f"{9000000 + firm:010d}", "stock_key": str(80000 + firm),
                "filing_date": (date(fy + 1, 2, 1) + timedelta(days=rng.randrange(0, 90))).isoformat(),
                "fiscal_year": fy, "agency": "S&P",
                "notch": int(min(21, max(1, round(11 - 3.2 * qq + rng.gauss(0, 1.2))))),
                "n_years": min(i + 1, 3), "disclosure": "",
                "coverage_1": min(cov, 5.0), "coverage_2": min(max(cov - 5, 0), 5.0),
                "coverage_3": min(max(cov - 10, 0), 10.0), "coverage_4": max(0.0, cov - 20),
                "op_margin": 0.12 + 0.05 * qq + rng.gauss(0, 0.04), "ltd_ta": ltd,
                "td_ta": min(0.99, ltd + 0.04), "size": 8.0 + 1.1 * qq + rng.gauss(0, 0.6),
                "beta": max(0.05, 1.0 - 0.15 * qq + rng.gauss(0, 0.25)),
                "se": max(0.3, 1.0 - 0.2 * qq + rng.gauss(0, 0.2)),
                "missing_size": 0, "missing_beta": 0, "missing_se": 0, "missing_inputs": "",
                "interest_proxy": 0,
            })
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    means = {str(fy): {"beta": 1.1, "se": 0.019} for fy in range(2009, 2025)}
    Path(path).with_name("fy_means.json").write_text(json.dumps(means))


def _prices(path):
    rng = random.Random("af-prices")
    days, d = [], date(2023, 1, 2)
    while d <= date(2024, 12, 30):
        if d.weekday() < 5:
            days.append(d.isoformat())
        d += timedelta(days=1)
    index = [[day, rng.gauss(0.0004, 0.01)] for day in days]
    price, stock = 30.0, []
    for day, m in index:
        r = 1.1 * m + rng.gauss(0, 0.015)
        price *= 1 + r
        stock.append([day, r, round(price, 4), 50000.0])
    Path(path).mkdir(parents=True, exist_ok=True)
    (Path(path) / "prices.json").write_text(json.dumps({
        "stocks": {"80001": stock}, "index": index,
        "cpi_monthly": {f"{y}-{m:02d}": 300.0 + y - 2023 for y in (2023, 2024, 2025) for m in range(1, 13)},
        "links": {CIK: [["80001", "2000-01-01", "9999-12-31"]]},
    }))


def _facts(ends):
    rows = []
    for end in ends:
        for line, value in (("revenue", 900e6), ("operating_income", 120e6), ("interest_expense", 20e6),
                            ("dep_amort", 30e6), ("total_assets", 1500e6), ("debt_noncurrent", 400e6),
                            ("debt_current", 50e6), ("pretax_income", 100e6), ("net_income", 80e6)):
            rows.append({"line": line, "value": value, "period_end": end, "unit": "USD"})
    return {"fy_end": ends[0], "rows": rows, "cik": int(CIK)}


class BarTest(unittest.TestCase):
    S = {"cat_w1": 0.9, "log_loss7": 1.2, "auc_ig_hy": 0.85, "auc_weakest": 0.8, "F0": 0.2,
         "F_w1": 0.5, "brier7": 0.6, "ece10": 0.05}
    B = {"cat_w1": 0.8, "log_loss7": 1.5, "auc_ig_hy": 0.5, "auc_weakest": 0.5, "F0": 0.1,
         "F_w1": 0.3, "brier7": 0.7, "ece10": 0.08}
    OP = {"cat_w1": 0.85, "log_loss7": 1.3, "auc_ig_hy": 0.8, "auc_weakest": 0.7, "F0": 0.15,
          "F_w1": 0.45, "brier7": 0.65, "ece10": 0.06}

    def test_bar_is_v2_relative_and_passes_a_clear_case(self):
        bar, sha = gate.load_bar()
        self.assertEqual(bar["version"], "2.0")
        self.assertTrue(all(c["mode"] == "relative" for c in bar["criteria"].values()))
        r = gate.evaluate_bar("S&P", self.S, self.B, self.OP, chosen_name="random_forest")
        self.assertTrue(r["passed"], r)
        self.assertEqual(r["bar_sha256"], sha)

    def test_fails_closed_on_missing_scores(self):
        r = gate.evaluate_bar("S&P", self.S, self.B, None, chosen_name="random_forest")
        self.assertFalse(r["criteria"]["beat_comparators"]["pass"])
        no_brier = {k: v for k, v in self.S.items() if k != "brier7"}
        self.assertFalse(gate.evaluate_bar("S&P", no_brier, self.B, self.OP,
                                           chosen_name="random_forest")["criteria"]["calibration"]["pass"])

    def test_ece_is_relative_to_naive_and_auc_has_no_absolute_floor(self):
        worse_ece = dict(self.S, ece10=0.09)
        self.assertFalse(gate.evaluate_bar("S&P", worse_ece, self.B, self.OP,
                                           chosen_name="random_forest")["criteria"]["calibration"]["pass"])
        low_auc = dict(self.S, auc_ig_hy=0.81, auc_weakest=0.71)
        op_low = dict(self.OP, auc_ig_hy=0.6, auc_weakest=0.6)
        self.assertTrue(gate.evaluate_bar("S&P", dict(low_auc, auc_ig_hy=0.62), self.B, op_low,
                                          chosen_name="random_forest")["criteria"]["rank_ordering"]["pass"])

    def test_ordered_probit_chosen_is_not_compared_with_itself(self):
        r = gate.evaluate_bar("S&P", self.OP, self.B, self.OP, chosen_name="ordered_probit")
        self.assertTrue(r["criteria"]["beat_comparators"]["pass"], r)

    def test_naive_baseline_has_ece10(self):
        base = metrics.baseline([5, 5, 9, 12], [5, 9, 9, 12])
        self.assertIn("ece10", base)
        self.assertGreaterEqual(base["ece10"], 0.0)


class FyMeansTest(unittest.TestCase):
    def test_standardize_records_raw_means(self):
        rows = [{"fy": 2024, "set1": {"beta": 1.0, "se": 0.02}},
                {"fy": 2024, "set1": {"beta": 3.0, "se": 0.04}}]
        means = {}
        build_panel._standardize(rows, means)
        self.assertAlmostEqual(means["2024"]["beta"], 2.0)
        self.assertAlmostEqual(means["2024"]["se"], 0.03)
        self.assertAlmostEqual(rows[1]["set1"]["beta"], 1.5)


class Set1EndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        _panel(t / "panel.csv")
        _prices(t / "prices")
        cls.out = t / "fit"
        rc = r2_fit.main(["--panel", str(t / "panel.csv"), "--agency", "sp", "--out", str(cls.out),
                          "--input-set", "set1", "--lock-dir", str(t / "lock")])
        cls.rc = rc
        cls.prices = t / "prices"

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_fit_writes_bar_calibration_and_fy_means(self):
        self.assertEqual(self.rc, 0)
        bar = json.loads((self.out / "bar_result.json").read_text())
        self.assertEqual(bar["bar_sha256"], gate.load_bar()[1])
        self.assertIn(set(bar["criteria"]), [{"beat_comparators", "rank_ordering", "notch_accuracy", "calibration"}])
        sel = json.loads((self.out / "selection.json").read_text())
        self.assertEqual(set(sel["calibration"]), {"ordered_probit", "random_forest"})
        self.assertIn("Fixed bar (bar.json sha256", (self.out / "RESULTS-A.md").read_text())
        self.assertTrue((self.out / "fy_means.json").is_file())

    def _grade(self, ends):
        with tempfile.TemporaryDirectory() as tmp:
            fp, mp = Path(tmp) / "facts.json", Path(tmp) / "meta.json"
            fp.write_text(json.dumps(_facts(ends)))
            mp.write_text(json.dumps({"cik": int(CIK), "latest_fy_end": ends[0]}))
            return grade_cli.combine([grade_cli.run_grade(fp, mp, self.out, self.prices)])

    def test_current_filer_graded_as_of_latest_priced_fiscal_year(self):
        out = self._grade(["2025-12-31", "2024-12-31"])
        self.assertEqual(out["state"], "graded", out)
        self.assertIn("as of FY2024 (licensed market data ends 2024-12-30)", out["lines"][0])
        text = json.dumps(out)
        for forbidden in ('"size"', '"beta"', '"se"', "80001"):
            self.assertNotIn(forbidden, text)

    def test_no_priced_year_gives_the_true_reason(self):
        out = self._grade(["2025-12-31"])
        self.assertEqual(out["state"], "no price")
        self.assertEqual(out["reason"], "no licensed market data for any fiscal year to 2024")
        line = model_gate._dispatch(out, {"latest_fy_end": "2025-12-31"})["lines"][0]
        self.assertEqual(line, "Model grades: not computed for FY end 2025-12-31 "
                               "(no licensed market data for any fiscal year to 2024)")


if __name__ == "__main__":
    unittest.main()
