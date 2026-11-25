"""Read agency 17g-7(b) obligor rating histories and keep only the s.6 label series."""
from __future__ import annotations

import re
import sys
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
