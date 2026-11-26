from numbers import Real

SCORE_KEYS = ("F0", "cat_exact", "cat_w1", "ADC", "off2plus")


def passes(agency, s, b):
    checks = (
        ("F0", s["F0"] > b["F0"]),
        ("cat_exact", s["cat_exact"] > b["cat_exact"]),
        ("cat_w1", s["cat_w1"] > b["cat_w1"]),
        ("ADC", s["ADC"] < b["ADC"]),
        ("off2plus", s["off2plus"] <= b["off2plus"]),
    )
    if all(ok for _, ok in checks):
        return True, ""
    detail = ", ".join(f"{k}={s[k]:.3f}" for k in SCORE_KEYS)
    return False, f"{agency}: not used (did not beat the baseline; scores {detail})"


def calibrated(s, b):
    ratio = s["ccc_ratio"]
    return (
        s["log_loss7"] < b["log_loss7"]
        and s["ece10"] <= 0.10
        and ratio is not None
        and 0.5 <= ratio <= 2.0
    )


def _numbers(obj, prefix=()):
    if isinstance(obj, dict):
        found = {}
        for key, value in obj.items():
            found.update(_numbers(value, prefix + (key,)))
        return found
    if isinstance(obj, Real) and not isinstance(obj, bool):
        return {prefix: float(obj)}
    return {}


def _refit_drift(refits):
    if not refits:
        return 0.0
    if isinstance(refits, dict):
        if all(isinstance(value, dict) for value in refits.values()):
            runs = [refits]
        else:
            runs = [
                {year: score}
                for year, scores in refits.items()
                for score in scores
            ]
    else:
        runs = list(refits)
    values = [_numbers(run) for run in runs]
    common = set(values[0]).intersection(*(set(value) for value in values[1:]))
    return max(
        (
            max(value[key] for value in values) - min(value[key] for value in values)
            for key in common
        ),
        default=0.0,
    )


def stability(per_year, base, refits):
    base_value = base["cat_w1"] if isinstance(base, dict) else base
    threshold = base_value - 0.10
    worst_year = None
    worst = None
    for year, scores in per_year.items():
        within1 = scores["cat_w1"]
        if worst is None or within1 < worst:
            worst, worst_year = within1, year
    ok = worst >= threshold
    warning = (
        None
        if ok
        else f"stability warning: {worst_year} within1 {worst:.3f} below {threshold:.3f}"
    )
    return {
        "worst_within1": worst,
        "threshold": threshold,
        "ok": ok,
        "warning": warning,
        "refit_drift": _refit_drift(refits),
    }


import hashlib
import json
from pathlib import Path

BAR_PATH = Path(__file__).with_name("bar.json")
# Addendum (Amendment 3): criterion 4 by log loss and Brier only; bar.json itself is never edited.
BAR_AMENDED_PATH = Path(__file__).with_name("bar_amended.json")


def load_bar(bar_path=None):
    """Load the fixed bar JSON and return (bar_dict, sha256_hex)."""
    path = Path(bar_path) if bar_path is not None else BAR_PATH
    raw = path.read_bytes()
    return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()


def _num(scores, key):
    """A score as float; None when absent or not finite (the bar fails closed on None)."""
    if not isinstance(scores, dict):
        return None
    value = scores.get(key)
    if isinstance(value, bool) or not isinstance(value, Real):
        return None
    value = float(value)
    return value if value == value else None


def _gt(a, b):
    return a is not None and b is not None and a > b


def _ge(a, b):
    return a is not None and b is not None and a >= b


def _le(a, b):
    return a is not None and b is not None and a <= b


OPROBIT_NAMES = ("ordered_probit", "oprobit")


def evaluate_bar(agency, chosen_scores, baseline_scores, oprobit_scores=None,
                 *, chosen_name="chosen", bar_path=None):
    """Evaluate the four fixed relative criteria on test scores (bar.json v2).

    Fails closed: a missing or non-finite score fails its criterion. The ordered probit
    comparison is skipped only when the chosen model is the ordered probit itself.
    """
    bar, bar_sha = load_bar(bar_path)
    version = str(bar.get("version"))
    if version not in ("2.0", "2.1"):
        raise ValueError(f"bar version {version!r} is neither the fixed v2.0 bar nor its v2.1 addendum")
    if version == "2.1":
        recorded_sha = load_bar(BAR_PATH)[1]
        if (bar.get("amends") or {}).get("sha256") != recorded_sha:
            raise ValueError("bar addendum does not amend the recorded bar.json")
    c, b = chosen_scores, baseline_scores
    is_op = chosen_name in OPROBIT_NAMES
    op = None if is_op else oprobit_scores

    # 1. Beat comparators: naive (cat_w1 higher AND log_loss7 lower), ordered probit (either).
    beats_naive = _gt(_num(c, "cat_w1"), _num(b, "cat_w1")) and _gt(_num(b, "log_loss7"), _num(c, "log_loss7"))
    beats_oprobit = True if is_op else (
        _gt(_num(c, "cat_w1"), _num(op, "cat_w1")) or _gt(_num(op, "log_loss7"), _num(c, "log_loss7")))
    c1_ok = bool(beats_naive and beats_oprobit)

    # 2. Rank ordering: each AUC higher than naive and not lower than the ordered probit.
    def _auc_ok(key, optional):
        mine = _num(c, key)
        if mine is None and optional:
            return True, "skipped (no row of that class in the test years)"
        ok = _gt(mine, _num(b, key)) and (is_op or _ge(mine, _num(op, key)))
        return bool(ok), ""
    ig_ok, _ = _auc_ok("auc_ig_hy", optional=False)
    wk_ok, wk_note = _auc_ok("auc_weakest", optional=True)
    c2_ok = ig_ok and wk_ok

    # 3. Exact and within-one-notch accuracy: higher than naive; F_w1 not lower than the ordered probit.
    f0_ok = _gt(_num(c, "F0"), _num(b, "F0"))
    fw1_ok = _gt(_num(c, "F_w1"), _num(b, "F_w1")) and (is_op or _ge(_num(c, "F_w1"), _num(op, "F_w1")))
    c3_ok = bool(f0_ok and fw1_ok)

    # 4. v2.0: log_loss7, brier7 and ece10 each no higher than naive.
    #    v2.1 addendum: log_loss7 and brier7 only; ece10 reported (chosen, naive, ordered probit), not scored.
    scored = ("log_loss7", "brier7", "ece10") if version == "2.0" else ("log_loss7", "brier7")
    cal = {key: _le(_num(c, key), _num(b, key)) for key in scored}
    c4_ok = all(cal.values())
    if version == "2.1":
        cal["ece10_reported"] = {"chosen": _num(c, "ece10"), "naive": _num(b, "ece10"),
                                 "ordered_probit": _num(oprobit_scores, "ece10")}

    passed = c1_ok and c2_ok and c3_ok and c4_ok
    pick = lambda d, keys: {k: _num(d, k) for k in keys}
    keys = ("cat_w1", "log_loss7", "auc_ig_hy", "auc_weakest", "F0", "F_w1", "brier7", "ece10")
    criteria = {
        "beat_comparators": {"pass": c1_ok, "beats_naive": bool(beats_naive), "beats_oprobit": bool(beats_oprobit)},
        "rank_ordering": {"pass": c2_ok, "ig_hy": ig_ok, "weakest": wk_ok, "weakest_note": wk_note},
        "notch_accuracy": {"pass": c3_ok, "F0": bool(f0_ok), "F_w1": bool(fw1_ok)},
        "calibration": {"pass": c4_ok, **cal},
    }
    failed = [k for k, v in criteria.items() if not v["pass"]]
    reason = "" if passed else f"{agency}: missed bar criteria ({', '.join(failed)})"
    return {
        "agency": agency,
        "passed": passed,
        "bar_sha256": bar_sha,
        "bar_version": version,
        "chosen": chosen_name,
        "criteria": criteria,
        "scores": {"chosen": pick(c, keys), "naive": pick(b, keys),
                   "ordered_probit": pick(oprobit_scores, keys)},
        "reason": reason,
    }
