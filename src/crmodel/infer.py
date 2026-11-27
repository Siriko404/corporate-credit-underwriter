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
# Amendment 2 (owner, 2026-11-26): grade from the latest fiscal year the licensed prices cover.
_NO_LICENSED = "no licensed market data for any fiscal year to {year}"
_AS_OF = "as of FY{fy} (licensed market data ends {data_end})"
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


def runtime_versions() -> dict[str, str]:
    """Return runtime library versions used to guard against sklearn unpickle drift (G4)."""
    import sys as _sys
    import scipy as _scipy
    out = {
        "python": f"{_sys.version_info.major}.{_sys.version_info.minor}",
        "numpy": getattr(np, "__version__", ""),
        "scipy": getattr(_scipy, "__version__", ""),
    }
    try:
        import sklearn as _sk
        out["scikit-learn"] = getattr(_sk, "__version__", "")
    except ImportError:
        out["scikit-learn"] = ""
    if joblib is not None:
        out["joblib"] = getattr(joblib, "__version__", "")
    return out


def check_versions(recorded: dict | None) -> str | None:
    """Return mismatch reason if recorded sklearn/library version differs from runtime, else None."""
    if not isinstance(recorded, dict) or not recorded:
        return None
    cur = runtime_versions()
    for pkg in ("scikit-learn", "joblib"):
        rec = str(recorded.get(pkg) or "").strip()
        now = str(cur.get(pkg) or "").strip()
        if rec and now != rec:
            return f"version mismatch ({pkg}: fitted {rec}, runtime {now or 'missing'})"
    return None


def _current_values(facts, end):
    rows = list(facts.get("rows") or [])
    dated = [row for row in rows if row.get("period_end")]
    current = [
        row for row in dated if str(row.get("period_end"))[:10] == end
    ] if dated else rows
    return features.normalize_accounting(features.flat(current))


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


_PRICE_CACHE = {}


def _prices(env):
    raw = env.get("CREDIT_REVIEW_PRICE_DIR") if isinstance(env, dict) else None
    if not raw:
        return {}
    path = Path(raw) / "prices.json"
    if not path.is_file():
        return {}
    stamp = (str(path), path.stat().st_mtime_ns)
    if stamp in _PRICE_CACHE:
        return _PRICE_CACHE[stamp]
    payload = _read_json(path)
    _PRICE_CACHE.clear()
    _PRICE_CACHE[stamp] = payload
    cpi = payload.get("cpi") or {}
    payload["cpi"] = {
        int(year) if str(year).isdigit() else year: value
        for year, value in cpi.items()
    }
    return payload


def _data_end(prices):
    """Last day of the licensed daily index in the price file, or None."""
    days = [str(row[0])[:10] for row in (prices.get("index") or []) if row]
    return max(days) if days else None


def _runtime_link(prices, cik, day):
    """Stock key valid on day from the price file's CIK links (Compustat+CCM rules of r1_labels)."""
    links = prices.get("links") or {}
    raw = str(cik or "")
    for key in (raw.zfill(10), raw, str(int(raw)) if raw.isdigit() else raw):
        windows = links.get(key)
        if windows:
            hits = {str(w[0]) for w in windows if str(w[1])[:10] <= day <= str(w[2])[:10]}
            return hits.pop() if len(hits) == 1 else None
    return None


def _stock_key(model_dir, prices, cik, day):
    return _runtime_link(prices, cik, day) or _permno(model_dir, cik)


def _annual_ends(facts, end):
    """Fiscal year ends in facts (balance-sheet dates of total assets), newest first, on or before end."""
    ends = {str(row.get("period_end"))[:10] for row in facts.get("rows") or []
            if row.get("line") == "total_assets" and row.get("period_end")}
    ends.add(str(end)[:10])
    return sorted((e for e in ends if e <= str(end)[:10]), reverse=True)


def _cpi_at(prices, day, fy):
    monthly = prices.get("cpi_monthly") or {}
    if monthly:
        eligible = [m for m in sorted(monthly) if m <= str(day)[:7]]
        if eligible:
            return float(monthly[eligible[-1]])
    value = (prices.get("cpi") or {}).get(fy)
    return float(value) if value is not None else None


def _fy_means(model_dir, fy):
    """Cross-sectional mean of raw beta and se for fiscal year fy in the training panel (build_panel._standardize)."""
    path = Path(model_dir) / "fy_means.json"
    if not path.is_file():
        return None
    entry = _read_json(path).get(str(fy))
    if not isinstance(entry, dict) or not entry.get("beta") or not entry.get("se"):
        return None
    return {"beta": float(entry["beta"]), "se": float(entry["se"])}


def _price_gap_status(prices, stock_key, end):
    """Return (ok, detail_reason) checking MAX_PRICE_GAP_DAYS between last price row and fy_end."""
    from datetime import date as _date
    stocks = prices.get("stocks") or {}
    rows = stocks.get(stock_key)
    if rows is None:
        rows = stocks.get(int(stock_key)) if str(stock_key).isdigit() else None
    eligible = [str(row[0])[:10] for row in (rows or []) if str(row[0])[:10] <= end]
    if not eligible:
        return False, f"no price row on or before {end}"
    last_day = max(eligible)
    gap = (_date.fromisoformat(end) - _date.fromisoformat(last_day)).days
    if gap > features.MAX_PRICE_GAP_DAYS:
        return False, f"last price {last_day} exceeds {features.MAX_PRICE_GAP_DAYS}-day max gap for {end}"
    return True, ""


def _has_price_row(prices, stock_key, end):
    ok, _ = _price_gap_status(prices, stock_key, end)
    return ok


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
    ver_file = path.parents[1] / "model_versions.json"
    if ver_file.is_file():
        mismatch = check_versions(_read_json(ver_file))
        if mismatch:
            raise RuntimeError(mismatch)
    if joblib is None:
        raise ImportError("joblib is required to load .joblib model artifacts")
    payload = joblib.load(path)
    if isinstance(payload, dict) and payload.get("versions"):
        mismatch = check_versions(payload["versions"])
        if mismatch:
            raise RuntimeError(mismatch)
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


def _no_price(end, reason=""):
    reason = reason or f"no licensed price data for {end}"
    line = f"Model grades: not computed for FY end {end} ({reason})"
    return _result("no price", [line], [], date=end, reason=reason)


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
    return format(round(float(value), 4), ".4g")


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
    _SUMMARY_METRICS = ("F0", "DC", "cat_w1", "log_loss7", "ece10")
    for metric in _SUMMARY_METRICS:
        label = _SCORE_LABELS[metric]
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

    model_name, input_set, rows = _selected(model_dir)
    if missing and input_set != "set1":
        return _not_graded(missing)
    disclosure = ""
    as_of = ""
    if input_set == "set1":
        prices = _prices(env)
        data_end = _data_end(prices)
        cik = meta.get("cik") or facts.get("cik")
        chosen = None
        for candidate in _annual_ends(facts, end):
            stock_key = _stock_key(model_dir, prices, cik, candidate)
            if stock_key is None:
                continue
            price_ok, _reason = _price_gap_status(prices, stock_key, candidate)
            if price_ok:
                chosen = (candidate, stock_key)
                break
        if chosen is None:
            year = data_end[:4] if data_end else "?"
            return _no_price(end, reason=_NO_LICENSED.format(year=year))
        end_used, stock_key = chosen
        values = _current_values(facts, end_used)
        missing = _critical_missing(values)
        if missing:
            return _not_graded(missing)
        history = _history(facts, values, end_used)
        history[-1]["stock_key"] = stock_key
        fy_used = history[-1]["fy"]
        # Training divisors (build_panel._standardize, copied by r2_fit): a model dir that has fy_means.json
        # must hold the graded fiscal year; a model dir without it keeps the price file's fy_means (legacy).
        if (Path(model_dir) / "fy_means.json").is_file():
            means_fy = _fy_means(model_dir, fy_used)
            if means_fy is None:
                return _not_graded([f"training-year mean of beta and se for FY{fy_used}"])
        else:
            means_fy = prices.get("fy_means") or {}
        local = dict(prices)
        local["cpi"] = {**(prices.get("cpi") or {}), fy_used: _cpi_at(prices, end_used, fy_used)}
        local["fy_means"] = means_fy
        as_of = _AS_OF.format(fy=fy_used, data_end=data_end)
        prices = local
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

    return _score(model_dir, meta, end, model_name, input_set, rows, raw_values, disclosure, as_of)


def _score(model_dir, meta, end, model_name, input_set, rows, raw_values, disclosure, as_of, fill_all=False):
    """Apply the selected model to one input vector (shared by grade and grade_bulk).

    fill_all=True (grade_bulk, training parity): every absent input takes the training median, as r2_fit._matrix
    did for every training row; each filled input is stated in the lines.
    """
    market_missing = [
        name for name in _MARKET if _finite(raw_values.get(name)) is None
    ] if input_set == "set1" else []
    if market_missing and not fill_all:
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
    if len(missing_noncritical) > 1 and not fill_all:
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
                if name in _MARKET:
                    # Licensed-derived: the agent sees that a market input was filled, never which or its value.
                    line = "Model grades: imputed a market input with its training median"
                else:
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
            + (f"{as_of} " if as_of else "")
            + f"(notch {notch}, category {category}) "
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
            # Market inputs are licensed-derived: never named to the agent.
            shown = [n for n in flagged if n not in _MARKET]
            if len(shown) < len(flagged):
                shown.append("a market input")
            lines.append(
                "input outside training 1st-99th percentile: " + ", ".join(shown)
            )
        if disclosure:
            lines.append(
                f"Model grades: {disclosure} [data:model_inputs.json#n_years]"
            )
        lines.append(_CAVEAT)
    return _result("graded", lines, grades, imputed=missing_noncritical, as_of=as_of)


_NO_COVERED_FILING = ("no first-filed 10-K for a fiscal year the licensed market data cover "
                      "(licensed market data end {data_end})")


def grade_bulk(meta: dict, model_dir: Path, env: dict, companyfacts_zip: Path) -> dict:
    """Grade from the bulk SEC companyfacts file on this machine with the training panel's own code path.

    The agent's fetched facts are not used: r2_panel.build_snapshots (first-filed 10-K snapshots, the panel's tag
    rules and fallback tags) and build_panel._history (up to 3 first-filed years) give the input vector for the
    latest fiscal year the licensed prices cover (Amendment 2). Absent inputs take the training median, as in
    training, and are stated. Reasons: no CIK link or no licensed price row at all -> no licensed market data;
    linked and priced but no first-filed 10-K in the covered window -> a different, stated reason.
    """
    from . import build_panel, r2_panel
    model_dir = Path(model_dir)
    model_name, input_set, rows = _selected(model_dir)
    if input_set != "set1":
        raise ValueError("grade_bulk serves the set1 model only")
    prices = _prices(env)
    data_end = _data_end(prices)
    year = data_end[:4] if data_end else "?"
    raw_cik = meta.get("cik")
    if raw_cik in (None, ""):
        return _not_graded(["cik"])
    cik = str(int(str(raw_cik))).zfill(10)
    end = str(meta.get("latest_fy_end") or meta.get("fy_end") or "")[:10] or (data_end or "")
    docs = dict(r2_panel.iter_companyfacts(companyfacts_zip, [cik]))
    doc = docs.get(cik)
    snaps = r2_panel.build_snapshots(doc, r2_panel._tag_rules(), None) if doc else []
    ever_linked = any(_stock_key(model_dir, prices, cik, d) for d in (end, data_end) if d)
    windows = (prices.get("links") or {}).get(cik) or []
    stocks = prices.get("stocks") or {}
    any_price = any(stocks.get(str(w[0])) for w in windows) or bool(_permno(model_dir, cik) and stocks.get(_permno(model_dir, cik)))
    chosen = None
    for snap in sorted(snaps, key=lambda x: x["fy_end"], reverse=True):
        day = snap["fy_end"].isoformat()
        key = _stock_key(model_dir, prices, cik, day)
        if key is None:
            continue
        ok, _ = _price_gap_status(prices, key, day)
        if ok:
            chosen = (snap, key)
            break
    if chosen is None:
        if not windows and not _permno(model_dir, cik) or not any_price:
            return _no_price(end, reason=_NO_LICENSED.format(year=year))
        return _no_price(end, reason=_NO_COVERED_FILING.format(data_end=data_end))
    snap, stock_key = chosen
    first_rows, _prov = build_panel._first_filed(snap)
    values = features.flat(first_rows)
    filing = {"fy": snap["fy"], "fy_end": snap["fy_end"]}
    history = build_panel._history(cik, filing, snaps, values)
    history[-1]["stock_key"] = stock_key
    fy_used = int(snap["fy"])
    if (model_dir / "fy_means.json").is_file():
        means_fy = _fy_means(model_dir, fy_used)
        if means_fy is None:
            return _not_graded([f"training-year mean of beta and se for FY{fy_used}"])
    else:
        means_fy = prices.get("fy_means") or {}
    end_used = snap["fy_end"].isoformat()
    local = dict(prices)
    local["cpi"] = {**(prices.get("cpi") or {}), fy_used: _cpi_at(prices, end_used, fy_used)}
    computed = features.set1(history, local)
    pieces = computed["coverage_pieces"]
    raw_values = {
        "coverage_1": pieces[0], "coverage_2": pieces[1],
        "coverage_3": pieces[2], "coverage_4": pieces[3],
        "op_margin": computed["op_margin"], "ltd_ta": computed["ltd_ta"],
        "td_ta": computed["td_ta"], "size": computed["size"],
        "beta": computed["beta"], "se": computed["se"],
    }
    for name in ("beta", "se"):
        mean = means_fy.get(name)
        if raw_values[name] is not None and mean:
            raw_values[name] /= float(mean)
    as_of = _AS_OF.format(fy=fy_used, data_end=data_end)
    result = _score(model_dir, meta, end, model_name, input_set, rows, raw_values,
                    computed["disclosure"], as_of, fill_all=True)
    result["source"] = "bulk SEC companyfacts, training snapshot code"
    return result
