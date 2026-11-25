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
