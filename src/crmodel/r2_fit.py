"""Fit the R2 rating models (naive, ordered probit, random forest) on the Set 1 panel (accounting inputs by default)."""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
    import joblib
except ImportError:  # pragma: no cover - optional when sklearn/joblib absent
    joblib = None
import numpy as np

from . import gate, metrics, models, results, split

_AGENCY = {"sp": "S&P", "moodys": "Moody's", "fitch": "Fitch"}
_MODELS = ("baseline", "ordered_probit", "random_forest")
_CANDIDATES = ("ordered_probit", "random_forest")
_FEATURE_SETS = {
    # BLM Set 1: accounting inputs plus three market inputs (size, beta, se) from licensed daily prices.
    "set1": (
        "coverage_1", "coverage_2", "coverage_3", "coverage_4", "op_margin",
        "ltd_ta", "td_ta", "size", "beta", "se",
    ),
    # Accounting-only subset of Set 1: needs no price data, so any current 10-K filer can be graded.
    "acct": (
        "coverage_1", "coverage_2", "coverage_3", "coverage_4", "op_margin",
        "ltd_ta", "td_ta",
    ),
}
_DEFAULT_INPUT_SET = "acct"
_INPUT_SET = _DEFAULT_INPUT_SET
_FEATURES = _FEATURE_SETS[_INPUT_SET]


def _use_input_set(name):
    global _INPUT_SET, _FEATURES
    if name not in _FEATURE_SETS:
        raise InputError(f"unknown input set: {name}")
    _INPUT_SET = name
    _FEATURES = _FEATURE_SETS[name]
_SLICE = "slice: not a result"
_DEV = "validation, not a result"
_ROOT = Path(__file__).resolve().parents[2]
_SCALE = _ROOT / "skills" / "credit-review" / "data" / "scale.json"
_BASE_KEYS = ("F0", "cat_exact", "cat_w1", "ADC", "off2plus", "log_loss7")


class InputError(Exception):
    """Bad or missing input; the CLI maps this to exit status 2."""


class TestAlreadyRead(RuntimeError):
    """The locked test rows were already read once for this model directory."""


def _write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")


def _read_json(path):
    with Path(path).open(encoding="utf-8") as handle:
        return json.load(handle)


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _float(value):
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text or text.casefold() in ("na", "nan", "none", "null"):
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _int(value):
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError) as exc:
        raise InputError(f"bad integer field: {value!r}") from exc


def _stock_key(value):
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return str(int(float(text)))
    except (TypeError, ValueError):
        return text


def _missing_names(value):
    text = str(value or "").replace(",", ";")
    return {part.strip() for part in text.split(";") if part.strip()}


def _read_panel_meta(path, agency):
    """Read lightweight metadata (cik, fy, filed, agency, notch) without parsing feature columns."""
    path = Path(path)
    if not path.is_file():
        raise InputError("panel is not a file")
    rows = []
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise InputError("panel has no header")
        needed = {"cik", "stock_key", "filing_date", "fiscal_year", "agency", "notch"}
        if not needed <= set(reader.fieldnames):
            raise InputError("panel is missing needed columns")
        for source in reader:
            if str(source.get("agency") or "").strip() != agency:
                continue
            raw_cik = str(source.get("cik") or "").strip()
            raw_notch = str(source.get("notch") or "").strip()
            try:
                notch_val = int(float(raw_notch)) if raw_notch else None
            except ValueError:
                notch_val = None
            rows.append({
                "cik": raw_cik.zfill(10) if raw_cik.isdigit() else raw_cik,
                "filed": str(source.get("filing_date") or "").strip()[:10],
                "fy": _int(source.get("fiscal_year")),
                "agency": agency,
                "notch": notch_val,
            })
    return rows


def _parse_panel_row(source, agency, fy):
    """Parse one panel row including feature columns and notch."""
    missing = _missing_names(source.get("missing_inputs"))
    raw_cik = str(source.get("cik") or "").strip()
    values = {}
    for name in _FEATURES:
        values[name] = None if name in missing else _float(source.get(name))
    return {
        "cik": raw_cik.zfill(10) if raw_cik.isdigit() else raw_cik,
        "stock_key": _stock_key(source.get("stock_key")),
        "filed": str(source.get("filing_date") or "").strip()[:10],
        "fy": fy,
        "agency": agency,
        "notch": _int(source.get("notch")),
        "features": values,
    }


def _read_panel(path, agency, *, max_fy=None):
    path = Path(path)
    if not path.is_file():
        raise InputError("panel is not a file")
    rows = []
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise InputError("panel has no header")
        needed = {"cik", "stock_key", "filing_date", "fiscal_year", "agency", "notch"}
        if not needed <= set(reader.fieldnames):
            raise InputError("panel is missing needed columns")
        for source in reader:
            if str(source.get("agency") or "").strip() != agency:
                continue
            fy = _int(source.get("fiscal_year"))
            if max_fy is not None and fy > max_fy:
                continue
            rows.append(_parse_panel_row(source, agency, fy))
    return rows


def _medians(rows):
    out = {}
    for name in _FEATURES:
        values = [row["features"][name] for row in rows
                  if row["features"].get(name) is not None]
        out[name] = float(statistics.median(values)) if values else 0.0
    return out


def _matrix(rows, medians):
    return [[medians[name] if row["features"].get(name) is None
             else float(row["features"][name]) for name in _FEATURES]
            for row in rows]


def _ranges(rows, medians):
    out = {}
    for name in _FEATURES:
        values = sorted(row["features"][name] for row in rows
                        if row["features"].get(name) is not None)
        if not values:
            out[name] = [medians[name], medians[name]]
            continue
        low = values[int(0.01 * (len(values) - 1))]
        high = values[int(0.99 * (len(values) - 1))]
        out[name] = [float(low), float(high)]
    return out


def _fit(name, rows, medians):
    X = np.asarray(_matrix(rows, medians), dtype=float)
    y = np.asarray([row["notch"] for row in rows], dtype=int)
    years = np.asarray([row["fy"] for row in rows], dtype=int)
    keys = np.asarray([(row["cik"], row["fy"]) for row in rows], dtype=object)
    return models.REGISTRY[name].fit(
        X, y, seed=0, params={}, years=years, sort_keys=keys)


def _predict(model, rows, medians):
    return np.asarray(model.predict_proba(np.asarray(
        _matrix(rows, medians), dtype=float)), dtype=float)


def _mean(values):
    present = [value for value in values if value is not None]
    return float(sum(present)) / len(present) if present else None


def _mean_scores(entries, model):
    fields = results.SCORE_FIELDS
    out_scores = {}
    for field in fields:
        out_scores[field] = _mean([
            entry["models"][model]["scores"].get(field) for entry in entries])
    out_base = {}
    for field in _BASE_KEYS:
        out_base[field] = _mean([
            entry["models"][model]["baseline"].get(field) for entry in entries])
    return out_scores, out_base


def _cv(train, agency):
    folds = split.folds(train)
    entries = []
    for fit_idx, val_idx in folds:
        fit_rows = [train[index] for index in fit_idx]
        val_rows = [train[index] for index in val_idx]
        medians = _medians(fit_rows)
        y_fit = [row["notch"] for row in fit_rows]
        y_val = [row["notch"] for row in val_rows]
        base = metrics.baseline(y_fit, y_val)
        per_model = {}
        for name in _MODELS:
            model = _fit(name, fit_rows, medians)
            proba = _predict(model, val_rows, medians)
            per_model[name] = {
                "scores": metrics.scores(proba, y_val, y_fit),
                "baseline": base,
            }
        entries.append({
            "year": max(row["fy"] for row in val_rows),
            "models": per_model,
        })
    mean = {}
    for name in _MODELS:
        scores, base = _mean_scores(entries, name)
        mean[name] = {"scores": scores, "baseline": base}
    payload = {"folds": entries, "mean": mean}
    for name in _MODELS:
        scores = mean[name]["scores"]
        base = mean[name]["baseline"]
        print(
            f"CV {agency} {name}: F0 {_show(scores['F0'])} "
            f"ADC {_show(scores['ADC'])} "
            f"vs naive F0 {_show(base['F0'])} ADC {_show(base['ADC'])}"
        )
    return payload, folds


def _show(value):
    return "n/a" if value is None else f"{float(value):.3f}"


def _coverage_candidates(rows, agency):
    candidates = {}
    for year in sorted({row["fy"] for row in rows}):
        coverage = split.coverage(rows, year).get(agency)
        if coverage is not None:
            candidates[year] = coverage
    return candidates


def _choose_split(rows, agency):
    candidates = _coverage_candidates(rows, agency)
    for year in sorted(candidates):
        if candidates[year]["ok"]:
            return year, candidates[year], candidates
    return None, None, candidates


def choose_split_plan(meta_rows, agency):
    """Single canonical split rule (r2_fit coverage minimums) used by every entry point."""
    scoped = [r for r in (meta_rows or ()) if str(r.get("agency") or "").strip() == agency]
    by_year = {}
    for row in scoped:
        fy = int(row["fy"])
        by_year[fy] = by_year.get(fy, 0) + 1
    per_year_counts = {str(y): by_year[y] for y in sorted(by_year)}
    split_year, cov, candidates = _choose_split(scoped, agency)
    if split_year is None:
        return {
            "agency": agency,
            "status": "not_linked",
            "reason": f"below split coverage minimums ({len(scoped)} rows across {len(by_year)} years)",
            "split_year": None,
            "train_years": [],
            "val_years": [],
            "test_years": [],
            "per_year_counts": per_year_counts,
            "counts": {"train": 0, "val": 0, "test": 0},
            "coverage": None,
            "candidates": {str(y): c for y, c in sorted(candidates.items())},
        }
    years = sorted(by_year)
    train_all = [y for y in years if y <= split_year]
    test_years = [y for y in years if y > split_year]
    val_years = train_all[-1:] if len(train_all) >= 2 else []
    train_years = train_all[:-1] if val_years else train_all
    return {
        "agency": agency,
        "status": "locked",
        "split_year": split_year,
        "train_years": train_years,
        "val_years": val_years,
        "test_years": test_years,
        "per_year_counts": per_year_counts,
        "counts": {
            "train": sum(by_year[y] for y in train_years),
            "val": sum(by_year[y] for y in val_years),
            "test": sum(by_year[y] for y in test_years),
        },
        "coverage": cov,
    }


def _slice_year(rows):
    years = sorted({row["fy"] for row in rows})
    for year in years:
        train_years = len({row["fy"] for row in rows if row["fy"] <= year})
        if train_years >= split.MIN_TRAIN_YEARS and any(
                row["fy"] > year for row in rows):
            return year
    return years[len(years) // 2] if len(years) > 1 else years[0]


def _minimums():
    return {
        "min_train_years": split.MIN_TRAIN_YEARS,
        "min_train_n": split.MIN_TRAIN_N,
        "min_train_firms": split.MIN_TRAIN_FIRMS,
        "min_test_n": split.MIN_TEST_N,
        "min_categories": split.MIN_CATEGORIES,
        "embargo_days": split.EMBARGO_DAYS,
    }


def _window(rows):
    years = sorted({row["fy"] for row in rows})
    return f"{years[0]}-{years[-1]}" if years else ""


def _label_end_filter(rows, label_end, agency):
    """Drop rows filed after the agency's last label date: their grade is not known (M6)."""
    if not label_end:
        return rows
    end = split._filed({"filed": label_end})
    kept = [row for row in rows if split._filed(row) <= end]
    print(f"label end {agency} {end.isoformat()}: dropped {len(rows) - len(kept)} rows filed after it",
          file=sys.stderr)
    return kept


def _cutoff(train, later):
    """Filing-date cutoff T separating train (filed < T) from the later window (filed >= T).

    Fiscal-year windows overlap in filing date (a late FY t filing after an early FY t+1
    filing). T is chosen from filing dates only, to drop the fewest rows on both sides;
    ties keep more train rows. Returns None when the windows do not overlap.
    """
    import bisect
    if not train or not later:
        return None
    t_dates = sorted(split._filed(row) for row in train)
    l_dates = sorted(split._filed(row) for row in later)
    if t_dates[-1] < l_dates[0]:
        return None
    candidates = sorted(set(t_dates) | set(l_dates) | {t_dates[-1] + dt.timedelta(days=1)})
    best = None
    for cut in candidates:
        drops = (len(t_dates) - bisect.bisect_left(t_dates, cut)) + bisect.bisect_left(l_dates, cut)
        key = (drops, -bisect.bisect_left(t_dates, cut))
        if best is None or key < best[0]:
            best = (key, cut)
    return best[1]


def _purge(train, later):
    """Apply the cutoff (M1 embargo): returns kept train, kept later, train dropped, later dropped, T."""
    cut = _cutoff(train, later)
    if cut is None:
        return list(train), list(later), 0, 0, None
    kept_t = [row for row in train if split._filed(row) < cut]
    kept_l = [row for row in later if split._filed(row) >= cut]
    return kept_t, kept_l, len(train) - len(kept_t), len(later) - len(kept_l), cut


def _stage(timing, name, rows, start):
    timing[name] = {"rows": int(rows), "seconds": round(time.monotonic() - start, 6)}


def _commit():
    explicit = os.environ.get("CREDIT_REVIEW_COMMIT")
    if explicit:
        return explicit
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=_ROOT, text=True,
            stderr=subprocess.DEVNULL).strip() or "0" * 40
    except (OSError, subprocess.SubprocessError):
        return "0" * 40


def _build_date():
    return dt.date.today().isoformat()


def _write_shared(out, rows):
    cik_permno = {}
    for row in rows:
        if row["cik"]:
            cik_permno[row["cik"]] = row["stock_key"]
    _write_json(out / "cik_permno.json", cik_permno)
    if _SCALE.is_file():
        shutil.copyfile(_SCALE, out / "scale.json")
    else:
        _write_json(out / "scale.json", {})
    _write_json(out / "cpi.json", {
        "fiscal_years": sorted({row["fy"] for row in rows}),
        "note": "CPI and prices are supplied at inference via CREDIT_REVIEW_PRICE_DIR",
    })


def _write_artifacts(out, train, medians, y_train, agency, slice_marker=None):
    models_dir = out / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for name in _MODELS:
        model = _fit(name, train, medians)
        path = models_dir / f"{agency}_{name}_{_INPUT_SET}.joblib"
        from . import infer as _infer
        versions = _infer.runtime_versions()
        payload = {
            "model": model,
            "features": list(_FEATURES),
            "train_medians": medians,
            "train_y": [int(value) for value in y_train],
            "versions": versions,
        }
        if slice_marker:
            payload["slice"] = slice_marker
        joblib.dump(payload, path)
        paths.append(path)
    from . import infer as _infer
    _write_json(out / "model_versions.json", _infer.runtime_versions())
    _write_json(out / "train_medians.json", medians)
    _write_json(out / "ranges.json", _ranges(train, medians))
    return paths


def _consume_test(model_dir, panel_path, agency, split_year, *, lock_dir=None, label_end=None):
    from . import lock as shared_lock
    if lock_dir is None or not str(lock_dir).strip():
        raise InputError("full run requires --lock-dir (shared test-read lock directory)")
    panel_hash = _sha256(panel_path)
    target_lock_dir = Path(lock_dir)
    lock_kwargs = {"agency": agency, "panel_sha256": panel_hash}
    try:
        shared_lock.check_test_lock(target_lock_dir, **lock_kwargs)
    except shared_lock.TestLockError as exc:
        raise TestAlreadyRead(
            "test rows already read for this agency and panel; refusing a second read") from exc
    test = [row for row in _label_end_filter(_read_panel(panel_path, agency), label_end, agency)
            if row["fy"] > split_year]
    payload = {
        "panel_sha256": panel_hash,
        "agency": agency,
        "split_year": split_year,
        "test_rows": len(test),
    }
    shared_lock.record_test_read(target_lock_dir, payload, **lock_kwargs)
    return test


def _exportable(scores):
    if scores.get("ccc_ratio") is not None:
        return scores
    trimmed = dict(scores)
    trimmed.pop("ccc_ratio", None)
    return trimmed


def _score_rows(agency, train, test, medians, fitted, base, calibration=None):
    all_scores = {}
    calibration = calibration or {}
    y_train = [row["notch"] for row in train]
    y_test = [row["notch"] for row in test]
    train_window = _window(train)
    test_window = _window(test)
    build_date = _build_date()
    counts = {}
    for value in y_train:
        counts[str(value)] = counts.get(str(value), 0) + 1
    for name in _MODELS:
        proba = _predict(fitted[name], test, medians)
        if name in calibration:
            # Temperature fitted on the validation year only (_validation_select); never on test.
            proba = models.TemperatureCalibrator(calibration[name]).transform(proba)
        scores = metrics.scores(proba, y_test, y_train)
        value = {
            "scores": base if name == "baseline" else _exportable(scores),
            "n": len(test),
            "train_window": train_window,
            "test_window": test_window,
            "build_date": build_date,
            "train_notch_counts": counts,
        }
        if name != "baseline":
            value["baseline"] = base
        all_scores[(agency, name, _INPUT_SET)] = value
    return all_scores, base


def _select(agency, all_scores, base):
    details = {}
    passing = []
    for name in _CANDIDATES:
        ok, detail = gate.passes(agency, all_scores[(agency, name, _INPUT_SET)]["scores"], base)
        details[name] = {"passed": bool(ok), "detail": detail}
        if ok:
            passing.append(name)
    pool = passing or list(_CANDIDATES)
    selected = max(
        pool,
        key=lambda name: (
            all_scores[(agency, name, _INPUT_SET)]["scores"]["F0"],
            -all_scores[(agency, name, _INPUT_SET)]["scores"]["ADC"],
        ),
    )
    return selected, details


def _split_markdown(agency, split_year, coverage, candidates, footer=""):
    lines = [
        "# Model results",
        "",
        f"Agency: {agency}",
        f"Split year: {split_year}",
        "",
        "| Train n | Train firms | Train years | Test n | Categories train | Categories test | Floors |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for year, cov in sorted(candidates.items()):
        mark = "yes" if year == split_year else "no"
        lines.append(
            f"| {cov['train_n']} | {cov['train_firms']} | {cov['train_years']} | "
            f"{cov['test_n']} | {cov['cats_train']} | {cov['cats_test']} | {mark} |"
        )
    if footer:
        lines.extend(["", footer])
    return "\n".join(lines) + "\n"


def _copy_fy_means(panel_path, out):
    """Copy the panel's fy_means.json (raw beta/se divisors per fiscal year) into the model dir for run-time grades."""
    source = Path(panel_path).with_name("fy_means.json")
    if source.is_file():
        shutil.copyfile(source, Path(out) / "fy_means.json")


def _bar_markdown(result, file_name="bar.json", verdict_label="as recorded"):
    """Per-criterion lines of the fixed bar (src/crmodel/bar.json), with its sha256."""
    names = {"beat_comparators": "beats naive baseline and ordered probit",
             "rank_ordering": "rank ordering (IG vs non-IG; weakest vs rest)",
             "notch_accuracy": "exact and within-one-notch accuracy",
             "calibration": "calibration no worse than naive"}
    lines = [f"\nFixed bar ({file_name} sha256 {result['bar_sha256']}) {verdict_label}, chosen {result['chosen']}: "
             + ("PASS" if result["passed"] else "MISS") + "\n"]
    for key, label in names.items():
        lines.append(f"- {label}: {'pass' if result['criteria'][key]['pass'] else 'miss'}\n")
    ece = result["criteria"]["calibration"].get("ece10_reported")
    if ece:
        fmt = lambda v: "n/a" if v is None else f"{v:.4f}"
        lines.append(f"- ten-bin calibration error (reported, not scored): chosen {fmt(ece['chosen'])}, "
                     f"naive {fmt(ece['naive'])}, ordered probit {fmt(ece['ordered_probit'])}\n")
    return "".join(lines)


def _write_results_md(out, split_md, table_md):
    body = Path(table_md).read_text(encoding="utf-8")
    (out / "RESULTS-A.md").write_text(
        split_md + "\n" + body, encoding="utf-8", newline="\n")


def _validation_select(agency, train_rows, val_rows):
    """Fit every model on the train years, score the validation year, choose the model there.

    The choice is made before the test years are read and is never revisited on test scores.
    A candidate that beats the naive baseline on all five pass-bar metrics is preferred;
    ties and the no-pass case go to the higher F0, then the lower ADC.
    """
    medians = _medians(train_rows)
    y_train = [row["notch"] for row in train_rows]
    y_val = [row["notch"] for row in val_rows]
    base = metrics.baseline(y_train, y_val)
    val_scores = {}
    calibration = {}
    for name in _CANDIDATES:
        model = _fit(name, train_rows, medians)
        val_proba = _predict(model, val_rows, medians)
        val_scores[name] = metrics.scores(val_proba, y_val, y_train)
        # Probability calibration: one temperature per candidate, fitted on validation only.
        calibration[name] = models.TemperatureCalibrator.fit(val_proba, y_val).temperature
    gate_val = {}
    passing = []
    for name in _CANDIDATES:
        ok, detail = gate.passes(agency, val_scores[name], base)
        gate_val[name] = {"passed": bool(ok), "detail": detail}
        if ok:
            passing.append(name)
    pool = passing or list(_CANDIDATES)
    selected = max(pool, key=lambda name: (val_scores[name]["F0"], -val_scores[name]["ADC"]))
    return selected, {
        "selected": selected,
        "rule": "validation year: prefer a candidate passing all 5 pass-bar metrics, then higher F0, then lower ADC",
        "baseline": {key: base.get(key) for key in _BASE_KEYS},
        "scores": {name: {key: val_scores[name].get(key) for key in gate.SCORE_KEYS}
                   for name in _CANDIDATES},
        "gate": gate_val,
        "calibration": calibration,
        "calibration_rule": "temperature per candidate fitted on the validation year (train-only fit); applied to test probabilities",
        "train_n": len(train_rows),
        "val_n": len(val_rows),
        "train_window": _window(train_rows),
        "val_window": _window(val_rows),
    }


def _run_full(args, out, agency, rows, timing):
    plan = choose_split_plan(rows, agency)
    _write_json(out / "split_plan.json", plan)
    year, coverage, candidates = _choose_split(rows, agency)
    if year is None:
        payload = {
            "agency": agency,
            "rows": len(rows),
            "split_year": None,
            "ok": False,
            "minimums": _minimums(),
            "candidates": {str(key): value for key, value in candidates.items()},
        }
        _write_json(out / "coverage.json", payload)
        _write_json(out / "timing.json", {"rows": len(rows), "stages": timing})
        (out / "RESULTS-A.md").write_text(
            _split_markdown(agency, None, coverage or {}, candidates,
                            "below minimums: no test year read"),
            encoding="utf-8", newline="\n")
        print(f"below minimums: {agency}; coverage report written", file=sys.stderr)
        return 3

    # Model choice on the validation year (plan val_years), train years purged against it.
    start = time.monotonic()
    train_years = set(plan["train_years"])
    val_years = set(plan["val_years"])
    train_only = [row for row in rows if row["fy"] in train_years]
    val_rows = [row for row in rows if row["fy"] in val_years]
    train_only, val_rows, purged_val, purged_val_later, _ = _purge(train_only, val_rows)
    if not train_only or not val_rows:
        print(f"below minimums: {agency}; empty train or validation split", file=sys.stderr)
        return 3
    selected, selection = _validation_select(agency, train_only, val_rows)
    selection["purged_train_rows"] = purged_val
    selection["purged_val_rows"] = purged_val_later
    _stage(timing, "select", len(train_only) + len(val_rows), start)

    # Final fit on train plus validation years, purged against the first test filing (M1).
    start = time.monotonic()
    train_all = [row for row in rows if row["fy"] <= year]
    later = [row for row in rows if row["fy"] > year]
    train, later, purged_test, purged_later, cutoff = _purge(train_all, later)
    split.temporal(train + later, year)
    _stage(timing, "coverage", len(train), start)

    start = time.monotonic()
    medians = _medians(train)
    y_train = [row["notch"] for row in train]
    artifact_paths = _write_artifacts(out, train, medians, y_train, agency)
    fitted = {}
    for name, path in zip(_MODELS, artifact_paths):
        fitted[name] = joblib.load(path)["model"]
    _write_shared(out, rows)
    _copy_fy_means(Path(args.panel), out)
    split_payload = {
        "agency": agency,
        "split_year": year,
        "input_set": _INPUT_SET,
        "features": list(_FEATURES),
        "coverage": coverage,
        "candidates": {str(key): value for key, value in candidates.items()},
        "minimums": _minimums(),
        "train_window": _window(train),
        "purged_train_rows": purged_test,
        "purged_test_rows": purged_later,
        "filing_cutoff": cutoff.isoformat() if cutoff else None,
        "selection": selection,
    }
    _write_json(out / "split.json", split_payload)
    _write_json(out / "selection.json", selection)
    _stage(timing, "fit", len(train), start)

    split_md = _split_markdown(
        agency, year, coverage, candidates,
        f"Model chosen on the validation year {selection['val_window']} before the locked test "
        f"years were read: {selected} (input set {_INPUT_SET}: {', '.join(_FEATURES)}). "
        f"Filing-date cutoff {cutoff.isoformat() if cutoff else 'none'} (fewest rows dropped): "
        f"train rows filed on or after it dropped {purged_test}; test rows filed before it dropped {purged_later}.")
    (out / "RESULTS-A.md").write_text(
        split_md, encoding="utf-8", newline="\n")

    start = time.monotonic()
    from . import lock
    lock.record(_commit(), Path(args.panel), artifact_paths, out / "lock.json")
    _stage(timing, "lock", len(artifact_paths), start)

    start = time.monotonic()
    test = _consume_test(out, Path(args.panel), agency, year,
                         lock_dir=getattr(args, 'lock_dir', None),
                         label_end=getattr(args, 'label_end', None))
    if cutoff is not None:
        test = [row for row in test if split._filed(row) >= cutoff]
    _stage(timing, "test_read", len(test), start)

    start = time.monotonic()
    audit = split.audit(train, test, [], [])
    base = metrics.baseline(
        [row["notch"] for row in train], [row["notch"] for row in test])
    all_scores, base = _score_rows(
        agency, train, test, medians, fitted, base,
        calibration=selection.get("calibration"))
    _, gate_details = _select(agency, all_scores, base)
    key = lambda name: all_scores[(agency, name, _INPUT_SET)]["scores"]
    bar_result = gate.evaluate_bar(
        agency, key(selected), base, key("ordered_probit"), chosen_name=selected)
    bar_amended = gate.evaluate_bar(
        agency, key(selected), base, key("ordered_probit"), chosen_name=selected,
        bar_path=gate.BAR_AMENDED_PATH)
    _stage(timing, "test", len(test), start)

    start = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        table_md = Path(tmp) / "RESULTS-A-table.md"
        results.export(
            all_scores, (selected, _INPUT_SET),
            out / "results_a.json", table_md)
        verdict = gate_details[selected]
        footer = (
            f"\nTest verdict ({selected}, chosen on validation): "
            + ("beats the naive baseline on all 5 pass-bar metrics."
               if verdict["passed"] else verdict["detail"]) + "\n")
        footer += (_bar_markdown(bar_result, "bar.json", "as recorded")
                   + _bar_markdown(bar_amended, "bar_amended.json", "as amended (addendum, criterion 4 by log loss and Brier)"))
        Path(table_md).write_text(
            Path(table_md).read_text(encoding="utf-8") + footer, encoding="utf-8")
        _write_results_md(out, split_md, table_md)
    _write_json(out / "bar_result.json", bar_result)
    _write_json(out / "bar_result_amended.json", bar_amended)
    test_scores = {
        name: {
            "scores": all_scores[(agency, name, _INPUT_SET)]["scores"],
            "baseline": all_scores[(agency, name, _INPUT_SET)].get("baseline", base),
            "train_window": all_scores[(agency, name, _INPUT_SET)]["train_window"],
            "test_window": all_scores[(agency, name, _INPUT_SET)]["test_window"],
            "n": all_scores[(agency, name, _INPUT_SET)]["n"],
        }
        for name in _MODELS
    }
    _write_json(out / "scores.json", {
        "agency": agency,
        "split_year": year,
        "coverage": coverage,
        "audit": audit,
        "selection": selection,
        "test": test_scores,
        "selected": {"model": selected, "set": _INPUT_SET},
        "gate": gate_details,
        "test_pass": bool(gate_details[selected]["passed"]),
        "bar": bar_result,
        "bar_amended": bar_amended,
        "n": len(test),
    })
    _stage(timing, "write", len(all_scores), start)
    _write_json(out / "timing.json", {"rows": len(rows), "stages": timing})
    lock.verify(out)
    return 0


def _neutral_scores():
    return {
        "F0": 0.0, "DC": 0.0, "ADC": 0.0, "stdY": 0.0,
        "cat_exact": 0.0, "cat_w1": 0.0, "off2plus": 1.0,
        "log_loss7": math.log(7), "ece10": 0.0, "ccc_ratio": None,
        "base_log_loss": math.log(7),
    }


def _neutral_base():
    return {
        "F0": 0.0, "cat_exact": 0.0, "cat_w1": 0.0, "ADC": 0.0,
        "off2plus": 1.0, "log_loss7": math.log(7),
    }


def _run_slice(args, out, agency, rows, timing):
    year = _slice_year(rows)
    start = time.monotonic()
    train = [row for row in rows if row["fy"] <= year]
    if not train:
        train = list(rows)
    _stage(timing, "coverage", len(train), start)

    start = time.monotonic()
    cv, _ = _cv(train, agency)
    _stage(timing, "cv", len(train), start)

    start = time.monotonic()
    medians = _medians(train)
    y_train = [row["notch"] for row in train]
    artifact_paths = _write_artifacts(
        out, train, medians, y_train, agency, slice_marker=_SLICE)
    _write_shared(out, rows)
    coverage = _coverage_candidates(rows, agency).get(year)
    _write_json(out / "split.json", {
        "agency": agency,
        "split_year": year,
        "slice": _SLICE,
        "coverage": coverage,
        "minimums": _minimums(),
    })
    _stage(timing, "fit", len(train), start)

    start = time.monotonic()
    all_scores = {}
    base = _neutral_base()
    selected = "ordered_probit"
    if cv["folds"]:
        _, base = _mean_scores(cv["folds"], "baseline")
        for name in _MODELS:
            scores, _ = _mean_scores(cv["folds"], name)
            value = {
                "scores": base if name == "baseline" else _exportable(scores),
                "n": len(train),
                "train_window": _window(train),
                "test_window": _window(train),
                "build_date": _build_date(),
            }
            if name != "baseline":
                value["baseline"] = base
            all_scores[(agency, name, _INPUT_SET)] = value
        selected = max(
            _CANDIDATES,
            key=lambda name: all_scores[(agency, name, _INPUT_SET)]["scores"]["F0"],
        )
    else:
        for name in _MODELS:
            value = {
                "scores": (_neutral_base() if name == "baseline"
                           else _exportable(_neutral_scores())),
                "n": len(train),
                "train_window": _window(train),
                "test_window": _window(train),
                "build_date": _build_date(),
            }
            if name != "baseline":
                value["baseline"] = base
            all_scores[(agency, name, _INPUT_SET)] = value
    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp)
        results.export(
            all_scores, (selected, _INPUT_SET),
            staging / "results_a.json", staging / "RESULTS-A-table.md")
        payload = _read_json(staging / "results_a.json")
    payload["slice"] = _SLICE
    for row in payload.get("scores", []):
        row["slice"] = _SLICE
    _write_json(out / "results_a.json", payload)
    _write_json(out / "scores.json", {
        "agency": agency,
        "slice": _SLICE,
        "split_year": year,
        "cv": cv,
        "selected": {"model": selected, "set": _INPUT_SET},
        "n": len(train),
    })
    _stage(timing, "write", len(all_scores), start)
    _write_json(out / "timing.json", {
        "rows": len(rows),
        "slice": _SLICE,
        "stages": timing,
    })
    print(_SLICE)
    return 0


def _available_models():
    out = ["baseline", "ordered_probit"]
    if models.HAS_SKLEARN:
        out.append("random_forest")
    return tuple(out)


def _run_dev(args, out, agency, panel_path, timing):
    """Fit on train years (fy <= split_year), score on held-out train year(s) only; never parse fy > split_year or touch test lock."""
    start = time.monotonic()
    meta_rows = _read_panel_meta(panel_path, agency)
    plan = choose_split_plan(meta_rows, agency)
    plan_out = dict(plan, dev=_DEV)
    _write_json(out / "split_plan.json", plan_out)
    if plan["status"] != "locked":
        reason = plan.get("reason") or "below split coverage minimums"
        _write_json(out / "coverage.json", {
            "agency": agency, "rows": len(meta_rows), "ok": False, "dev": _DEV,
            "minimums": _minimums(), "candidates": plan.get("candidates") or {}, "split_year": None,
        })
        _write_json(out / "timing.json", {"rows": len(meta_rows), "dev": _DEV, "stages": timing})
        (out / "RESULTS-A.md").write_text(
            f"# Model results ({_DEV})\n\n{args.agency}: not linked: {reason}\n",
            encoding="utf-8", newline="\n",
        )
        print(f"below minimums: {agency}; {reason}", file=sys.stderr)
        return 3

    split_year = int(plan["split_year"])
    dev_rows = _label_end_filter(_read_panel(panel_path, agency, max_fy=split_year),
                                 getattr(args, "label_end", None), agency)
    _stage(timing, "read", len(dev_rows), start)

    val_years = set(plan["val_years"])
    train_years = set(plan["train_years"])
    train_rows = [row for row in dev_rows if row["fy"] in train_years]
    val_rows = [row for row in dev_rows if row["fy"] in val_years]
    train_rows, val_rows, purged_val, purged_val_later, _ = _purge(train_rows, val_rows)
    val_year = max(val_years) if val_years else split_year
    test_year = min(plan["test_years"]) if plan["test_years"] else split_year + 1
    if not train_rows or not val_rows:
        print(f"below minimums: {agency}; empty train or validation split", file=sys.stderr)
        return 3

    start = time.monotonic()
    medians = _medians(train_rows)
    y_train = [row["notch"] for row in train_rows]
    y_val = [row["notch"] for row in val_rows]
    active_models = _available_models()
    fitted = {name: _fit(name, train_rows, medians) for name in active_models}
    _stage(timing, "fit", len(train_rows), start)

    start = time.monotonic()
    base = metrics.baseline(y_train, y_val)
    train_window = _window(train_rows)
    val_window = _window(val_rows)
    build_date = _build_date()
    counts = {}
    for value in y_train:
        counts[str(value)] = counts.get(str(value), 0) + 1
    all_scores = {}
    for name in active_models:
        proba = _predict(fitted[name], val_rows, medians)
        sc = metrics.scores(proba, y_val, y_train)
        entry = {
            "scores": base if name == "baseline" else _exportable(sc),
            "n": len(val_rows),
            "train_window": train_window,
            "test_window": val_window,
            "build_date": build_date,
            "train_notch_counts": counts,
        }
        if name != "baseline":
            entry["baseline"] = base
        all_scores[(agency, name, _INPUT_SET)] = entry
    candidates = [m for m in _CANDIDATES if m in active_models]
    passing = [m for m in candidates
               if gate.passes(agency, all_scores[(agency, m, _INPUT_SET)]["scores"], base)[0]]
    selected = max(
        passing or candidates,
        key=lambda name: (
            all_scores[(agency, name, _INPUT_SET)]["scores"]["F0"],
            -all_scores[(agency, name, _INPUT_SET)]["scores"]["ADC"],
        ),
    )
    _stage(timing, "validate", len(val_rows), start)

    start = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp)
        results.export(
            all_scores, (selected, _INPUT_SET),
            staging / "results_a.json", staging / "RESULTS-A-table.md",
        )
        payload = _read_json(staging / "results_a.json")
        table_md = (staging / "RESULTS-A-table.md").read_text(encoding="utf-8")
    payload["dev"] = _DEV
    for row in payload.get("scores", []):
        row["dev"] = _DEV
    _write_json(out / "results_a.json", payload)
    header = (
        f"# Model results ({_DEV})\n\n"
        f"Agency: {agency}\n"
        f"Train window: {train_window}; Validation window: {val_window} "
        f"(test year {test_year} untouched).\n\n"
    )
    (out / "RESULTS-A.md").write_text(header + table_md, encoding="utf-8", newline="\n")
    _write_json(out / "scores.json", {
        "agency": agency,
        "dev": _DEV,
        "train_years": sorted({r["fy"] for r in train_rows}),
        "val_years": [val_year],
        "untouched_test_years": [test_year],
        "selected": {"model": selected, "set": _INPUT_SET},
        "features": list(_FEATURES),
        "passing": passing,
        "purged_train_rows": purged_val,
        "purged_val_rows": purged_val_later,
        "n": len(val_rows),
    })
    _stage(timing, "write", len(all_scores), start)
    _write_json(out / "timing.json", {"rows": len(dev_rows), "dev": _DEV, "stages": timing})
    print(_DEV)
    return 0


def _run(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    agency = _AGENCY[args.agency]
    panel_path = Path(args.panel)
    timing = {}
    _use_input_set(getattr(args, "input_set", None) or _DEFAULT_INPUT_SET)
    if getattr(args, "dev", False):
        return _run_dev(args, out, agency, panel_path, timing)

    # Require and check shared test lock BEFORE reading panel rows on full runs (Item 6 LOCK-REQUIRED)
    if not args.slice:
        from . import lock as shared_lock
        lock_dir = getattr(args, "lock_dir", None)
        if lock_dir is None or not str(lock_dir).strip():
            raise InputError("full run requires --lock-dir (shared test-read lock directory)")
        panel_hash = _sha256(panel_path) if panel_path.is_file() else ""
        try:
            shared_lock.check_test_lock(lock_dir, agency=agency, panel_sha256=panel_hash)
        except shared_lock.TestLockError as exc:
            raise TestAlreadyRead(
                "test rows already read for this agency and panel; refusing a second read") from exc

    start = time.monotonic()
    rows = _label_end_filter(_read_panel(panel_path, agency),
                             getattr(args, "label_end", None), agency)
    _stage(timing, "read", len(rows), start)
    if not rows:
        _write_json(out / "coverage.json", {
            "agency": agency, "rows": 0, "ok": False,
            "minimums": _minimums(), "candidates": {}, "split_year": None,
        })
        _write_json(out / "timing.json", {"rows": 0, "stages": timing})
        print(f"below minimums: {agency}; no panel rows", file=sys.stderr)
        return 3
    if args.slice:
        return _run_slice(args, out, agency, rows, timing)
    return _run_full(args, out, agency, rows, timing)


def build_parser():
    parser = argparse.ArgumentParser(description="R2 model fit runner")
    parser.add_argument("--panel", required=True)
    parser.add_argument("--agency", required=True, choices=tuple(_AGENCY))
    parser.add_argument("--out", required=True)
    parser.add_argument("--slice", action="store_true")
    parser.add_argument("--dev", action="store_true")
    parser.add_argument("--lock-dir", default=None)
    parser.add_argument("--input-set", default=_DEFAULT_INPUT_SET, choices=tuple(_FEATURE_SETS))
    parser.add_argument("--label-end", default=None,
                        help="YYYY-MM-DD: drop rows filed after the agency's last label date")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    errors = (InputError, TestAlreadyRead, OSError, ValueError, KeyError,
              csv.Error, json.JSONDecodeError)
    try:
        return _run(args)
    except errors as exc:
        print("error: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
