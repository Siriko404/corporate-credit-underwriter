"""Acceptance scorer for AI row reading (AI-01).

Compares the rows a run kept against a ground-truth set. Covenant recall is
measured by matching on normalized name + facility + filing; value match checks
the matched covenants' type, level and unit; missed breach/waiver events are
truth events of a breach/waiver type that the run did not keep.

A checked.json may be supplied as the kept file (or as the third argument):
only rows check.py kept are scored, and a row with reported_quote counts only
when both quotes survived the check and the reported value matches.

Usage: python3 score_ai_read.py <kept.json|checked.json> <truth.json> [checked.json]
Each file is a list of rows or an object with a "rows"/"kept" key. Exit 0 on pass, 1 on fail.
"""
from __future__ import annotations

import json
import sys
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
    numbers = common.numbers_in(str(value))
    return numbers[0] if numbers else None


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


def _two_quote_ok(truth_row: dict, kept_row: dict) -> bool:
    if not truth_row.get("reported_quote"):
        return True
    if not kept_row.get("reported_quote"):
        return False
    return _num(truth_row.get("reported")) == _num(kept_row.get("reported"))


def score(kept: list[dict], truth: list[dict], checked: dict | None = None) -> dict:
    """Score kept rows against truth; return recall, value match, missed count, pass.

    When ``checked`` (a checked.json dict) is given, only its "kept" rows are
    scored: a two-quote row set aside by check.py cannot count as correct.
    """
    if checked is not None:
        kept = checked.get("kept", kept)
    kept_cov = _index(kept, "covenant", _covenant_key)
    truth_cov = _index(truth, "covenant", _covenant_key)
    matched = {key for key in set(truth_cov) & set(kept_cov)
               if _two_quote_ok(truth_cov[key], kept_cov[key])}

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


def _load(path: str) -> tuple[list, dict | None]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, list):
        return data, None
    if "kept" in data:
        return data.get("kept", []), data
    return data.get("rows", []), None


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) not in (2, 3):
        print("usage: score_ai_read.py <kept.json|checked.json> <truth.json> [checked.json]",
              file=sys.stderr)
        return 2
    kept, checked = _load(argv[0])
    truth, _ = _load(argv[1])
    if len(argv) == 3:
        _, checked = _load(argv[2])
    result = score(kept, truth, checked)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
