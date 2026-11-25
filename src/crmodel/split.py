"""Temporal splits, coverage floors and leakage audit for the rating model.

A panel row is a dict with ``agency``, ``cik``, ``fy``, ``filed`` (a date or
ISO string) and either ``category`` or ``notch``. No licensed data or
borrower-specific values live here.
"""
import datetime as dt
import json
from collections import defaultdict

FIT_STEPS = ("scaler", "imputer", "model")
INITIAL_TRAIN_YEARS = 5
MIN_TRAIN_N = 500
MIN_TRAIN_YEARS = 5
MIN_TRAIN_FIRMS = 100
MIN_TEST_N = 200
MIN_CATEGORIES = 5
EMBARGO_DAYS = 365


def _filed(row):
    value = row["filed"]
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value)[:10])


_CATEGORY_BOUNDS = ((4, "AAA-AA"), (7, "A"), (10, "BBB"), (13, "BB"),
                    (16, "B"), (19, "CCC"), (21, "CC-C"))


def _category(row):
    if "category" in row:
        return row["category"]
    notch = row.get("notch")
    if notch is None:
        return "unknown"
    for upper, name in _CATEGORY_BOUNDS:
        if notch <= upper:
            return name
    return "CC-C"


def _partition(panel, split_year):
    train = [r for r in panel if r["fy"] <= split_year]
    test = [r for r in panel if r["fy"] > split_year]
    return train, test


def coverage(panel, split_year):
    """Coverage counts and floor verdict per agency, split on fiscal year."""
    by_agency = defaultdict(list)
    for row in panel:
        by_agency[row["agency"]].append(row)
    result = {}
    for agency, rows in by_agency.items():
        train, test = _partition(rows, split_year)
        train_n = len({(r["cik"], r["fy"]) for r in train})
        test_n = len({(r["cik"], r["fy"]) for r in test})
        years = len({r["fy"] for r in train})
        firms = len({r["cik"] for r in train})
        cats_train = len({_category(r) for r in train})
        cats_test = len({_category(r) for r in test})
        ok = (train_n >= MIN_TRAIN_N
              and years >= MIN_TRAIN_YEARS
              and firms >= MIN_TRAIN_FIRMS
              and test_n >= MIN_TEST_N
              and cats_train >= MIN_CATEGORIES
              and cats_test >= MIN_CATEGORIES)
        result[agency] = {
            "train_n": train_n,
            "train_years": years,
            "train_firms": firms,
            "test_n": test_n,
            "cats_train": cats_train,
            "cats_test": cats_test,
            "ok": ok,
        }
    return result


def owner_report(cov, path):
    """Write coverage per agency as JSON, with LF endings."""
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(cov, fh, indent=2, sort_keys=True, ensure_ascii=False)
        fh.write("\n")


def temporal(panel, split_year):
    """Split on fiscal year, asserting the two filing-date windows do not overlap."""
    train, test = _partition(panel, split_year)
    assert train and test, "temporal split needs rows on both sides"
    assert max(_filed(r) for r in train) < min(_filed(r) for r in test), (
        "train and test filing dates overlap; check the split year")
    return train, test


def _embargo_ok(train, fit_idx, val_idx):
    """True when the fit window ends more than one year before validation."""
    if not fit_idx or not val_idx:
        return False
    latest_fit = max(_filed(train[i]) for i in fit_idx)
    earliest_val = min(_filed(train[i]) for i in val_idx)
    return latest_fit + dt.timedelta(days=EMBARGO_DAYS) < earliest_val


def folds(train):
    """Expanding-origin CV: first five years fit, then one-year steps."""
    by_year = defaultdict(list)
    for idx, row in enumerate(train):
        by_year[row["fy"]].append(idx)
    years = sorted(by_year)
    result = []
    for pos in range(INITIAL_TRAIN_YEARS, len(years)):
        fit_years = set(years[:pos])
        fit_idx = [i for i, r in enumerate(train) if r["fy"] in fit_years]
        val_idx = by_year[years[pos]]
        if _embargo_ok(train, fit_idx, val_idx):
            result.append((fit_idx, val_idx))
    return result


def audit(train, test, folds, fit_log):
    """Re-check temporal contamination, embargo gaps and test-set fit calls."""
    latest_train = max((_filed(r) for r in train), default=None)
    leaked = sum(1 for r in test
                 if latest_train is not None and _filed(r) <= latest_train)
    embargo_breaks = 0
    for fit_idx, val_idx in folds:
        if not _embargo_ok(train, fit_idx, val_idx):
            embargo_breaks += 1
    test_fit_calls = 0
    for call in fit_log:
        if call["step"] not in FIT_STEPS:
            raise ValueError("unknown fit step: %s" % call["step"])
        if any(i >= len(train) for i in call["rows"]):
            test_fit_calls += 1
    return {
        "leaked": leaked,
        "embargo_breaks": embargo_breaks,
        "test_fit_calls": test_fit_calls,
    }
