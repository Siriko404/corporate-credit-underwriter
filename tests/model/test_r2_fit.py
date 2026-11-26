"""Synthetic tests for the R2 fit runner (Set 1 panel, accounting-only default input set, three models)."""
import csv
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import numpy as np  # noqa: F401
except ImportError:
    raise unittest.SkipTest("model deps absent")

_ROOT = Path(__file__).resolve().parents[2]
for _part in ("src", "skills/credit-review/tools"):
    _path = str(_ROOT / _part)
    if _path not in sys.path:
        sys.path.insert(0, _path)

import joblib  # noqa: E402
from crmodel import infer, lock, r2_fit  # noqa: E402

AGENCY = "S&P"
CLI_AGENCY = "sp"
YEARS = tuple(range(2013, 2021))
SPLIT_YEAR = 2018
FIRMS = 120
EARLY_FIRMS = 40
NOTCHES = (2, 6, 9, 12, 15, 18, 20)
FEATURES = r2_fit._FEATURE_SETS["set1"]
ACCT = r2_fit._FEATURE_SETS["acct"]
PANEL_FIELDS = [
    "cik", "stock_key", "filing_date", "fiscal_year", "agency", "notch",
    *FEATURES, "missing_size", "missing_beta", "missing_se", "missing_inputs",
]


def _clip(value, low, high):
    return max(low, min(value, high))


def _panel_rows():
    import random

    rng = random.Random(20261125)
    base = dt.date(2000, 1, 1)
    rows = []
    for year in YEARS:
        firms = EARLY_FIRMS if year < 2015 else FIRMS
        for firm in range(firms):
            level = (firm % 7) / 6.0
            cat = firm % 7
            if rng.random() < 0.08:
                cat = _clip(cat + rng.choice((-1, 1)), 0, 6)
            noise = rng.gauss(0.0, 1.0)
            coverage = 1.0 + 6.0 * level + 0.2 * noise
            values = {
                "coverage_1": min(coverage, 5.0),
                "coverage_2": _clip(coverage - 5.0, 0.0, 5.0),
                "coverage_3": _clip(coverage - 10.0, 0.0, 10.0),
                "coverage_4": max(0.0, coverage - 20.0),
                "op_margin": 0.02 + 0.25 * level + 0.01 * noise,
                "ltd_ta": 0.65 - 0.40 * level + 0.02 * noise,
                "td_ta": 0.75 - 0.45 * level + 0.02 * noise,
                "size": 3.0 + 4.0 * level + 0.1 * noise,
                "beta": 1.4 - 0.6 * level + 0.05 * noise,
                "se": 0.05 + 0.02 * level + 0.002 * abs(noise),
            }
            missing = ""
            if (firm * 7 + year) % 53 == 0:
                values["op_margin"] = None
                missing = "op_margin"
            cik = f"{1000000 + firm:010d}"
            filed = base + dt.timedelta(days=(year - YEARS[0]) * 400 + firm % 5)
            row = {
                "cik": cik,
                "stock_key": str(10001 + firm),
                "filing_date": filed.isoformat(),
                "fiscal_year": str(year),
                "agency": AGENCY,
                "notch": str(NOTCHES[cat]),
                "missing_size": int(values["size"] is None),
                "missing_beta": int(values["beta"] is None),
                "missing_se": int(values["se"] is None),
                "missing_inputs": missing,
            }
            for name in FEATURES:
                value = values[name]
                row[name] = "" if value is None else repr(float(value))
            rows.append(row)
    return rows


def _write_panel(path, rows):
    with Path(path).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=PANEL_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _run(panel, out, slice_mode=False, lock_dir=None, extra=()):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(_ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    command = [
        sys.executable, "-m", "crmodel.r2_fit",
        "--panel", str(panel), "--agency", CLI_AGENCY, "--out", str(out),
    ]
    if slice_mode:
        command.append("--slice")
    else:
        target_lock = lock_dir if lock_dir is not None else Path(out)
        command.extend(["--lock-dir", str(target_lock)])
    command.extend(extra)
    return subprocess.run(
        command, cwd=_ROOT, env=env, text=True, capture_output=True)


def _write_json(path, payload):
    Path(path).write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


_SET1_TAGS = {
    "revenue": ("Revenues", 900),
    "operating_income": ("OperatingIncomeLoss", 120),
    "dep_amort": ("DepreciationAndAmortization", 40),
    "interest_expense": ("InterestExpense", 20),
    "total_assets": ("Assets", 1000),
    "debt_current": ("LongTermDebtCurrent", 120),
    "debt_noncurrent": ("LongTermDebtNoncurrent", 240),
    "short_term_borrowings": ("ShortTermBorrowings", 40),
    "total_equity": ("StockholdersEquity", 400),
}
_FLOW = {"revenue", "operating_income", "dep_amort", "interest_expense"}


def _facts(cik, fy, end):
    doc = {"cik": int(cik), "entityName": "SYNTH", "us-gaap": {}}
    for line, (tag, value) in _SET1_TAGS.items():
        fact = {
            "end": end, "val": value, "accn": "0000000001-26-000001",
            "filed": f"{fy + 1}-02-20",
        }
        if line in _FLOW:
            fact["start"] = f"{fy}-01-01"
        units = doc["us-gaap"].setdefault(tag, {}).setdefault("units", {})
        units.setdefault("USD", []).append(fact)
    rules = json.loads(
        (_ROOT / "skills/credit-review/data/tag_rules.json").read_text(
            encoding="utf-8"))
    import spread
    return spread.build(doc, dt.date.fromisoformat(end),
                        "0000000001-26-000001", rules)


def _prices(root, stock_key, end):
    price_dir = Path(root) / "prices"
    price_dir.mkdir()
    last = dt.date.fromisoformat(end)
    days = [last - dt.timedelta(days=260 - index) for index in range(260)]
    payload = {
        "stocks": {
            int(stock_key): [[day.isoformat(), 0.0005, 10.0, 100.0] for day in days],
        },
        "index": [
            [day.isoformat(), 0.0004 if index % 2 else 0.0006]
            for index, day in enumerate(days)
        ],
        "cpi": {int(end[:4]): 250.0},
    }
    _write_json(price_dir / "prices.json", payload)
    return price_dir


class FullFitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)
        cls.root = Path(cls.tmp)
        cls.panel = cls.root / "panel.csv"
        cls.rows = _panel_rows()
        _write_panel(cls.panel, cls.rows)
        cls.out = cls.root / "model"
        cls.proc = _run(cls.panel, cls.out)
        if cls.proc.returncode != 0:
            raise AssertionError(cls.proc.stdout + cls.proc.stderr)

    def _payload(self, name):
        return json.loads((self.out / name).read_text(encoding="utf-8"))

    def test_exit_zero_and_required_layout(self):
        self.assertEqual(self.proc.returncode, 0, self.proc.stderr)
        for name in ("results_a.json", "scores.json", "timing.json",
                     "train_medians.json", "ranges.json", "cik_permno.json",
                     "lock.json", "split.json", "scale.json"):
            self.assertTrue((self.out / name).is_file(), name)
        self.assertEqual(len(list((self.out / "models").glob("*.joblib"))), 3)
        self.assertEqual(lock.verify(self.out)["commit"].__len__(), 40)

    def test_model_chosen_on_validation_year_before_test(self):
        scores = self._payload("scores.json")
        self.assertEqual(scores["split_year"], SPLIT_YEAR)
        selection = scores["selection"]
        self.assertEqual(selection["val_window"], f"{SPLIT_YEAR}-{SPLIT_YEAR}")
        self.assertLess(int(selection["train_window"].split("-")[-1]), SPLIT_YEAR)
        self.assertEqual(set(selection["scores"]), {"ordered_probit", "random_forest"})
        self.assertEqual(scores["selected"]["model"], selection["selected"])
        # the choice is written to split.json, which exists before the lock and the test read
        split_payload = self._payload("split.json")
        self.assertEqual(split_payload["selection"]["selected"], selection["selected"])
        self.assertEqual(split_payload["input_set"], "acct")
        self.assertEqual(scores["audit"]["leaked"], 0)
        self.assertEqual(scores["audit"]["test_fit_calls"], 0)
        self.assertEqual(self._payload("timing.json")["stages"]["test_read"]["rows"],
                         (len(YEARS) - YEARS.index(SPLIT_YEAR) - 1) * FIRMS)
        self.assertIn("test_pass", scores)

    def test_artifacts_use_default_parameters_and_feature_order(self):
        for name in ("baseline", "ordered_probit", "random_forest"):
            payload = joblib.load(
                self.out / "models" / f"{AGENCY}_{name}_acct.joblib")
            self.assertEqual(payload["features"], list(ACCT))
            self.assertNotIn("size", payload["train_medians"])
            self.assertEqual(payload["train_medians"]["td_ta"],
                             self._payload("train_medians.json")["td_ta"])
            if name == "ordered_probit":
                self.assertEqual(payload["model"].params, {})
            if name == "random_forest":
                self.assertEqual(payload["model"].params, {
                    "n_estimators": 300,
                    "max_features": "sqrt",
                    "min_samples_leaf": 1,
                    "random_state": 0,
                })
            if name == "baseline":
                self.assertEqual(payload["model"].params, {})

    def test_test_labels_are_not_in_training_windows(self):
        scores = self._payload("scores.json")
        for name in ("baseline", "ordered_probit", "random_forest"):
            window = scores["test"][name]["train_window"].split("-")
            self.assertLessEqual(int(window[-1]), SPLIT_YEAR)
            self.assertLessEqual(int(window[1]), SPLIT_YEAR)
            tested = scores["test"][name].get("scores")
            self.assertIsInstance(tested, dict)
        coverage = scores["coverage"]
        self.assertEqual(coverage["test_n"], (len(YEARS) - YEARS.index(SPLIT_YEAR) - 1) * FIRMS)

    def test_results_select_one_model_and_export_rows(self):
        payload = self._payload("results_a.json")
        self.assertEqual(payload["selected"]["set"], "acct")
        self.assertIn(payload["selected"]["model"],
                      ("ordered_probit", "random_forest"))
        self.assertEqual(len(payload["scores"]), 3)
        selected = [row for row in payload["scores"] if row["selected"]]
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["model"], payload["selected"]["model"])

    def test_scores_and_timing_have_all_models_and_stages(self):
        scores = self._payload("scores.json")
        self.assertEqual(set(scores["test"]),
                         {"baseline", "ordered_probit", "random_forest"})
        timing = self._payload("timing.json")
        self.assertEqual(timing["rows"], len(self.rows))
        for stage in ("read", "select", "coverage", "fit", "lock", "test_read",
                      "test", "write"):
            self.assertIn(stage, timing["stages"])
            self.assertIn("seconds", timing["stages"][stage])
            self.assertIn("rows", timing["stages"][stage])

    def test_second_test_read_refused(self):
        self.assertEqual(len(list(self.out.glob("test_read_*.json"))), 1)
        second = _run(self.panel, self.out)
        self.assertNotEqual(second.returncode, 0)
        combined = (second.stdout + second.stderr).casefold()
        self.assertIn("already read", combined)

    def test_consume_test_refuses_second_call(self):
        with self.assertRaises(r2_fit.TestAlreadyRead):
            r2_fit._consume_test(self.out, self.panel, AGENCY, SPLIT_YEAR, lock_dir=self.out)

    def test_model_dir_round_trips_through_infer(self):
        first = self.rows[0]
        cik = first["cik"]
        stock_key = first["stock_key"]
        end = "2025-12-31"
        facts = _facts(cik, 2025, end)
        meta = {"cik": cik, "fy": 2025, "fy_end": end}
        env = {"CREDIT_REVIEW_MODEL_DIR": str(self.out),
               "CREDIT_REVIEW_PRICE_DIR": str(_prices(self.root, stock_key, end))}
        result = infer.grade(facts, meta, self.out, env)
        self.assertEqual(result["state"], "graded", result["lines"])
        self.assertEqual(len(result["grades"]), 1)
        grade = result["grades"][0]
        self.assertEqual(grade["agency"], AGENCY)
        self.assertTrue(1 <= grade["notch"] <= 21)
        self.assertTrue(any("Model grades: S&P predicted" in line
                            for line in result["lines"]))
        mapping = self._payload("cik_permno.json")
        self.assertEqual(mapping[cik], stock_key)


class GradeWithoutPricesTest(unittest.TestCase):
    """M4: the accounting-only model grades a current filer with no price data at all."""

    def test_acct_model_grades_without_price_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = _panel_rows()
            panel = root / "panel.csv"
            _write_panel(panel, rows)
            out = root / "model"
            proc = _run(panel, out)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            first = rows[0]
            end = "2025-12-31"
            facts = _facts(first["cik"], 2025, end)
            meta = {"cik": first["cik"], "fy": 2025, "fy_end": end}
            result = infer.grade(facts, meta, out, {"CREDIT_REVIEW_MODEL_DIR": str(out)})
            self.assertEqual(result["state"], "graded", result["lines"])
            self.assertFalse(any("no licensed price data" in line for line in result["lines"]))


class Set1OptionTest(unittest.TestCase):
    def test_set1_still_selectable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            panel = root / "panel.csv"
            _write_panel(panel, _panel_rows())
            out = root / "model"
            proc = _run(panel, out, extra=("--input-set", "set1"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(len(list((out / "models").glob("*_set1.joblib"))), 3)


class FilingOverlapTest(unittest.TestCase):
    """M1: a late FY split-year filing after an early FY split+1 filing no longer stops the run."""

    def test_overlap_purged_and_no_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = _panel_rows()
            first_test = min(dt.date.fromisoformat(r["filing_date"]) for r in rows
                             if int(r["fiscal_year"]) > SPLIT_YEAR)
            late = [r for r in rows if int(r["fiscal_year"]) == SPLIT_YEAR][:3]
            for row in late:
                row["filing_date"] = (first_test + dt.timedelta(days=30)).isoformat()
            panel = root / "panel.csv"
            _write_panel(panel, rows)
            with self.assertRaises(AssertionError):
                r2_fit.split.temporal(
                    [{"fy": int(r["fiscal_year"]), "filed": r["filing_date"]} for r in rows],
                    SPLIT_YEAR)
            out = root / "model"
            proc = _run(panel, out)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            split_payload = json.loads((out / "split.json").read_text(encoding="utf-8"))
            self.assertEqual(split_payload["purged_train_rows"], 3)
            scores = json.loads((out / "scores.json").read_text(encoding="utf-8"))
            self.assertEqual(scores["audit"]["leaked"], 0)


class LabelEndTest(unittest.TestCase):
    """M6: rows filed after the agency's last label date are dropped from every window."""

    def test_rows_after_label_end_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = _panel_rows()
            panel = root / "panel.csv"
            _write_panel(panel, rows)
            filed = sorted({dt.date.fromisoformat(r["filing_date"]) for r in rows
                            if int(r["fiscal_year"]) == YEARS[-1]})
            cut = filed[-2]  # drops the last filing date only; test rows stay above the floor
            after = sum(1 for r in rows if dt.date.fromisoformat(r["filing_date"]) > cut)
            self.assertGreater(after, 0)
            out = root / "model"
            proc = _run(panel, out, extra=("--label-end", cut.isoformat()))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn(f"dropped {after} rows filed after it", proc.stderr)
            timing = json.loads((out / "timing.json").read_text(encoding="utf-8"))
            self.assertEqual(timing["stages"]["test_read"]["rows"],
                             (len(YEARS) - YEARS.index(SPLIT_YEAR) - 1) * FIRMS - after)


class SliceTest(unittest.TestCase):
    def test_slice_marker_and_no_results_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = [dict(row) for row in _panel_rows()
                    if int(row["fiscal_year"]) <= 2015]
            panel = root / "panel.csv"
            _write_panel(panel, rows)
            out = root / "slice"
            proc = _run(panel, out, slice_mode=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("slice: not a result", proc.stdout)
            scores = json.loads((out / "scores.json").read_text(encoding="utf-8"))
            self.assertEqual(scores["slice"], "slice: not a result")
            timing = json.loads((out / "timing.json").read_text(encoding="utf-8"))
            self.assertEqual(timing["slice"], "slice: not a result")
            payload = json.loads(
                (out / "results_a.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["slice"], "slice: not a result")
            self.assertFalse((out / "RESULTS-A.md").exists())
            self.assertFalse((out / "test_read.json").exists())
            self.assertEqual(len(list((out / "models").glob("*.joblib"))), 3)
            first = rows[0]
            end = "2025-12-31"
            facts = _facts(first["cik"], 2025, end)
            meta = {"cik": first["cik"], "fy": 2025, "fy_end": end}
            env = {
                "CREDIT_REVIEW_MODEL_DIR": str(out),
                "CREDIT_REVIEW_PRICE_DIR": str(
                    _prices(root, first["stock_key"], end)),
            }
            result = infer.grade(facts, meta, out, env)
            self.assertEqual(result["state"], "graded", result["lines"])
            self.assertEqual(result["grades"][0]["agency"], AGENCY)


class BelowMinimumsTest(unittest.TestCase):
    def test_exit_three_with_coverage_report_and_timing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = [dict(row) for row in _panel_rows()
                    if int(row["fiscal_year"]) <= 2014]
            panel = root / "panel.csv"
            _write_panel(panel, rows)
            out = root / "below"
            proc = _run(panel, out)
            self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
            coverage = json.loads(
                (out / "coverage.json").read_text(encoding="utf-8"))
            self.assertFalse(coverage["ok"])
            self.assertIsNone(coverage["split_year"])
            self.assertIn("minimums", coverage)
            timing = json.loads((out / "timing.json").read_text(encoding="utf-8"))
            self.assertEqual(timing["rows"], len(rows))
            self.assertFalse((out / "test_read.json").exists())
            self.assertFalse((out / "results_a.json").exists())
            self.assertIn("below minimums",
                          (out / "RESULTS-A.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
