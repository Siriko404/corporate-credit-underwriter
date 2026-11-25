"""Independently reload a locked model and verify frozen OOS outputs."""
from __future__ import annotations

import csv
import json
import math
import re
import struct
import sys
from collections import defaultdict
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SRC = str(_ROOT / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from crmodel import lock, metrics

import joblib
import numpy as np

ID_FIELDS = ("cik", "fy", "agency")
TARGET_FIELDS = ("notch", "notch_true", "y_true", "y")
TOLERANCE = 1e-4
SCORE_KEYS = (
    "F0", "DC", "ADC", "stdY", "cat_exact", "cat_w1", "off2plus",
    "log_loss7", "ece10", "ccc_ratio", "base_log_loss",
)
BASELINE_KEYS = ("F0", "cat_exact", "cat_w1", "ADC", "off2plus", "log_loss7")
MD_KEYS = {
    "F(0)": "F0", "DC": "DC", "ADC": "ADC", "std(Y)": "stdY",
    "Category exact": "cat_exact", "Category within one": "cat_w1",
    "Off-by-two+": "off2plus", "Log loss": "log_loss7", "ECE": "ece10",
    "CCC ratio": "ccc_ratio", "Baseline log loss": "base_log_loss",
    "Baseline off-by-two+": "baseline_off2plus",
}


def _key(row):
    return (str(row["cik"]), int(row["fy"]), str(row["agency"]))


def _notch(value):
    notch = int(value)
    if not 1 <= notch <= 21:
        raise ValueError("notch outside 1..21")
    return notch


def _panel_rows(path):
    path = Path(path)
    if path.suffix.lower() == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            payload = payload.get("panel", payload.get("rows", [payload]))
        return list(payload)
    if path.suffix.lower() == ".jsonl":
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))
    raise ValueError(f"unsupported panel format: {path.suffix}")


def _labels(rows, target):
    if target:
        return {_key(row): _notch(row[target]) for row in rows}
    return None


def _artifact_path(model_dir, agency, model, input_set):
    exact = model_dir / "models" / f"{agency}_{model}_{input_set}.joblib"
    if exact.is_file():
        return exact
    safe_agency = re.sub(r"[^A-Za-z0-9]+", "_", agency).strip("_")
    alternate = model_dir / "models" / f"{safe_agency}_{model}_{input_set}.joblib"
    if alternate.is_file():
        return alternate
    raise FileNotFoundError(exact)


def _load_artifact(path):
    payload = joblib.load(path)
    if isinstance(payload, dict):
        model = payload.get("model", payload.get("estimator"))
        if model is None:
            raise ValueError("artifact has no model")
        return model, payload.get("features"), payload.get("train_y"), payload.get("train_medians")
    return payload, None, None, None


def _probabilities(model, x):
    raw = np.asarray(model.predict_proba(x), dtype=float)
    if raw.shape != (len(x), 21):
        classes = getattr(model, "classes_", None)
        if classes is None or raw.shape != (len(x), len(classes)):
            raise ValueError("model did not return 21 notch probabilities")
        expanded = np.zeros((len(x), 21), dtype=float)
        for column, notch in enumerate(classes):
            expanded[:, int(notch) - 1] = raw[:, column]
        raw = expanded
    if not np.isfinite(raw).all() or (raw < 0).any():
        raise ValueError("invalid model probabilities")
    if not np.allclose(raw.sum(axis=1), 1.0, rtol=0, atol=1e-9):
        raise ValueError("model probabilities do not sum to one")
    return raw


def _median_map(medians, agency, input_set, features, embedded=None):
    out = {}
    containers = [medians]
    if isinstance(medians, dict):
        containers.extend([medians.get(agency), medians.get(input_set)])
        agency_value = medians.get(agency)
        if isinstance(agency_value, dict):
            containers.append(agency_value.get(input_set))
        set_value = medians.get(input_set)
        if isinstance(set_value, dict):
            containers.append(set_value.get(agency))
    if isinstance(embedded, dict):
        containers.append(embedded)
    for container in containers:
        if isinstance(container, dict):
            for feature in features:
                if feature in container and container[feature] is not None:
                    out[feature] = float(container[feature])
    return out


def _feature_matrix(rows, features, medians):
    values = []
    for row in rows:
        vector = []
        for feature in features:
            raw = row.get(feature, "")
            value = float(raw) if raw not in (None, "") else math.nan
            if math.isnan(value):
                if feature not in medians:
                    raise ValueError(f"missing feature without training median: {feature}")
                value = medians[feature]
            vector.append(value)
        values.append(vector)
    matrix = np.asarray(values, dtype=float)
    if not np.isfinite(matrix).all():
        raise ValueError("non-finite model inputs")
    return matrix


def _read_predictions(path):
    expected = ["cik", "fy", "agency", "notch_pred"] + [f"p{i}" for i in range(1, 22)]
    with Path(path).open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != expected:
            raise ValueError("predictions CSV header does not match the frozen contract")
        rows = list(reader)
    output = {}
    for row in rows:
        key = _key(row)
        if key in output:
            raise ValueError("duplicate prediction key")
        output[key] = (
            _notch(row["notch_pred"]),
            [struct.pack("!d", float(row[f"p{i}"])) for i in range(1, 22)],
        )
    return output


def _compare_predictions(saved, rows, probabilities):
    computed = {
        _key(row): (int(np.argmax(vector)) + 1, [struct.pack("!d", float(value)) for value in vector])
        for row, vector in zip(rows, probabilities)
    }
    if saved.keys() != computed.keys():
        raise ValueError("prediction keys differ from the frozen test matrix")
    for key, (notch, bits) in computed.items():
        saved_notch, saved_bits = saved[key]
        if notch != saved_notch:
            raise ValueError("predicted notch differs from the frozen CSV")
        if bits != saved_bits:
            raise ValueError("predicted probabilities differ from the frozen CSV")


def _close(actual, expected, label):
    if actual is None or expected is None:
        if actual is not expected:
            raise ValueError(f"metric differs: {label}")
        return
    if not math.isclose(float(actual), float(expected), rel_tol=0, abs_tol=TOLERANCE):
        raise ValueError(f"metric differs: {label}")


def _compare_scores(actual, expected, label):
    for key in SCORE_KEYS:
        if key not in expected:
            raise ValueError(f"results JSON lacks metric: {key}")
        _close(actual[key], expected[key], f"{label}.{key}")
    expected_table = expected.get("F_table")
    if expected_table is not None:
        for notch in range(-20, 21):
            _close(actual["F_table"][notch], expected_table[str(notch)], f"{label}.F_table[{notch}]")


def _compare_baseline(actual, expected, label):
    for key in BASELINE_KEYS:
        if key in expected:
            _close(actual[key], expected[key], f"{label}.{key}")


def _markdown_rows(path):
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    header = next((line for line in lines if line.startswith("| Agency |")), None)
    if header is None:
        raise ValueError("results markdown has no score table")
    columns = [cell.strip() for cell in header.strip("|").split("|")]
    output = []
    for line in lines[lines.index(header) + 2:]:
        if not line.startswith("|"):
            break
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) != len(columns):
            raise ValueError("malformed results markdown row")
        output.append(dict(zip(columns, cells)))
    return output


def _markdown_number(value):
    return None if value == "n/a" else float(value)


def _compare_markdown(row, actual, baseline, label):
    for column, key in MD_KEYS.items():
        if column not in row:
            raise ValueError(f"results markdown lacks column: {column}")
        expected = _markdown_number(row[column])
        value = baseline["off2plus"] if key == "baseline_off2plus" else actual[key]
        _close(value, expected, f"{label}.{column}")


def _training_labels(artifact_train_y, row, panel, agency, test_rows):
    if artifact_train_y is not None:
        return [_notch(value) for value in artifact_train_y]
    counts = row.get("train_notch_counts")
    if isinstance(counts, dict):
        return [notch for notch, count in counts.items() for _ in range(int(count))]
    test_years = [int(item["fy"]) for item in test_rows]
    window = row.get("train_window")
    if isinstance(window, str):
        match = re.fullmatch(r"(\d{4})-(\d{4})", window)
        if match:
            lo, hi = map(int, match.groups())
            return [_notch(item["notch"]) for item in panel
                    if item["agency"] == agency and lo <= int(item["fy"]) <= hi]
    cutoff = min(test_years)
    labels = [_notch(item["notch"]) for item in panel
              if item["agency"] == agency and int(item["fy"]) < cutoff]
    if not labels:
        raise ValueError("artifact does not provide training labels")
    return labels


def _run(model_dir, test_matrix, results_json, preds_csv, results_md):
    lock_payload = lock.verify(model_dir)
    payload = json.loads(Path(results_json).read_text(encoding="utf-8"))
    selected = payload.get("selected")
    if not isinstance(selected, dict):
        raise ValueError("results JSON has no selected pair")
    model_name, input_set = selected.get("model"), selected.get("set")
    score_rows = [row for row in payload.get("scores", [])
                  if row.get("selected") and row.get("model") == model_name and row.get("set") == input_set]
    if not score_rows:
        raise ValueError("results JSON has no selected score rows")
    baseline_rows = {
        (row.get("agency"), row.get("set")): row.get("scores", {})
        for row in payload.get("scores", []) if row.get("model") == "baseline"
    }
    markdown_rows = {
        (row["Agency"], row["Model"], row["Input set"]): row
        for row in _markdown_rows(results_md) if row.get("Selected") == "yes"
    }

    with Path(test_matrix).open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames or []
        if any(field not in fields for field in ID_FIELDS):
            raise ValueError("test matrix lacks cik,fy,agency")
        target = next((field for field in TARGET_FIELDS if field in fields), None)
        rows = list(reader)
    if not rows:
        raise ValueError("empty test matrix")
    direct_labels = _labels(rows, target)
    panel = []
    if direct_labels is None:
        panel_path = (model_dir / lock_payload["panel"]["path"]).resolve()
        panel = _panel_rows(panel_path)

    medians = json.loads((model_dir / "train_medians.json").read_text(encoding="utf-8"))
    saved = _read_predictions(preds_csv)
    grouped = defaultdict(list)
    for index, row in enumerate(rows):
        grouped[row["agency"]].append(index)
    all_probabilities = np.zeros((len(rows), 21), dtype=float)
    for expected_row in score_rows:
        agency = expected_row["agency"]
        indices = grouped.get(agency)
        if not indices:
            raise ValueError(f"selected agency absent from test matrix: {agency}")
        agency_rows = [rows[index] for index in indices]
        model, features, train_y, embedded_medians = _load_artifact(
            _artifact_path(model_dir, agency, model_name, input_set))
        if features is None:
            features = [field for field in fields if field not in ID_FIELDS + TARGET_FIELDS]
        if not features:
            raise ValueError("artifact has no feature order")
        feature_medians = _median_map(medians, agency, input_set, features, embedded_medians)
        matrix = _feature_matrix(agency_rows, features, feature_medians)
        probabilities = _probabilities(model, matrix)
        all_probabilities[indices] = probabilities
        y_true = ([direct_labels[_key(row)] for row in agency_rows] if direct_labels is not None
                  else [_notch(next(item["notch"] for item in panel if _key(item) == _key(row)))
                        for row in agency_rows])
        train_labels = _training_labels(train_y, expected_row, panel, agency, agency_rows)
        actual = metrics.scores(probabilities, y_true, train_labels)
        expected = expected_row.get("scores")
        if not isinstance(expected, dict):
            raise ValueError("selected row has no scores")
        _compare_scores(actual, expected, agency)
        baseline = metrics.baseline(train_labels, y_true)
        expected_baseline = expected_row.get("baseline") or baseline_rows.get((agency, input_set), {})
        if not isinstance(expected_baseline, dict) or not expected_baseline:
            raise ValueError("selected row has no baseline")
        _compare_baseline(baseline, expected_baseline, f"{agency}.baseline")
        if actual["off2plus"] > baseline["off2plus"]:
            raise ValueError(f"{agency}: off2plus exceeds baseline")
        md_key = (agency, model_name, input_set)
        if md_key not in markdown_rows:
            raise ValueError(f"selected markdown row missing: {agency}")
        _compare_markdown(markdown_rows[md_key], actual, baseline, agency)
    if set(grouped) != {row["agency"] for row in score_rows}:
        raise ValueError("test matrix agencies differ from selected score rows")
    _compare_predictions(saved, rows, all_probabilities)
    return 0


def main(model_dir: Path, test_matrix: Path, results_json: Path, preds_csv: Path,
         results_md: Path) -> int:
    try:
        return _run(Path(model_dir), Path(test_matrix), Path(results_json), Path(preds_csv), Path(results_md))
    except lock.LockMissing:
        raise
    except Exception as exc:
        print(f"recompute failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


def _cli(argv):
    if len(argv) != 5:
        print("usage: recompute_oos.py MODEL_DIR TEST_MATRIX RESULTS_JSON PREDS_CSV RESULTS_MD", file=sys.stderr)
        return 2
    try:
        return main(*map(Path, argv))
    except lock.LockMissing as exc:
        print(f"recompute failed: LockMissing: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
