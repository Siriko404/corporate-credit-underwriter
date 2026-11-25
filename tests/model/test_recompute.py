import csv
import io
import json
import math
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

try:
    import numpy as np
except ImportError:
    raise unittest.SkipTest("model deps absent")

_HERE = Path(__file__).resolve()
_ROOT = _HERE.parents[2]
_SRC = str(_ROOT / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

import joblib
from sklearn.ensemble import BaggingClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

from crmodel import lock, metrics, models, results
from tests import _evidence, recompute_oos


def _score_row(scores, baseline=None, **extra):
    row = {"scores": scores}
    if baseline is not None:
        row["baseline"] = baseline
    row.update(extra)
    return row


def _write_predictions(path, rows, proba):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["cik", "fy", "agency", "notch_pred"] + [f"p{i}" for i in range(1, 22)])
        for row, vector in zip(rows, proba):
            writer.writerow([
                row["cik"], row["fy"], row["agency"], int(np.argmax(vector)) + 1,
                *[repr(float(value)) for value in vector],
            ])


def _build_case(root):
    model_dir = root / "model"
    (model_dir / "models").mkdir(parents=True)
    rng = np.random.default_rng(6)
    x = rng.normal(size=(120, 2))
    y = np.where(x[:, 0] + 0.5 * x[:, 1] > 0, 15, 9)
    scaler = StandardScaler().fit(x)
    estimator = BaggingClassifier(
        estimator=DecisionTreeClassifier(random_state=0),
        n_estimators=1,
        bootstrap=False,
        random_state=0,
        n_jobs=1,
    ).fit(scaler.transform(x), y)
    fitted = models.BaggedTrees(
        {"n_estimators": 1, "max_depth": None}, y, estimator, scaler)

    panel = []
    for i, (features, notch) in enumerate(zip(x, y)):
        panel.append({
            "cik": f"{1000000 + i:010d}",
            "fy": 2015 + i % 5,
            "agency": "S&P",
            "notch": int(notch),
        })
    test_rows = []
    for i in range(100):
        test_rows.append({
            "cik": f"{1000000 + i:010d}",
            "fy": 2020 + i % 2,
            "agency": "S&P",
            "f1": repr(float(x[i, 0])),
            "f2": repr(float(x[i, 1])),
        })
        panel.append({
            "cik": test_rows[-1]["cik"],
            "fy": test_rows[-1]["fy"],
            "agency": "S&P",
            "notch": int(y[i]),
        })
    panel_path = root / "panel.json"
    panel_path.write_text(json.dumps(panel) + "\n", encoding="utf-8")
    test_matrix = root / "test_matrix.csv"
    with test_matrix.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["cik", "fy", "agency", "f1", "f2"], lineterminator="\n")
        writer.writeheader()
        writer.writerows(test_rows)

    artifact = model_dir / "models" / "S&P_bagged_trees_set1.joblib"
    joblib.dump({
        "model": fitted,
        "features": ["f1", "f2"],
        "train_y": y.tolist(),
    }, artifact)
    baseline = models.Baseline.fit(x, y)
    baseline_artifact = model_dir / "models" / "S&P_baseline_set1.joblib"
    joblib.dump({"model": baseline, "features": ["f1", "f2"], "train_y": y.tolist()}, baseline_artifact)
    (model_dir / "train_medians.json").write_text(
        json.dumps({"f1": 0.0, "f2": 0.0}, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    (model_dir / "ranges.json").write_text(
        json.dumps({"f1": [-2.0, 2.0], "f2": [-2.0, 2.0]}, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    (model_dir / "cik_permno.json").write_text("{}\n", encoding="utf-8")
    lock.record("a" * 40, panel_path, [artifact, baseline_artifact], model_dir / "lock.json")

    proba = fitted.predict_proba(x[:100])
    score = metrics.scores(proba, y[:100], y)
    base = metrics.baseline(y, y[:100])
    all_scores = {
        ("S&P", "bagged_trees", "set1"): _score_row(
            score, base, n=100, train_window="2015-2019", test_window="2020-2021"),
        ("S&P", "baseline", "set1"): _score_row(
            base, n=100, train_window="2015-2019", test_window="2020-2021"),
    }
    results_json = model_dir / "results_a.json"
    results_md = root / "docs" / "RESULTS-A.md"
    results.export(all_scores, ("bagged_trees", "set1"), results_json, results_md)
    preds_csv = root / "preds.csv"
    _write_predictions(preds_csv, test_rows, proba)
    return {
        "model_dir": model_dir,
        "test_matrix": test_matrix,
        "results_json": results_json,
        "preds_csv": preds_csv,
        "results_md": results_md,
        "score": score,
        "baseline": base,
        "test_rows": test_rows,
        "proba": proba,
    }


class LockTest(unittest.TestCase):
    def test_record_and_verify_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            panel = root / "panel.json"
            panel.write_text("[]\n", encoding="utf-8")
            model = root / "model.joblib"
            model.write_bytes(b"synthetic model")
            out = root / "model" / "lock.json"
            recorded = lock.record("b" * 40, panel, [model], out)
            self.assertEqual(recorded["commit"], "b" * 40)
            self.assertEqual(recorded["panel"]["path"], "../panel.json")
            self.assertEqual(recorded["models"][0]["path"], "../model.joblib")
            self.assertEqual(lock.verify(out.parent), recorded)
            self.assertEqual(out.read_bytes(), (
                json.dumps(recorded, indent=2, sort_keys=True) + "\n").encode("utf-8"))

    def test_missing_lock_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(lock.LockMissing):
                lock.verify(Path(tmp))

    def test_changed_panel_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            panel = root / "panel.json"
            panel.write_text("[]\n", encoding="utf-8")
            out = root / "model" / "lock.json"
            lock.record("c" * 40, panel, [], out)
            panel.write_text("[1]\n", encoding="utf-8")
            with self.assertRaises(lock.LockMissing):
                lock.verify(out.parent)

    def test_changed_model_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            panel = root / "panel.json"
            panel.write_text("[]\n", encoding="utf-8")
            model = root / "model.joblib"
            model.write_bytes(b"first")
            out = root / "model" / "lock.json"
            lock.record("d" * 40, panel, [model], out)
            model.write_bytes(b"second")
            with self.assertRaises(lock.LockMissing):
                lock.verify(out.parent)


class ResultsTest(unittest.TestCase):
    def test_results_md_aggregate_only(self):
        score = {
            "F0": 0.8, "DC": 0.1, "ADC": 1.1, "stdY": 2.0,
            "cat_exact": 0.9, "cat_w1": 0.9, "off2plus": 0.1,
            "log_loss7": 0.2, "ece10": 0.1, "ccc_ratio": 1.0,
            "base_log_loss": 1.4,
            "F_table": {str(i): 0.8 if i == 0 else 0.0 for i in range(-20, 21)},
        }
        baseline = {"F0": 0.3, "cat_exact": 0.4, "cat_w1": 0.5, "ADC": 4.5, "off2plus": 0.5}
        all_scores = {}
        for agency in ("S&P", "Fitch"):
            for model in ("baseline", "bagged_trees", "random_forest"):
                for input_set in ("set1", "set2"):
                    value = baseline if model == "baseline" else score
                    all_scores[(agency, model, input_set)] = _score_row(
                        value, None if model == "baseline" else baseline,
                        firm_ids=["Firm Secret"], ciks=["0000000123"], rows=[{"cik": "0000000123"}])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path_json = root / "private" / "results_a.json"
            path_md = root / "docs" / "RESULTS-A.md"
            results.export(all_scores, ("bagged_trees", "set1"), path_json, path_md)
            payload = json.loads(path_json.read_text(encoding="utf-8"))
            markdown = path_md.read_text(encoding="utf-8")
            self.assertEqual(payload["selected"], {"model": "bagged_trees", "set": "set1"})
            self.assertEqual(len(payload["scores"]), 12)
            self.assertEqual(sum(row["selected"] for row in payload["scores"]), 2)
            self.assertIn("Selected pair: bagged_trees / set1", markdown)
            self.assertEqual(sum(line.startswith("| S&P |") or line.startswith("| Fitch |") for line in markdown.splitlines()), 12)
            for forbidden in ("Firm Secret", "0000000123", "firm_ids", "ciks", "rows"):
                self.assertNotIn(forbidden, path_json.read_text(encoding="utf-8"))
                self.assertNotIn(forbidden, markdown)
            self.assertNotIn("\r", path_json.read_text(encoding="utf-8"))
            self.assertNotIn("\r", markdown)


class RecomputeTest(unittest.TestCase):
    def test_lock_required_before_test_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(lock.LockMissing):
                recompute_oos.main(
                    root / "model", root / "does-not-exist.csv", root / "results.json",
                    root / "preds.csv", root / "results.md")

    def test_synthetic_end_to_end_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            case = _build_case(Path(tmp))
            self.assertEqual(case["score"]["F0"], 1.0)
            self.assertEqual(case["score"]["ADC"], 0.0)
            self.assertLessEqual(case["score"]["off2plus"], case["baseline"]["off2plus"])
            command = [
                sys.executable, str(_ROOT / "tests" / "recompute_oos.py"),
                str(case["model_dir"]), str(case["test_matrix"]), str(case["results_json"]),
                str(case["preds_csv"]), str(case["results_md"]),
            ]
            completed = subprocess.run(command, cwd=_ROOT, text=True, capture_output=True)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            self.assertEqual(completed.stderr, "")
            _evidence.write("mod05_oos_recompute.json", {
                "exit_code": completed.returncode,
                "metrics_match": True,
                "predictions_bit_for_bit": True,
                "off2plus": case["score"]["off2plus"],
                "baseline_off2plus": case["baseline"]["off2plus"],
            })

    def test_altered_one_percent_predictions_exit_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            case = _build_case(Path(tmp))
            with case["preds_csv"].open(encoding="utf-8", newline="") as handle:
                rows = list(csv.reader(handle))
            value = float(rows[1][4])
            rows[1][4] = repr(math.nextafter(value, math.inf))
            altered = Path(tmp) / "altered.csv"
            with altered.open("w", encoding="utf-8", newline="") as handle:
                csv.writer(handle, lineterminator="\n").writerows(rows)
            with redirect_stderr(io.StringIO()):
                code = recompute_oos.main(
                    case["model_dir"], case["test_matrix"], case["results_json"],
                    altered, case["results_md"])
            self.assertNotEqual(code, 0)

    def test_changed_results_table_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            case = _build_case(Path(tmp))
            lines = case["results_md"].read_text(encoding="utf-8").splitlines()
            header = next(line for line in lines if line.startswith("| Agency |"))
            columns = [cell.strip() for cell in header.strip("|").split("|")]
            adc_index = columns.index("ADC")
            for i, line in enumerate(lines):
                if line.startswith("| S&P | bagged_trees | set1 | yes |"):
                    cells = line.strip("|").split("|")
                    cells[adc_index] = " 9.0 "
                    lines[i] = "|" + "|".join(cells) + "|"
                    break
            else:
                self.fail("selected results row missing")
            case["results_md"].write_text("\n".join(lines) + "\n", encoding="utf-8")
            with redirect_stderr(io.StringIO()):
                code = recompute_oos.main(
                    case["model_dir"], case["test_matrix"], case["results_json"],
                    case["preds_csv"], case["results_md"])
            self.assertNotEqual(code, 0)

if __name__ == "__main__":
    unittest.main()
