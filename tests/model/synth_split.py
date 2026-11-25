"""Split/CV-only synthetic panels; M1's synth.panel stays authoritative."""
import datetime as dt
import random

CATEGORIES = ("AAA-AA", "A", "BBB", "BB", "B", "CCC", "CC-C")


def _row(rng, agency, cik, fy, filed, ncats, seq):
    """Row shape follows M1: cik int, fy int, filed YYYY-MM-DD, notch, set1, set2."""
    return {
        "agency": agency,
        "cik": cik,
        "fy": fy,
        "filed": filed.isoformat(),
        "notch": (seq % 21) + 1,
        "set1": [round(rng.random(), 6)],
        "set2": [round(rng.random(), 6)],
        "category": CATEGORIES[seq % ncats],
        "score": rng.random(),
    }


def make_panel(agency, train_n, train_years, train_firms, test_n, *, ncats=7,
               test_ncats=None, split_year=2018, gap_days=400,
               test_gap_days=100, seed=0):
    """Exact company-year counts; each firm spans years, (cik, fy) unique."""
    test_ncats = ncats if test_ncats is None else test_ncats
    rng = random.Random(seed)
    start_year = split_year - train_years + 1
    base = dt.date(2000, 1, 1)
    rows = []
    for i in range(train_n):
        cik = i % train_firms
        fy = start_year + (i // train_firms + cik % train_years) % train_years
        filed = base + dt.timedelta(days=(fy - start_year) * gap_days)
        rows.append(_row(rng, agency, cik, fy, filed, ncats, i))
    latest_train = max(dt.date.fromisoformat(r["filed"]) for r in rows)
    for j in range(test_n):
        fy = split_year + 1 + j % 2
        filed = latest_train + dt.timedelta(
            days=test_gap_days + (fy - split_year - 1) * gap_days)
        rows.append(_row(rng, agency, 10_000 + j, fy, filed,
                         test_ncats, train_n + j))
    return rows
