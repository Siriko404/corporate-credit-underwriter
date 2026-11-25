import sys
from pathlib import Path

_SRC = str(Path(__file__).resolve().parents[2] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

CATEGORIES = [(1, 4), (5, 7), (8, 10), (11, 13), (14, 16), (17, 19), (20, 21)]


def category(notch):
    for i, (lo, hi) in enumerate(CATEGORIES):
        if lo <= notch <= hi:
            return i
    raise ValueError(notch)


def dist(mapping):
    v = [0.0] * 21
    for notch, p in mapping.items():
        v[notch - 1] = p
    return v


def cat_vector(mapping):
    v = [0.0] * 21
    for cat, p in mapping.items():
        lo, hi = CATEGORIES[cat]
        share = p / (hi - lo + 1)
        for notch in range(lo, hi + 1):
            v[notch - 1] = share
    return v


def example():
    proba = [
        dist({9: 0.7, 10: 0.3}),
        dist({9: 0.6, 8: 0.4}),
        dist({10: 0.8, 9: 0.2}),
        dist({12: 0.5, 13: 0.5}),
        dist({15: 0.9, 14: 0.1}),
        dist({18: 0.6, 19: 0.4}),
        dist({19: 0.7, 18: 0.3}),
        dist({20: 0.8, 19: 0.2}),
        dist({19: 0.6, 9: 0.4}),
        dist({15: 0.5, 17: 0.5}),
    ]
    y_true = [9, 9, 10, 12, 15, 18, 18, 20, 9, 15]
    return proba, y_true, list(y_true)
