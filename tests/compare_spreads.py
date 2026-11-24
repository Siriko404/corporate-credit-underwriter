"""Independent re-check of an XBRL spread against a trusted reference spread.

Reads two facts.json documents, counts matching (line, period) figures and
guards the two planted faults this check exists to catch: a missing/zeroed
current-debt row and a dep_amort row built from partial components.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

DEBT_LINE = "debt_current"
DEP_AMORT_LINE = "dep_amort"
PCT_MIN = 0.95


def _by_key(doc: dict) -> dict:
    return {(row["line"], row["period_end"]): row for row in doc.get("rows", [])}


def compare(spread: dict, truth: dict) -> dict:
    got, want = _by_key(spread), _by_key(truth)
    keys = set(got) | set(want)
    matched = missing_debt_current = bad_dep_amort = 0

    for line, end in keys:
        g, w = got.get((line, end)), want.get((line, end))
        if g is not None and w is not None and g.get("value") == w.get("value"):
            matched += 1
            continue
        if line == DEBT_LINE and (g is None or g.get("value") in (None, 0)):
            missing_debt_current += 1
        if (line == DEP_AMORT_LINE and w is not None
                and (g is None or g.get("value") != w.get("value"))):
            bad_dep_amort += 1

    total = len(keys)
    return {
        "matched": matched,
        "total": total,
        "pct": matched / total if total else 1.0,
        "missing_debt_current": missing_debt_current,
        "bad_dep_amort": bad_dep_amort,
    }


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print("usage: python3 tests/compare_spreads.py SPREAD TRUTH", file=sys.stderr)
        return 2
    spread = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    truth = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    result = compare(spread, truth)
    print(json.dumps(result, sort_keys=True))
    ok = (result["pct"] >= PCT_MIN
          and result["missing_debt_current"] == 0
          and result["bad_dep_amort"] == 0)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
