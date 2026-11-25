"""Acceptance scorer for AI row reading (AI-01).

Compares the rows a run kept against a ground-truth set. Covenant recall is
measured by matching on normalized name + facility + filing; value match checks
the matched covenants' type, level and unit; missed breach/waiver events are
truth events of a breach/waiver type that the run did not keep.

Usage: python3 score_ai_read.py <kept.json> <truth.json>
Each file is a list of rows or an object with a "rows" key. Exit 0 on pass, 1 on fail.
"""
from __future__ import annotations

import json
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools"))
import common  # noqa: E402

RECALL_MIN = 0.90
VALUE_MIN = 0.95
BREACH_WAIVER = frozenset({"covenant_breach", "waiver_or_amendment_for_relief"})


def _norm(value) -> str:
    return common.norm_space(value if isinstance(value, str) else "").lower()


def _num(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _covenant_key(row: dict) -> tuple:
    return (_norm(row.get("name")), _norm(row.get("facility")),
            _norm(row.get("filing")))


def _covenant_value(row: dict) -> tuple:
    return (_norm(row.get("type")), _num(row.get("level")),
            _norm(row.get("unit")) or "ratio")


def _event_key(row: dict) -> tuple:
    return (_norm(row.get("event_type")), _norm(row.get("quote")))


def _index(rows: list[dict], kind: str, key) -> dict:
    out = {}
    for row in rows:
        if isinstance(row, dict) and row.get("kind") == kind:
            out[key(row)] = row
    return out


def score(kept: list[dict], truth: list[dict]) -> dict:
    """Score kept rows against truth; return recall, value match, missed count, pass."""
    kept_cov = _index(kept, "covenant", _covenant_key)
    truth_cov = _index(truth, "covenant", _covenant_key)
    matched = set(truth_cov) & set(kept_cov)

    recall = len(matched) / len(truth_cov) if truth_cov else 1.0
    if matched:
        correct = sum(1 for key in matched
                      if _covenant_value(truth_cov[key]) == _covenant_value(kept_cov[key]))
        value_match = correct / len(matched)
    else:
        value_match = 1.0

    truth_events = _index(truth, "event", _event_key)
    kept_events = _index(kept, "event", _event_key)
    missed = sum(1 for key, row in truth_events.items()
                 if row.get("event_type") in BREACH_WAIVER and key not in kept_events)

    passed = recall >= RECALL_MIN and value_match >= VALUE_MIN and missed == 0
    return {
        "covenant_recall": recall,
        "value_match": value_match,
        "missed_breach_waiver": missed,
        "pass": passed,
    }


def _load(path: str) -> list:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, list):
        return data
    return data.get("rows", [])


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2:
        print("usage: score_ai_read.py <kept.json> <truth.json>", file=sys.stderr)
        return 2
    result = score(_load(argv[0]), _load(argv[1]))
    print(json.dumps(result, sort_keys=True))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
