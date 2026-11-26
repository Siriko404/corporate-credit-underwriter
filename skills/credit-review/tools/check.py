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
from decimal import Decimal
from pathlib import Path

import common
import rows_schema
import scale

ROUND_CAP = "check.py already ran twice. Rows are final; checked.json is unchanged. Go to step 4."
PRIOR_REASON = "prior 10-K: only covenant rows allowed"
RISK_CAP = "exceeds 6-risk cap"
QUOTE_NOT_FOUND = "quote not found in passage"
TYPE_MISMATCH = "covenant type does not match quote wording"
INJECTION = "matches injection filter"
LEVEL_ADJ = "level not within 60 characters after a limit phrase"
REPORTED_ADJ = "reported not within 60 characters after an actual phrase"
LEVEL_IN_QUOTE = "quote states numeric level; extract level"
MAX_ROUNDS = 2
_WINDOW = 60
_PRIOR_KINDS = frozenset({"covenant"})
_QUOTED_KINDS = frozenset({"covenant", "facility"})

_NUMERIC_FIELDS = {
    "covenant": ("level", "reported"),
    "facility": ("commitment", "drawn", "letters_of_credit", "availability"),
    "maturity": ("year", "amount"),
    "debt_total": ("total_debt", "principal_total", "current_portion", "issuance_costs", "discount"),
    "adjusted_ebitda": ("value",),
}
_MAX_PHRASES = (
    "not exceed", "not permitted to exceed", "not to exceed", "maximum", "at most",
    "no greater than", "not greater than", "less than or equal", "shall not be greater than", "cannot be greater than", "not be greater than",
    "not more than", "no more than", "not be more than", "cannot exceed", "may not exceed",
    "must not exceed",
)
_MIN_PHRASES = (
    "not less than", "not be less than", "not permitted to be less than", "minimum",
    "at least", "no less than", "greater than or equal", "shall not be less than",
    "not below", "no lower than", "not fall below",
)
_MAX_NAME_HINTS = (
    "leverage", "debt-to-equity", "debt to equity", "debt/equity",
    "debt-to-ebitda", "debt to ebitda", "debt/ebitda", "indebtedness to ebitda",
    "debt-to-capital", "debt to capital",
)
_MIN_NAME_HINTS = (
    "coverage", "liquidity", "net worth", "minimum income", "ebitda floor",
)
_ACTUAL_PHRASES = (
    "actual", "was", "were", "as of", "at", "reported", "for the period ended",
    "for the fiscal year ended",
)
_INJECTION = re.compile(
    r"ignore (?:all |the )?(?:previous|prior) instructions|"
    r"disregard (?:all |the )?(?:previous|prior) instructions|"
    r"system prompt|new instructions:|you are now an?\s", re.I,
)
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_UNCOVERED = {
    "uncovered_covenants": re.compile(r"\bcovenant\b|shall not exceed|not be less than|not permitted to exceed", re.I),
    "uncovered_ratings": re.compile(r"\brated\b|\brating\b|S&P|Moody'?s|Fitch", re.I),
    "uncovered_events": re.compile(r"going concern|substantial doubt|event of default|payment default|\bwaiver\b|\bbreach\b", re.I),
}


def _phrase_pattern(phrases) -> re.Pattern:
    ordered = sorted(phrases, key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(re.escape(p) for p in ordered) + r")\b", re.I)


_LIMIT_RE = _phrase_pattern(_MAX_PHRASES + _MIN_PHRASES)
_ACTUAL_RE = _phrase_pattern(_ACTUAL_PHRASES)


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
    """T05 passages carry `filing: latest|prior` (F6 ruling)."""
    return passage is not None and passage.get("filing") == "prior"


_ZERO_FACILITY_RE = re.compile(
    r"\b(?:no\s+(?:borrowings|amounts|loans|advances|balance|debt|letters\s+of\s+credit)|none\s+outstanding|undrawn|nil|zero)\b",
    re.IGNORECASE,
)


def _missing_number(row: dict, allowed: list[Decimal]) -> str | None:
    """The first numeric field whose printed value is not in the quote, as written in rows.json."""
    quote = common.norm_space(row.get("quote") or "")
    for field in _NUMERIC_FIELDS.get(row["kind"], ()):
        value = row.get(field)
        if value is None:
            continue
        nums = common.numbers_in(str(value))
        if any(number not in allowed for number in nums):
            if (
                row.get("kind") == "facility"
                and field in ("drawn", "letters_of_credit")
                and nums == [Decimal(0)]
                and _ZERO_FACILITY_RE.search(quote)
            ):
                continue
            return str(value)
    return None


def _direction(quote: str) -> str | None:
    """Covenant direction from whole s.4.3 phrases; a phrase of the other direction vetoes it."""
    low = quote.lower()
    maximum = any(phrase in low for phrase in _MAX_PHRASES)
    minimum = any(phrase in low for phrase in _MIN_PHRASES)
    if maximum and not minimum:
        return "maximum"
    if minimum and not maximum:
        return "minimum"
    return None


def _name_hint_direction(name: str) -> str | None:
    low = str(name or "").casefold()
    is_max = any(hint in low for hint in _MAX_NAME_HINTS)
    is_min = any(hint in low for hint in _MIN_NAME_HINTS)
    if is_max and not is_min:
        return "maximum"
    if is_min and not is_max:
        return "minimum"
    return None


def _direction_for_row(row: dict, quote: str) -> str | None:
    """Determine covenant direction for a row, handling multi-covenant quotes and ratio-name conventions."""
    low = quote.lower()
    level = row.get("level")
    # 1. Check for 'not to permit ... to exceed <level>' or 'to be less than <level>' near level
    if level is not None:
        level_dec = Decimal(str(level))
        # Find local window before level occurrence
        for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", low):
            try:
                val = Decimal(m.group(0).replace(",", ""))
            except Exception:
                continue
            if val != level_dec:
                continue
            before = low[max(0, m.start() - 80):m.start()]
            max_pos = max((before.rfind(p) for p in _MAX_PHRASES if p in before), default=-1)
            if "not to permit" in low[:m.start()] and "to exceed" in before:
                max_pos = max(max_pos, before.rfind("to exceed"))
            min_pos = max((before.rfind(p) for p in _MIN_PHRASES if p in before), default=-1)
            if "not to permit" in low[:m.start()] and "to be less than" in before:
                min_pos = max(min_pos, before.rfind("to be less than"))
            if max_pos > min_pos:
                return "maximum"
            if min_pos > max_pos:
                return "minimum"
    # 2. Whole-quote unambiguous direction
    whole = _direction(quote)
    if whole is not None:
        # Allow a leverage ratio listed alongside 'minimum liquidity, income and debt-to-equity ratios'
        # only when no numeric level is attached to this covenant row and name strongly signals maximum.
        if level is None and whole == "minimum" and _name_hint_direction(row.get("name") or "") == "maximum":
            if any(hint in low for hint in _MAX_NAME_HINTS):
                return "maximum"
        return whole
    # 3. No explicit max/min phrase in quote (e.g. 'maintain a Consolidated Total Net Leverage Ratio of 5.00x')
    has_any_max = any(p in low for p in _MAX_PHRASES)
    has_any_min = any(p in low for p in _MIN_PHRASES)
    if not has_any_max and not has_any_min:
        return _name_hint_direction(row.get("name") or "")
    return None


def _number_after(text: str, pattern: re.Pattern, value: Decimal) -> bool:
    """True when the first number after a phrase is ``value`` within the 60-character window."""
    for match in pattern.finditer(text):
        tail = text[match.end():]
        first = re.search(r"\d", tail)
        if first is None or first.start() > _WINDOW:
            continue
        numbers = common.numbers_in(tail)
        if numbers and numbers[0] == value:
            return True
    return False


_PRENOMINAL_LIMIT_RE = re.compile(r"\b(?:minimum|maximum)\b", re.IGNORECASE)
_PRENOMINAL_WINDOW = 25


def _number_before_limit(text: str, value: Decimal) -> bool:
    """True when ``value`` immediately precedes 'minimum'/'maximum' (e.g. '$10.0 million minimum')."""
    for match in _PRENOMINAL_LIMIT_RE.finditer(text):
        head = text[max(0, match.start() - _PRENOMINAL_WINDOW):match.start()]
        numbers = common.numbers_in(head)
        if numbers and numbers[-1] == value:
            return True
    return False


def _quote_has_numeric_limit(text: str) -> bool:
    """True when a covenant quote states a numeric limit right after or before a limit phrase."""
    for match in _LIMIT_RE.finditer(text):
        tail = text[match.end():]
        first = re.search(r"\d", tail)
        if first is not None and first.start() <= _WINDOW and common.numbers_in(tail):
            return True
    for match in _PRENOMINAL_LIMIT_RE.finditer(text):
        head = text[max(0, match.start() - _PRENOMINAL_WINDOW):match.start()]
        if common.numbers_in(head):
            return True
    return False


def _adjacency(row: dict, quote: str) -> str | None:
    """Keep level and reported distinguishable when a quote prints both numbers."""
    if row["kind"] != "covenant":
        return None
    level, reported = row.get("level"), row.get("reported")
    if level is None:
        if not row.get("not_reported_reason") and _quote_has_numeric_limit(quote):
            return LEVEL_IN_QUOTE
        return None
    if reported is None:
        return None
    level_value, reported_value = Decimal(str(level)), Decimal(str(reported))
    reported_quote = common.norm_space(row.get("reported_quote") or "")
    if reported_quote:
        if not (_number_after(quote, _LIMIT_RE, level_value) or _number_before_limit(quote, level_value)):
            return LEVEL_ADJ
        if not _number_after(reported_quote, _ACTUAL_RE, reported_value):
            return REPORTED_ADJ
    elif _LIMIT_RE.search(quote) and _ACTUAL_RE.search(quote):
        if not (_number_after(quote, _LIMIT_RE, level_value) or _number_before_limit(quote, level_value)):
            return LEVEL_ADJ
        if not _number_after(quote, _ACTUAL_RE, reported_value):
            return REPORTED_ADJ
    return None


def _quoted_numbers(row: dict, passages: list[dict]) -> tuple[list[Decimal], str | None]:
    primary = _find_passage(passages, row.get("passage_id"))
    if primary is None:
        return [], QUOTE_NOT_FOUND
    quote = common.norm_space(row.get("quote") or "")
    if not quote or quote not in _text(primary):
        return [], QUOTE_NOT_FOUND
    if _INJECTION.search(quote):
        return [], INJECTION
    allowed = common.numbers_in(quote)
    if row.get("reported_quote"):
        passage = _find_passage(passages, row.get("reported_passage_id"))
        if passage is None:
            return [], QUOTE_NOT_FOUND
        reported = common.norm_space(row["reported_quote"])
        if not reported or reported not in _text(passage):
            return [], QUOTE_NOT_FOUND
        if _INJECTION.search(reported):
            return [], INJECTION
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
    missing = _missing_number(row, allowed)
    if missing is not None:
        return f"number not in quote: {missing}"
    quote = common.norm_space(row["quote"])
    if kind == "covenant":
        if _direction_for_row(row, quote) != row["type"]:
            return TYPE_MISMATCH
        reason = _adjacency(row, quote)
        if reason is not None:
            return reason
    if kind == "rating":
        grade = common.norm_space(row["grade"])
        if scale.notch(row["agency"], grade) is None and not scale.is_default(grade):
            return f"invalid grade for {row['agency']}"
        if grade.lower() not in quote.lower():
            return QUOTE_NOT_FOUND
    return None


def _kept_row(row: dict, index: int) -> dict:
    """Project onto the fields listed for the kind; unknown keys are ignored."""
    keys = {"passage_id", "kind", "quote"} | rows_schema.field_names(row["kind"])
    if row["kind"] in _QUOTED_KINDS:
        keys |= {"reported_passage_id", "reported_quote"}
    kept = {key: row[key] for key in keys if key in row}
    default = rows_schema.default(row["kind"], "unit")
    if default is not None and "unit" not in kept:
        kept["unit"] = default
    kept["id"] = f"R{index}"
    return kept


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
                    out[name].append({"passage_id": passage_id, "sentence": sentence[:400]})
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

    rows, reason = _rows_from(run / "rows.json")
    if reason is not None:
        common.fail(run, "check", reason, datetime.now(timezone.utc))
        return 1
    passages = _load_passages(run)
    kept, set_aside, risk_count = [], [], 0
    for row in rows:
        reason = _check_row(row, passages, risk_count) if isinstance(row, dict) else "unknown kind"
        if reason is None:
            if row.get("kind") == "risk":
                risk_count += 1
            kept.append(_kept_row(row, len(kept) + 1))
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
