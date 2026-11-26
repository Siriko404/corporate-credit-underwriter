"""Moody's CSV ratings history parser driven by a JSON column map.

Emits the same obligor-event dict shape as r1_labels.parse_archives / ratings_parser.parse.
Validates required logical fields (never silent 0 events), supports per-field date_formats,
enforces one shared organization-level long-term issuer series rule with r2_panel,
and links obligors to CIK via CIK -> LEI -> link_obligors name matcher.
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
from . import link_obligors  # noqa: E402

DEFAULT_MAP = Path(__file__).with_name("moodys_columns.json")
REQUIRED_FIELDS = ("obligor_id", "name", "action_date", "grade")
_EXCLUDED = frozenset({"d", "sd", "rd", "wd", "we", "wo", "wr", "nr"})
_SHORT_TERM = frozenset({"short term", "short-term", "st"})
_ORG_TYPES = frozenset({"organization", "obligor", "issuer", "entity"})
CANON_CFR = "LT Corporate Family Ratings"
CANON_ISSUER = "LT Issuer Rating"
ACCEPTED_SERIES = frozenset({CANON_CFR.casefold(), CANON_ISSUER.casefold()})
_LONG_TERM_TYPES = frozenset({
    "lt corporate family ratings",
    "lt issuer rating",
    "long term rating",
    "long-term rating",
    "issuer rating",
    "long term issuer rating",
    "long-term issuer rating",
    "corporate family rating",
    "corporate family ratings",
    "long-term corporate family rating",
    "long term corporate family rating",
})
_FIELDS = (
    "obligor_id", "name", "lei", "cik", "action_date", "grade", "notch",
    "rating_type", "rating_subtype", "sec_class", "agency", "series",
)


def _is_short_term(*values: str) -> bool:
    for val in values:
        low = norm_space(str(val or "")).casefold()
        if not low:
            continue
        if low in _SHORT_TERM or "short term" in low or "short-term" in low:
            return True
    return False


def canonical_rating_type(rating_type: str, rating_subtype: str = "") -> str:
    """Map Moody's org-level long-term issuer/CFR labels to canonical r2_panel series names."""
    rt_raw = norm_space(str(rating_type or ""))
    st_raw = norm_space(str(rating_subtype or ""))
    rt = rt_raw.casefold()
    st = st_raw.casefold()
    if "corporate family" in rt or "corporate family" in st or "cfr" in rt or "cfr" in st:
        return CANON_CFR
    if rt in _LONG_TERM_TYPES or "issuer" in rt or "issuer" in st:
        return CANON_ISSUER
    return rt_raw


def series_ok(row: dict) -> bool:
    """Shared Moody's series rule used by both moodys_csv.parse_csvs and r2_panel._series_ok."""
    obj_type = norm_space(str(row.get("object_type") or row.get("object_type_rated") or "")).casefold()
    if obj_type and obj_type not in _ORG_TYPES:
        return False
    rating_type = str(row.get("rating_type") or "")
    rating_subtype = str(row.get("rating_subtype") or "")
    rating_term = str(row.get("rating_term") or "")
    if _is_short_term(rating_term, rating_type, rating_subtype):
        return False
    canon = canonical_rating_type(rating_type, rating_subtype).casefold()
    return canon in ACCEPTED_SERIES


def load_column_map(path: Path | str | None = None) -> dict:
    map_path = Path(path) if path is not None else DEFAULT_MAP
    with map_path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or not isinstance(data.get("columns"), dict):
        raise ValueError(f"invalid Moody's column map: {map_path}")
    return data


def _candidates(spec) -> list[str]:
    if isinstance(spec, str):
        return [spec]
    return [str(x) for x in (spec or ()) if str(x).strip()]


def _validate_headers(fieldnames: list[str] | None, cols: dict, path: Path) -> None:
    headers = set(fieldnames or ())
    for req in REQUIRED_FIELDS:
        cands = _candidates(cols.get(req))
        if not any(c in headers for c in cands):
            raise ValueError(
                f"Moody's CSV {path.name} missing required logical field '{req}' "
                f"(expected one of {cands})"
            )


def _resolve_field(row: dict, candidates) -> str:
    for name in _candidates(candidates):
        val = row.get(name)
        if val is not None and str(val).strip():
            return norm_space(str(val))
    return ""


def _parse_iso(raw: str, custom_formats=None) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    if custom_formats:
        fmts = [custom_formats] if isinstance(custom_formats, str) else list(custom_formats)
        for fmt in fmts:
            try:
                return dt.datetime.strptime(text, fmt).date().isoformat()
            except ValueError:
                continue
    head = text[:10]
    try:
        return dt.date.fromisoformat(head).isoformat()
    except ValueError:
        pass
    for fmt in ("%m/%d/%Y", "%Y/%m/%d", "%d-%b-%Y", "%Y%m%d"):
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
    date_formats = cfg.get("date_formats") or {}
    action_fmts = date_formats.get("action_date")
    agency = str(cfg.get("agency") or "Moody's")
    end_date = str(cfg.get("end_date") or "").strip()
    default_rt = str(cfg.get("default_rating_type") or CANON_CFR)
    default_sc = str(cfg.get("default_sec_class") or "Corporate")

    events: list[dict] = []
    for path in _csv_paths(source):
        if not path.is_file():
            raise FileNotFoundError(f"Moody's CSV not found: {path}")
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            _validate_headers(reader.fieldnames, cols, path)
            for raw_row in reader:
                obj_type = _resolve_field(raw_row, cols.get("object_type"))
                rating_type = _resolve_field(raw_row, cols.get("rating_type")) or default_rt
                rating_subtype = _resolve_field(raw_row, cols.get("rating_subtype"))
                rating_term = _resolve_field(raw_row, cols.get("rating_term"))
                probe = {
                    "object_type": obj_type,
                    "rating_type": rating_type,
                    "rating_subtype": rating_subtype,
                    "rating_term": rating_term,
                }
                if not series_ok(probe):
                    continue
                grade = _resolve_field(raw_row, cols.get("grade"))
                folded_grade = norm_space(grade).casefold().replace(" ", "")
                if not grade or folded_grade in _EXCLUDED or "sf" in folded_grade or "(exp)" in folded_grade:
                    continue
                notch = scale.notch(agency, grade)
                if notch is None:
                    continue
                action_date = _parse_iso(
                    _resolve_field(raw_row, cols.get("action_date")),
                    custom_formats=action_fmts,
                )
                if not action_date:
                    continue
                if end_date and action_date > end_date:
                    continue
                canon_rt = canonical_rating_type(rating_type, rating_subtype)
                event = {
                    "obligor_id": _resolve_field(raw_row, cols.get("obligor_id")),
                    "name": _resolve_field(raw_row, cols.get("name")),
                    "lei": _resolve_field(raw_row, cols.get("lei")),
                    "cik": _resolve_field(raw_row, cols.get("cik")),
                    "action_date": action_date,
                    "grade": grade,
                    "notch": notch,
                    "rating_type": canon_rt,
                    "rating_subtype": rating_subtype,
                    "sec_class": _resolve_field(raw_row, cols.get("sec_class")) or default_sc,
                    "agency": agency,
                    "series": canon_rt,
                }
                events.append(event)
    for pos, row in enumerate(events):
        row["seq"] = pos
    return events


def link_events(events: list[dict], issuers: list[dict]) -> dict:
    """Link Moody's events to 10-digit CIK via CIK column -> LEI -> link_obligors name matcher."""
    lei_map = {}
    for item in issuers or ():
        lei = str(item.get("lei") or "").strip().upper()
        cik = str(item.get("cik") or "").strip()
        if lei and cik and cik.isdigit():
            lei_map[lei] = cik.zfill(10)

    by_obligor: dict[str, dict] = {}
    for ev in events:
        key = ev.get("obligor_id") or ev.get("name") or ""
        if key and key not in by_obligor:
            by_obligor[key] = ev

    linked_map: dict[str, tuple[str, str]] = {}
    unmatched_for_name = []
    for key, ev in by_obligor.items():
        raw_cik = str(ev.get("cik") or "").strip()
        if raw_cik and raw_cik.isdigit():
            linked_map[key] = (raw_cik.zfill(10), "cik")
            continue
        raw_lei = str(ev.get("lei") or "").strip().upper()
        if raw_lei and raw_lei in lei_map:
            linked_map[key] = (lei_map[raw_lei], "lei")
            continue
        unmatched_for_name.append({
            "obligor_id": key,
            "name": ev.get("name") or "",
            "lei": raw_lei,
        })

    if unmatched_for_name and issuers:
        matched = link_obligors.link(unmatched_for_name, issuers)
        for oid, cik in matched.items():
            cik_s = str(cik or "").strip()
            if oid and cik_s:
                linked_map[oid] = (cik_s.zfill(10), "name")

    by_method = {"cik": 0, "lei": 0, "name": 0}
    for _, method in linked_map.values():
        m = "name" if method not in ("cik", "lei") else method
        by_method[m] += 1

    linked_events = []
    for ev in events:
        key = ev.get("obligor_id") or ev.get("name") or ""
        hit = linked_map.get(key)
        if hit:
            cik, method = hit
            linked_events.append({**ev, "cik": cik, "link_method": method})

    total_ob = len(by_obligor)
    linked_ob = len(linked_map)
    return {
        "linked": linked_events,
        "total_obligors": total_ob,
        "linked_obligors": linked_ob,
        "link_rate": (linked_ob / total_ob) if total_ob else 0.0,
        "by_method": by_method,
    }


def last_action_date(events: list[dict] | None) -> str:
    dates = [str(ev.get("action_date") or ev.get("filed") or ev.get("filing_date") or "")[:10]
             for ev in (events or ()) if isinstance(ev, dict)]
    valid = [d for d in dates if len(d) == 10 and d[4] == "-" and d[7] == "-"]
    return max(valid) if valid else ""


def test_window_note(
    column_map: Path | str | dict | None = None,
    *,
    events: list[dict] | None = None,
    last_date: str | None = None,
) -> str:
    computed = (last_date or "").strip() or last_action_date(events)
    if computed:
        return (
            f"Moody's test window ends {computed} "
            "(last rating action date in 17g-7 data; histories are published with a lag)"
        )
    cfg = column_map if isinstance(column_map, dict) else load_column_map(column_map)
    window_end = str(cfg.get("test_window_end") or "").strip()
    if window_end:
        return f"Moody's test window ends {window_end}"
    return "Moody's test window ends at the last rating action date in 17g-7 data (published with a lag)"
