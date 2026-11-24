"""CHECK (step 3): keep only the rows the passages actually prove; everything else is set aside.

Inputs are the FETCH outputs (manifest, passages.json, facts.json) and the READ output (rows.json).
A row survives only when its quote is word for word in a passage, its numbers are in the quoted
text (Q-3 allows a second "reported" quote), and its kind-specific fields agree with the wording.
The step may be run twice; a third run is a no-op that tells the reader to go to FINISH.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

import common
import rows_schema
import scale

ROUND_CAP = "check.py already ran twice. Rows are final; checked.json is unchanged. Go to step 4."
PRIOR_REASON = "prior 10-K: only covenant rows allowed"
RISK_CAP = "exceeds 6-risk cap"
MAX_ROUNDS = 2
_PRIOR_KINDS = frozenset({"covenant", "compliance"})

_NUMERIC_FIELDS = ("value", "printed", "level", "amount", "reported_value", "rate")
_MAX_WORDS = re.compile(r"not exceed|not be more than|no more than|maximum|at most|less than|up to", re.I)
_MIN_WORDS = re.compile(r"not be less than|no less than|minimum|at least|greater than|more than", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_UNCOVERED = {
    "uncovered_covenants": re.compile(r"\bcovenant\b|shall not exceed|not be less than|not permitted to exceed", re.I),
    "uncovered_ratings": re.compile(r"\brated\b|\brating\b|S&P|Moody'?s|Fitch", re.I),
    "uncovered_events": re.compile(r"going concern|substantial doubt", re.I),
}


def _load_passages(run: Path) -> list[dict]:
    path = run / "passages.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(data, dict):
        data = data.get("passages", [])
    return [p for p in data if isinstance(p, dict)] if isinstance(data, list) else []


def _find_passage(passages: list[dict], passage_id):
    return next((p for p in passages if p.get("id") == passage_id), None)


def _text(passage: dict) -> str:
    return common.norm_space(passage.get("text") or "")


def _is_prior(passage: dict) -> bool:
    return bool(passage.get("prior") or passage.get("is_prior"))


def _decimal(value) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return number if number.is_finite() else None


def _expected_numbers(row: dict) -> list[Decimal]:
    """Numbers the row claims, expressed the way the filing prints them (value / scale)."""
    printed = row.get("printed")
    if isinstance(printed, str) and printed.strip():
        return common.numbers_in(printed)
    factor = _decimal(row.get("scale", 1)) or Decimal(1)
    if factor == 0:
        factor = Decimal(1)
    out = []
    for field in _NUMERIC_FIELDS:
        value = _decimal(row.get(field))
        if value is None:
            continue
        out.extend(common.numbers_in(str(value / factor)))
    return out


def _quoted_numbers(row: dict, passages: list[dict]) -> tuple[list[Decimal], str | None]:
    primary = _find_passage(passages, row.get("passage_id"))
    if primary is None:
        return [], "passage not found"
    quote = common.norm_space(row.get("quote") or "")
    if not quote or quote not in _text(primary):
        return [], "quote not in passage"
    allowed = common.numbers_in(quote)
    if row.get("reported_quote"):
        passage = _find_passage(passages, row.get("reported_passage_id", row.get("passage_id")))
        if passage is None:
            return [], "reported passage not found"
        reported = common.norm_space(row["reported_quote"])
        if not reported or reported not in _text(passage):
            return [], "reported quote not in passage"
        allowed += common.numbers_in(reported)
    return allowed, None


def _check_row(row: dict, passages: list[dict], risk_count: int) -> str | None:
    reason = rows_schema.validate(row)
    if reason is not None:
        return reason
    kind = row["kind"]
    if kind == "risk" and risk_count >= 6:
        return RISK_CAP
    passage = _find_passage(passages, row["passage_id"])
    if _is_prior(passage) and kind not in _PRIOR_KINDS:
        return PRIOR_REASON
    allowed, reason = _quoted_numbers(row, passages)
    if reason is not None:
        return reason
    if any(number not in allowed for number in _expected_numbers(row)):
        return "number not in quote"
    quote = common.norm_space(row["quote"])
    if kind == "covenant":
        if row["type"] == "maximum" and not _MAX_WORDS.search(quote):
            return "covenant type not stated in quote"
        if row["type"] == "minimum" and not _MIN_WORDS.search(quote):
            return "covenant type not stated in quote"
    if kind == "rating":
        grade = common.norm_space(row["grade"])
        if scale.notch(row["agency"], grade) is None and not scale.is_default(grade):
            return "grade not on rating scale"
        if grade.lower() not in quote.lower():
            return "grade not in quote"
    return None


def _uncovered(passages: list[dict], kept: list[dict]) -> dict:
    covered = [(r.get("passage_id"), common.norm_space(r.get("quote") or "")) for r in kept]
    out = {name: [] for name in _UNCOVERED}
    for passage in passages:
        passage_id = passage.get("id")
        for sentence in _SENTENCE.split(_text(passage)):
            if not sentence.strip():
                continue
            for name, pattern in _UNCOVERED.items():
                if pattern.search(sentence) and not any(
                    passage_id == pid and (quoted in sentence or sentence in quoted)
                    for pid, quoted in covered
                ):
                    out[name].append({"passage_id": passage_id, "quote": sentence[:400]})
    return out


def _rows_from(path: Path) -> tuple[list, str | None]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [], f"invalid rows.json: {exc}"
    rows = data.get("rows", []) if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return [], "rows.json is not a list of rows"
    return rows, None


def main(project: Path) -> int:
    """Run CHECK for ``project``, returning 0 on success, 1 on failure and 2 on the round cap."""
    project = Path(project)
    run = common.run_dir(project)
    reason = common.verify_manifest(run)
    if reason is not None:
        common.fail(run, "check", reason, datetime.now(timezone.utc))
        return 1
    rows_path = run / "rows.json"
    if not rows_path.is_file():
        common.fail(run, "check", "missing rows.json", datetime.now(timezone.utc))
        return 1
    checked_path = run / "checked.json"
    previous = None
    if checked_path.is_file():
        try:
            previous = json.loads(checked_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = None
    rounds = previous.get("round", 0) if isinstance(previous, dict) else 0
    if not isinstance(rounds, int) or isinstance(rounds, bool):
        rounds = 0
    if rounds >= MAX_ROUNDS:
        print(ROUND_CAP)
        return 2

    rows, reason = _rows_from(rows_path)
    if reason is not None:
        common.fail(run, "check", reason, datetime.now(timezone.utc))
        return 1
    passages = _load_passages(run)
    kept, set_aside, risk_count = [], [], 0
    for row in rows:
        reason = _check_row(row, passages, risk_count) if isinstance(row, dict) else "row is not an object"
        if reason is None:
            if row.get("kind") == "risk":
                risk_count += 1
            kept.append({**row, "id": f"R{len(kept) + 1}"})
        else:
            set_aside.append({
                "rows_json_row": row,
                "passage_id": row.get("passage_id") if isinstance(row, dict) else None,
                "kind": row.get("kind") if isinstance(row, dict) else None,
                "reason": reason,
                "quote": row.get("quote") if isinstance(row, dict) else None,
            })
    result = {
        "round": rounds + 1,
        "kept": kept,
        "set_aside": set_aside,
        **_uncovered(passages, kept),
    }
    common.write_json(checked_path, result)
    print(f"check: kept {len(kept)}, set aside {len(set_aside)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()))
