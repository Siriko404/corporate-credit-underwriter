"""Moody's CSV ratings history parser driven by a JSON column map (item 13).

Emits the same obligor-event dict shape as r1_labels.parse_archives / ratings_parser.parse.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import scale  # noqa: E402
from common import norm_space  # noqa: E402

DEFAULT_MAP = Path(__file__).with_name("moodys_columns.json")
_EXCLUDED = frozenset({"d", "sd", "rd", "wd", "we", "wo", "wr", "nr"})
_FIELDS = (
    "obligor_id", "name", "lei", "cik", "action_date", "grade", "notch",
    "rating_type", "rating_subtype", "sec_class", "agency", "series",
)


def load_column_map(path: Path | str | None = None) -> dict:
    map_path = Path(path) if path is not None else DEFAULT_MAP
    with map_path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or not isinstance(data.get("columns"), dict):
        raise ValueError(f"invalid Moody's column map: {map_path}")
    return data


def _resolve_field(row: dict, candidates) -> str:
    if isinstance(candidates, str):
        candidates = [candidates]
    for name in candidates or ():
        val = row.get(name)
        if val is not None and str(val).strip():
            return norm_space(str(val))
    return ""


def _parse_iso(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    head = text[:10]
    try:
        return dt.date.fromisoformat(head).isoformat()
    except ValueError:
        pass
    for fmt in ("%m/%d/%Y", "%Y/%m/%d", "%d-%b-%Y"):
        try:
            return dt.datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def _csv_paths(source: Path | str | list[Path | str]) -> list[Path]:
    if isinstance(source, (list, tuple)):
        return [Path(p) for p in source]
    p = Path(source)
    if p.is_dir():
        return sorted(p.glob("*.csv"))
    return [p]


def parse_csvs(
    source: Path | str | list[Path | str],
    *,
    column_map: Path | str | dict | None = None,
) -> list[dict]:
    """Read one or more Moody's CSV files using the JSON column map and emit r1_labels event dicts."""
    cfg = column_map if isinstance(column_map, dict) else load_column_map(column_map)
    cols = cfg["columns"]
    agency = str(cfg.get("agency") or "Moody's")
    end_date = str(cfg.get("end_date") or "2024-11-15")
    default_rt = str(cfg.get("default_rating_type") or "LT Corporate Family Ratings")
    default_sc = str(cfg.get("default_sec_class") or "Corporate")

    events: list[dict] = []
    for path in _csv_paths(source):
        if not path.is_file():
            raise FileNotFoundError(f"Moody's CSV not found: {path}")
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            for raw_row in reader:
                grade = _resolve_field(raw_row, cols.get("grade"))
                if not grade or grade.casefold() in _EXCLUDED:
                    continue
                notch = scale.notch(agency, grade)
                if notch is None:
                    continue
                action_date = _parse_iso(_resolve_field(raw_row, cols.get("action_date")))
                if not action_date:
                    continue
                if end_date and action_date > end_date:
                    continue
                rating_type = _resolve_field(raw_row, cols.get("rating_type")) or default_rt
                event = {
                    "obligor_id": _resolve_field(raw_row, cols.get("obligor_id")),
                    "name": _resolve_field(raw_row, cols.get("name")),
                    "lei": _resolve_field(raw_row, cols.get("lei")),
                    "cik": _resolve_field(raw_row, cols.get("cik")),
                    "action_date": action_date,
                    "grade": grade,
                    "notch": notch,
                    "rating_type": rating_type,
                    "rating_subtype": _resolve_field(raw_row, cols.get("rating_subtype")),
                    "sec_class": _resolve_field(raw_row, cols.get("sec_class")) or default_sc,
                    "agency": agency,
                    "series": rating_type,
                }
                events.append(event)
    for pos, row in enumerate(events):
        row["seq"] = pos
    return events


def test_window_note(column_map: Path | str | dict | None = None) -> str:
    cfg = column_map if isinstance(column_map, dict) else load_column_map(column_map)
    window_end = str(cfg.get("test_window_end") or "2024-11")
    return f"Moody's test window ends {window_end}"
