from __future__ import annotations

import json
import math
import re
from pathlib import Path

try:
    import joblib
except ImportError:
    joblib = None
import numpy as np

from . import features

_NOT_GRADED = "Model grades: not graded (missing: {names})"
_NO_PRICE = "Model grades: not computed (no licensed price data for {date})"
_CAVEAT = "scores come from agency-rated companies; an unrated company may differ"
_CRITICAL = ("interest_expense", "total_debt", "operating_income", "total_assets")
_MARKET = ("size", "beta", "se")
_SCORE_LABELS = {
    "F0": "notch exact accuracy",
    "DC": "mean notch distance",
    "ADC": "mean absolute notch distance",
    "stdY": "notch-distance standard deviation",
    "cat_exact": "category exact accuracy",
    "cat_w1": "category within-one accuracy",
    "off2plus": "off-by-two-or-more category rate",
    "log_loss7": "seven-category log loss",
    "ece10": "ten-bin calibration error",
    "ccc_ratio": "CCC-and-below count ratio",
    "base_log_loss": "baseline log loss",
}
_SCALE_PATH = Path(__file__).resolve().parents[2] / "skills/credit-review/data/scale.json"


def _result(state, lines, grades, **extra):
    return {"state": state, "lines": lines, "grades": grades, **extra}


def _read_json(path):
    with Path(path).open(encoding="utf-8") as handle:
        return json.load(handle)


def _end_date(facts, meta):
    for source in (facts, meta):
        for key in ("fy_end", "period_end", "fiscal_year_end", "date", "as_of"):
            value = source.get(key) if isinstance(source, dict) else None
            if value:
                return str(value)[:10]
    raise ValueError("missing fiscal year end")


def _current_values(facts, end):
    rows = list(facts.get("rows") or [])
    dated = [row for row in rows if row.get("period_end")]
    current = [
        row for row in dated if str(row.get("period_end"))[:10] == end
    ] if dated else rows
    return features.flat(current)


def _total_debt(values):
    total = features.total_debt_parts(values)
    return None if total is None else float(total)


def compute_features(facts, end, prices=None):
    """Compute Set 1 and Set 2 features identically to training (crmodel.features)."""
    values = _current_values(facts, end)
    history = _history(facts, values, end)
    s1 = features.set1(history, prices or {})
    s2 = features.set2({"rows": [
        r for r in (facts.get("rows") or [])
        if not r.get("period_end") or str(r.get("period_end"))[:10] == str(end)[:10]
    ]})
    return {"set1": s1, "set2": s2, "total_debt": _total_debt(values)}


def _critical_missing(values):
    missing = []
    for name in _CRITICAL:
        value = _total_debt(values) if name == "total_debt" else values.get(name)
        if value is None:
            missing.append(name)
        elif name == "interest_expense" and float(value) <= 0:
            missing.append(name)
    return missing


def _history(facts, values, end):
    grouped = {}
    undated = []
    for row in facts.get("rows") or []:
        period = str(row.get("period_end") or "")[:10]
        if not period:
            undated.append(row)
        elif period <= end:
            grouped.setdefault(period[:4], []).append(row)
    if not grouped:
        grouped[end[:4]] = undated
    rows = []
    for year in sorted(grouped)[-3:]:
        item = features.flat(grouped[year])
        if item.get("long_term_debt") is None and item.get("debt_noncurrent") is not None:
            item["long_term_debt"] = item["debt_noncurrent"]
        period_end = max(
            (str(row.get("period_end") or end)[:10] for row in grouped[year]),
            default=end,
        )
        item.update(fy=int(year), fy_end=period_end)
        rows.append(item)
    if not rows or rows[-1]["fy"] != int(end[:4]):
        rows.append(dict(values, fy=int(end[:4]), fy_end=end))
    return rows[-3:]


def _permno(model_dir, cik):
    path = Path(model_dir) / "cik_permno.json"
    if not path.is_file():
        return None
    payload = _read_json(path)
    raw = str(cik or "")
    padded = raw.zfill(10)
    for key in (padded, raw, str(int(raw)) if raw.isdigit() else raw):
        value = payload.get(key)
        if isinstance(value, dict):
            value = value.get("permno")
        if value is not None:
            return str(value)
    return None


def _prices(env):
    raw = env.get("CREDIT_REVIEW_PRICE_DIR") if isinstance(env, dict) else None
    if not raw:
        return {}
    path = Path(raw) / "prices.json"
    if not path.is_file():
        return {}
    payload = _read_json(path)
    cpi = payload.get("cpi") or {}
    payload["cpi"] = {
        int(year) if str(year).isdigit() else year: value
        for year, value in cpi.items()
    }
    return payload


def _has_price_row(prices, stock_key, end):
    stocks = prices.get("stocks") or {}
    rows = stocks.get(stock_key)
    if rows is None:
        rows = stocks.get(int(stock_key)) if str(stock_key).isdigit() else None
    return any(str(row[0])[:10] <= end for row in (rows or []))


def _selected(model_dir):
    payload = _read_json(Path(model_dir) / "results_a.json")
    selected = payload.get("selected") or {}
    model_name, input_set = selected.get("model"), selected.get("set")
    rows = [
        row for row in payload.get("scores", [])
        if row.get("selected") and row.get("model") == model_name
        and row.get("set") == input_set
    ]
    if not model_name or not input_set or not rows:
        raise ValueError("results_a.json has no selected score rows")
    return model_name, input_set, rows


def _artifact_path(model_dir, agency, model_name, input_set):
    safe = re.sub(r"[^A-Za-z0-9]+", "_", agency).strip("_")
    for stem in (f"{agency}_{model_name}_{input_set}", f"{safe}_{model_name}_{input_set}"):
        for ext in (".joblib", ".json"):
            cand = Path(model_dir) / "models" / f"{stem}{ext}"
            if cand.is_file():
                return cand
    raise FileNotFoundError(Path(model_dir) / "models" / f"{agency}_{model_name}_{input_set}.joblib")


class _JsonLinearModel:
    """Lightweight JSON-serialized notch probability model (for stdlib+numpy inference without joblib)."""
    def __init__(self, weights, intercept, sigma=1.0):
        self.weights = np.asarray(weights, dtype=float)
        self.intercept = float(intercept)
        self.sigma = max(float(sigma), 1e-6)
        self.classes_ = np.arange(1, 22, dtype=int)

    def predict_proba(self, matrix):
        x = np.asarray(matrix, dtype=float)
        preds = x @ self.weights + self.intercept
        grid = self.classes_[None, :].astype(float)
        logits = -0.5 * ((preds[:, None] - grid) / self.sigma) ** 2
        logits -= logits.max(axis=1, keepdims=True)
        probs = np.exp(logits)
        probs /= probs.sum(axis=1, keepdims=True)
        return probs


def _load_artifact(path):
    path = Path(path)
    if path.suffix.lower() == ".json":
        payload = _read_json(path)
        names = payload.get("features")
        embedded = payload.get("train_medians")
        model = _JsonLinearModel(
            payload["weights"], payload.get("intercept", 10.0), payload.get("sigma", 1.0)
        )
        if not names:
            raise ValueError("model artifact lacks a model or feature order")
        return model, list(names), embedded
    if joblib is None:
        raise ImportError("joblib is required to load .joblib model artifacts")
    payload = joblib.load(path)
    if isinstance(payload, dict):
        model = payload.get("model", payload.get("estimator"))
        names = payload.get("features")
        embedded = payload.get("train_medians")
    else:
        model, names, embedded = payload, None, None
    if model is None or not names:
        raise ValueError("model artifact lacks a model or feature order")
    return model, list(names), embedded


def _lookup(container, path):
    current = container
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current


def _named(container, agency, input_set, name, embedded=None):
    paths = (
        (name,), (agency, name), (input_set, name),
        (agency, input_set, name), (input_set, agency, name),
    )
    value = None
    for source in (container, embedded):
        if not isinstance(source, dict):
            continue
        for path in paths:
            found = _lookup(source, path)
            if found is not None:
                value = found
    return value


def _finite(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _not_graded(names):
    unique = list(dict.fromkeys(names))
    return _result(
        "not graded", [_NOT_GRADED.format(names=", ".join(unique))], [],
        missing=unique,
    )


def _no_price(end):
    return _result("no price", [_NO_PRICE.format(date=end)], [], date=end)


def _probabilities(model, matrix):
    raw = np.asarray(model.predict_proba(matrix), dtype=float)
    if raw.shape == (len(matrix), 21):
        proba = raw
    else:
        classes = getattr(model, "classes_", None)
        if classes is None or raw.shape != (len(matrix), len(classes)):
            raise ValueError("model did not return notch probabilities")
        proba = np.zeros((len(matrix), 21))
        for column, notch in enumerate(classes):
            proba[:, int(notch) - 1] = raw[:, column]
    if not np.isfinite(proba).all() or (proba < 0).any():
        raise ValueError("invalid model probabilities")
    if not np.allclose(proba.sum(axis=1), 1.0, rtol=0, atol=1e-9):
        raise ValueError("model probabilities do not sum to one")
    return proba


def _scale():
    return _read_json(_SCALE_PATH)


def _grade_name(agency, notch, table):
    name = re.sub(r"[^a-z]", "", agency.casefold())
    column = "moodys" if "mood" in name else "sp_fitch"
    for grade, value in table[column].items():
        if value == notch:
            return grade
    raise ValueError(f"no grade for notch {notch}")


def _category(notch, table):
    for name, first, last in table["categories"]:
        if first <= notch <= last:
            return name
    raise ValueError(f"no category for notch {notch}")


def _number(value):
    return format(float(value), ".12g")


def _window(value):
    if isinstance(value, (list, tuple)):
        return f"FY{value[0]}-FY{value[-1]}"
    text = str(value)
    years = re.findall(r"\d{4}", text)
    return f"FY{years[0]}-FY{years[-1]}" if len(years) > 1 else text


def _score_lines(row, agency, model_name, input_set):
    scores = row.get("scores") or {}
    baselines = row.get("baseline") or {}
    lines = []
    for metric, label in _SCORE_LABELS.items():
        if metric not in scores:
            continue
        comparison = " vs baseline" if metric in baselines else ""
        line = (
            f"Model grades: {agency} {label}{comparison}: test "
            f"{_number(scores[metric])} "
            f"[data:results_a.json#{agency}.{model_name}.{input_set}.{metric}]"
        )
        if metric in baselines:
            line += (
                f"; baseline {_number(baselines[metric])} "
                f"[data:results_a.json#{agency}.baseline.{input_set}.{metric}]"
            )
        lines.append(line)
    return lines


def _range_names(values, ranges, names, agency, input_set):
    flagged = []
    for name in names:
        limits = _named(ranges, agency, input_set, name)
        if limits is None:
            continue
        if isinstance(limits, dict):
            low = limits.get("p1", limits.get("low"))
            high = limits.get("p99", limits.get("high"))
        else:
            low, high = limits
        value = _finite(values.get(name))
        if value is not None and low is not None and high is not None:
            if value < float(low) or value > float(high):
                flagged.append(name)
    return flagged


def grade(facts: dict, meta: dict, model_dir: Path, env: dict) -> dict:
    model_dir = Path(model_dir)
    end = _end_date(facts, meta)
    values = _current_values(facts, end)
    missing = _critical_missing(values)
    if missing:
        return _not_graded(missing)

    model_name, input_set, rows = _selected(model_dir)
    disclosure = ""
    if input_set == "set1":
        stock_key = _permno(model_dir, meta.get("cik") or facts.get("cik"))
        prices = _prices(env)
        if stock_key is None or not _has_price_row(prices, stock_key, end):
            return _no_price(end)
        history = _history(facts, values, end)
        history[-1]["stock_key"] = stock_key
        computed = features.set1(history, prices)
        pieces = computed["coverage_pieces"]
        raw_values = {
            "coverage_1": pieces[0], "coverage_2": pieces[1],
            "coverage_3": pieces[2], "coverage_4": pieces[3],
            "op_margin": computed["op_margin"], "ltd_ta": computed["ltd_ta"],
            "td_ta": computed["td_ta"], "size": computed["size"],
            "beta": computed["beta"], "se": computed["se"],
        }
        means = prices.get("fy_means") or {}
        for name in ("beta", "se"):
            mean = means.get(name)
            if raw_values[name] is not None and mean:
                raw_values[name] /= float(mean)
        disclosure = computed["disclosure"]
    elif input_set == "acct":
        # Accounting-only model: the seven Set 1 accounting inputs, no price data needed.
        history = _history(facts, values, end)
        computed = features.set1(history, None)
        pieces = computed["coverage_pieces"]
        raw_values = {
            "coverage_1": pieces[0], "coverage_2": pieces[1],
            "coverage_3": pieces[2], "coverage_4": pieces[3],
            "op_margin": computed["op_margin"], "ltd_ta": computed["ltd_ta"],
            "td_ta": computed["td_ta"],
        }
        disclosure = computed["disclosure"]
    elif input_set == "set2":
        raw_values = features.set2({"rows": [
            {"line": name, "value": value} for name, value in values.items()
        ]})
    else:
        raise ValueError(f"unknown input set: {input_set}")

    market_missing = [
        name for name in _MARKET if _finite(raw_values.get(name)) is None
    ] if input_set == "set1" else []
    if market_missing:
        return _not_graded(market_missing)

    medians = _read_json(model_dir / "train_medians.json")
    ranges = _read_json(model_dir / "ranges.json")
    loaded = []
    missing_noncritical = []
    for row in rows:
        agency = str(row["agency"])
        model, names, embedded = _load_artifact(
            _artifact_path(model_dir, agency, model_name, input_set)
        )
        loaded.append((row, model, names, embedded))
        for name in names:
            if _finite(raw_values.get(name)) is None and name not in missing_noncritical:
                missing_noncritical.append(name)
    if len(missing_noncritical) > 1:
        return _not_graded(missing_noncritical)

    imputed_lines = []
    matrices = []
    all_values = []
    for row, model, names, embedded in loaded:
        agency = str(row["agency"])
        current = {}
        for name in names:
            value = _finite(raw_values.get(name))
            if value is None:
                median = _finite(_named(
                    medians, agency, input_set, name, embedded
                ))
                if median is None:
                    raise ValueError(f"missing training median: {name}")
                value = median
                line = (
                    f"Model grades: imputed {name} with training median "
                    f"{_number(value)} [data:train_medians.json#{name}]"
                )
                if line not in imputed_lines:
                    imputed_lines.append(line)
            current[name] = value
        matrices.append([[current[name] for name in names]])
        all_values.append(current)

    table = _scale()
    lines = list(imputed_lines)
    grades = []
    for (row, model, names, _), matrix, current in zip(loaded, matrices, all_values):
        agency = str(row["agency"])
        notch = int(np.argmax(_probabilities(model, np.asarray(matrix))[0])) + 1
        grade_name = _grade_name(agency, notch, table)
        category = _category(notch, table)
        grades.append({
            "agency": agency, "notch": notch,
            "grade": grade_name, "category": category,
        })
        lines.append(
            f"Model grades: {agency} predicted {grade_name} "
            f"(notch {notch}, category {category}) "
            f"[data:model_grades.json#{agency}.notch]"
        )
        training = _window(row["train_window"])
        testing = _window(row["test_window"])
        lines.extend([
            f"Model grades: training window {training} "
            f"[data:results_a.json#{agency}.{model_name}.{input_set}.train_window]",
            f"Model grades: test window {testing} "
            f"[data:results_a.json#{agency}.{model_name}.{input_set}.test_window]",
            f"Model grades: model build date {row['build_date']} "
            f"[data:results_a.json#{agency}.{model_name}.{input_set}.build_date]",
        ])
        lines.extend(_score_lines(row, agency, model_name, input_set))
        reviewed_match = re.search(r"\d{4}", str(meta.get("fy") or end))
        tested_years = re.findall(r"\d{4}", str(row["test_window"]))
        reviewed = int(reviewed_match.group()) if reviewed_match else None
        tested = max(map(int, tested_years)) if tested_years else None
        if reviewed is not None and tested is not None and reviewed > tested:
            lines.append(
                f"model tested up to FY{tested}; reviewed FY{reviewed} is later"
            )
        flagged = _range_names(current, ranges, names, agency, input_set)
        if flagged:
            lines.append(
                "input outside training 1st-99th percentile: " + ", ".join(flagged)
            )
        if disclosure:
            lines.append(
                f"Model grades: {disclosure} [data:model_inputs.json#n_years]"
            )
        lines.append(_CAVEAT)
    return _result("graded", lines, grades, imputed=missing_noncritical)
