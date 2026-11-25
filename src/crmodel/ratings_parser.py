"""Read agency 17g-7(b) obligor rating histories and keep only the s.6 label series."""
from __future__ import annotations

import collections
import csv
import gzip
import re
import sys
import zipfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import scale
from common import norm_space

_OBLIGOR = re.compile(r"<(?:\w+:)?OD(?:\s[^>]*)?>(.*?)</(?:\w+:)?OD>", re.S)
_RATING = re.compile(r"<(?:\w+:)?ORD(?:\s[^>]*)?>(.*?)</(?:\w+:)?ORD>", re.S)

_FIELDS = ("obligor_id", "name", "lei", "cik", "action_date", "grade", "notch",
           "rating_type", "rating_subtype", "sec_class")
_EXCLUDED = {"d", "sd", "rd", "wd", "we", "wo"}
_CFR = "lt corporate family ratings"
_ISSUER = "lt issuer rating"
_SHORT_TERM = {"short term", "short-term", "st"}


def _unescape(text: str) -> str:
    for old, new in (("&amp;", "&"), ("&apos;", "'"), ("&quot;", '"'), ("&lt;", "<"), ("&gt;", ">")):
        text = text.replace(old, new)
    return text


def _field(block: str, name: str) -> str:
    match = re.search(r"<(?:\w+:)?%s(?:\s[^>]*)?>([^<]*)<" % name, block)
    return _unescape(match.group(1).strip().strip('"')) if match else ""


def _fold(text: str) -> str:
    return norm_space(text).casefold().replace(" ", "")


def _agency(agency: str) -> str:
    name = re.sub(r"[^a-z]", "", (agency or "").lower())
    if "mood" in name:
        return "moody"
    if "fitch" in name:
        return "fitch"
    if "poor" in name or name.startswith("sp"):
        return "sp"
    return ""


def _in_series(agency: str, row: dict) -> bool:
    kind = _agency(agency)
    rating_type = norm_space(row["rating_type"]).casefold()
    if kind == "moody":
        return rating_type in (_CFR, _ISSUER)
    if kind == "fitch":
        return rating_type == "long term issuer default rating"
    if kind == "sp":
        return (
            norm_space(row["sec_class"]).casefold() == "corporate"
            and rating_type == "issuer credit rating"
            and norm_space(row["rating_subtype"]).casefold() == "local currency lt"
        )
    return False


def _excluded(row: dict) -> bool:
    grade = _fold(row["grade"])
    if grade in _EXCLUDED or "sf" in grade or "(exp)" in grade:
        return True
    term = norm_space(row["rating_term"]).casefold()
    for text in (term, row["rating_type"], row["rating_subtype"]):
        value = norm_space(text).casefold()
        if value in _SHORT_TERM or "short term" in value or "short-term" in value:
            return True
    return False


def _key(row: dict) -> str:
    if row["obligor_id"]:
        return row["obligor_id"]
    if row["lei"]:
        return "LEI:" + row["lei"]
    if row["name"].strip():
        return "NAME:" + row["name"].strip().upper()
    return ""


def parse(xml: bytes, agency: str) -> list[dict]:
    """Return the kept rating events of one 17g-7 document as notch-labelled dicts."""
    text = xml.decode("utf-8", errors="replace")
    kept = []
    for obligor in _OBLIGOR.findall(text):
        base = {
            "obligor_id": _field(obligor, "OI"),
            "name": _field(obligor, "OBNAME"),
            "lei": _field(obligor, "LEI"),
            "cik": _field(obligor, "CIK"),
            "sec_class": _field(obligor, "OSC"),
        }
        for rating in _RATING.findall(obligor):
            row = {
                **base,
                "action_date": _field(rating, "RAD"),
                "grade": _field(rating, "R"),
                "rating_type": _field(rating, "RT"),
                "rating_subtype": _field(rating, "RST"),
                "rating_term": _field(rating, "RTT"),
            }
            if not _in_series(agency, row) or _excluded(row):
                continue
            notch = scale.notch(agency, row["grade"])
            if notch is None:
                continue
            row["notch"] = notch
            kept.append(row)

    if _agency(agency) == "moody":
        cfr_dates: dict[str, list[str]] = {}
        for row in kept:
            key = _key(row)
            if key and norm_space(row["rating_type"]).casefold() == _CFR:
                cfr_dates.setdefault(key, []).append(row["action_date"])
        remaining = []
        for row in kept:
            key, when = _key(row), row["action_date"]
            is_issuer = norm_space(row["rating_type"]).casefold() == _ISSUER
            active = key and when and any(
                date and date <= when for date in cfr_dates.get(key, ())
            )
            if not (is_issuer and active):
                remaining.append(row)
        kept = remaining

    return [{name: row[name] for name in _FIELDS} for row in kept]


COLUMNS = [
    "agency", "source_file_date", "sec_class", "obligor_name", "obligor_id", "lei", "rating",
    "action_date", "action_class", "rating_type", "rating_subtype", "rating_term",
    "outlook", "watch", "issuer_paid", "action_note",
]

SOURCES = [
    ("S&P", "SP-Corporate-*.zip", lambda name: name.endswith("OBLIGOR.xml")),
    ("S&P", "SP-Financial-*.zip", lambda name: name.endswith("OBLIGOR.xml")),
    ("S&P", "SP-Insurance-*.zip", lambda name: name.endswith("OBLIGOR.xml")),
    ("Fitch", "Fitch_Ratings-*.zip", lambda name: any(
        key in name for key in ("-Corporate-", "-Financial-", "-Insurance-"))),
    ("Moody's", "xbrl100-obligor-*.zip", lambda name: True),
]


def _text(raw):
    return raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw or "")


def parse_xbrl(agency, file_date, raw):
    """Yield every obligor-level event in one XBRL document as a lecture COLUMNS row."""
    text = _text(raw)
    for obligor in _OBLIGOR.findall(text):
        name = _unescape(_field(obligor, "OBNAME"))
        obligor_id = _field(obligor, "OI")
        lei = _field(obligor, "LEI")
        sec_class = _field(obligor, "OSC")
        for rating in _RATING.findall(obligor):
            yield {
                "agency": agency,
                "source_file_date": file_date,
                "sec_class": sec_class,
                "obligor_name": name,
                "obligor_id": obligor_id,
                "lei": lei,
                "rating": _field(rating, "R"),
                "action_date": _field(rating, "RAD"),
                "action_class": _field(rating, "RAC"),
                "rating_type": _unescape(_field(rating, "RT")),
                "rating_subtype": _unescape(_field(rating, "RST")),
                "rating_term": _unescape(_field(rating, "RTT")),
                "outlook": _field(rating, "ROL"),
                "watch": _field(rating, "WST"),
                "issuer_paid": _field(rating, "IP"),
                "action_note": _unescape(_field(rating, "OAN")),
            }


def parse_archives(data_dir, out_dir):
    """Lecture parse_archives: select members, write events.csv.gz, return per-agency counts."""
    data_dir = Path(data_dir)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    table = out_dir / "events.csv.gz"
    counts = {}
    with gzip.open(str(table), "wt", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for agency, pattern, pick in SOURCES:
            for zpath in sorted(data_dir.glob(pattern)):
                match = re.search(r"(\d{4}-\d\d-\d\d)", zpath.name)
                file_date = match.group(1) if match else ""
                with zipfile.ZipFile(str(zpath)) as archive:
                    for member in archive.namelist():
                        if not pick(member):
                            continue
                        text = archive.read(member).decode("utf-8", errors="replace")
                        for row in parse_xbrl(agency, file_date, text):
                            writer.writerow(row)
                            counts[agency] = counts.get(agency, 0) + 1
    return counts


def read_events(path):
    """Stream lecture COLUMNS rows back from an events.csv.gz."""
    with gzip.open(str(path), "rt", newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            yield row


def _series_row(row):
    return {
        "sec_class": row.get("sec_class", ""),
        "rating_type": row.get("rating_type", ""),
        "rating_subtype": row.get("rating_subtype", ""),
        "grade": row.get("rating", ""),
        "rating_term": row.get("rating_term", ""),
    }


def in_series(row):
    """Our s.6 series rules, applied to a lecture event AFTER parsing."""
    return _in_series(row.get("agency", ""), _series_row(row))


def series_counts(events, corporate_only=False):
    """Count lecture events per agency and rating_type after applying our series filter."""
    counts = collections.defaultdict(lambda: collections.Counter())
    for row in events or []:
        if not in_series(row):
            continue
        if corporate_only and str(row.get("sec_class") or "").strip().casefold() != "corporate":
            continue
        counts[row.get("agency", "")][row.get("rating_type", "")] += 1
    return {agency: dict(sorted(values.items())) for agency, values in counts.items()}
