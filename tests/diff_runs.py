"""Acceptance scorer for run-to-run consistency.

Given several runs, check that covenants, ratings, events and the verdict are
identical across every run. Facilities may drift, but overlap on name,
commitment, drawn, rate_text and maturity_date must stay >= 0.90.

Kept rows come from each run's checked.json when present, else rows.json.
The verdict comes from decision.json recommendation.outcome, else review_*.md
"Outcome by rule:" or "verdict:"; a top-level verdict in rows.json is accepted
for compatibility. A run with no verdict source is an error, never a silent match.

Usage: python3 diff_runs.py <run-dir> [<run-dir> ...]
Exit 0 on pass, 1 on fail.
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools"))
import common  # noqa: E402

FACILITY_FIELDS = ("name", "commitment", "drawn", "rate_text", "maturity_date")
FACILITY_OVERLAP_MIN = 0.90
_COMPARE_KINDS = {"covenant": "covenants", "rating": "ratings", "event": "events"}
_REVIEW_OUTCOME = re.compile(r"^\s*Outcome by rule:\s*(.+?)\s*$", re.I | re.M)
_VERDICT_LINE = re.compile(r"^\s*verdict:\s*(.+?)\s*$", re.I | re.M)


def _norm(value) -> object:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float, Decimal)):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return value
    return common.norm_space(value).lower()


def _canonical(rows: list[dict], kind: str) -> list[str]:
    selected = [{key: value for key, value in r.items() if key != "id"}
                for r in rows if isinstance(r, dict) and r.get("kind") == kind]
    return sorted(json.dumps(r, sort_keys=True, default=str) for r in selected)


def _facility_keys(rows: list[dict]) -> list[tuple]:
    return [tuple(_norm(r.get(f)) for f in FACILITY_FIELDS)
            for r in rows if isinstance(r, dict) and r.get("kind") == "facility"]


def _overlap(a: list[tuple], b: list[tuple]) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    matched = sum((Counter(a) & Counter(b)).values())
    return matched / max(len(a), len(b))


def _verdict_from(path: Path, data) -> object:
    if path.is_dir():
        decision = path / "decision.json"
        if decision.is_file():
            doc = json.loads(decision.read_text(encoding="utf-8"))
            rec = doc.get("recommendation")
            outcome = rec.get("outcome") if isinstance(rec, dict) else None
            if outcome is not None:
                return outcome
        for review in sorted(path.glob("review_*.md")):
            text = review.read_text(encoding="utf-8")
            for pattern in (_REVIEW_OUTCOME, _VERDICT_LINE):
                match = pattern.search(text)
                if match:
                    return match.group(1)
        rows_json = path / "rows.json"
        if rows_json.is_file():
            doc = json.loads(rows_json.read_text(encoding="utf-8"))
            if isinstance(doc, dict) and doc.get("verdict") is not None:
                return doc["verdict"]
    if isinstance(data, dict) and data.get("verdict") is not None:
        return data["verdict"]
    raise ValueError(
        "no verdict in run %s: expected decision.json recommendation.outcome, "
        "review_*.md 'Outcome by rule:', or rows.json verdict" % path
    )


def _load(run: Path) -> tuple[list, object]:
    path = Path(run)
    checked = path / "checked.json" if path.is_dir() else None
    source = checked if checked is not None and checked.is_file() else (
        path / "rows.json" if path.is_dir() else path)
    data = json.loads(source.read_text(encoding="utf-8"))
    rows = data if isinstance(data, list) else data.get("rows", data.get("kept", []))
    return rows, _verdict_from(path, data)


def diff(runs: list[Path]) -> dict:
    """Compare runs; return per-aspect equality, facility overlap and pass."""
    loaded = [_load(run) for run in runs]
    rows = [item[0] for item in loaded]
    verdicts = [item[1] for item in loaded]

    result = {}
    for kind, label in _COMPARE_KINDS.items():
        canonical = [_canonical(data, kind) for data in rows]
        result[label] = all(item == canonical[0] for item in canonical[1:])
    result["verdict"] = all(v == verdicts[0] for v in verdicts[1:])

    keys = [_facility_keys(data) for data in rows]
    overlaps = [_overlap(a, b) for a, b in combinations(keys, 2)]
    result["facility_overlap"] = min(overlaps) if overlaps else 1.0

    result["pass"] = (all(result[label] for label in
                          ("covenants", "ratings", "events", "verdict"))
                      and result["facility_overlap"] >= FACILITY_OVERLAP_MIN)
    return result


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print("usage: diff_runs.py <run-dir> [<run-dir> ...]", file=sys.stderr)
        return 2
    try:
        result = diff([Path(p) for p in argv])
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
