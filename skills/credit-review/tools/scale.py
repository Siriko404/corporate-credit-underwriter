"""The 21-notch long-term rating scale (s.6): agency grade to notch, notch to category, default detection."""
from __future__ import annotations

import json
import re
from pathlib import Path

from common import norm_space

_DATA = Path(__file__).parents[1] / "data" / "scale.json"
_TABLE = None


def _table() -> dict:
    global _TABLE
    if _TABLE is None:
        with open(_DATA, encoding="utf-8") as fh:
            _TABLE = json.load(fh)
    return _TABLE


def _column(agency: str) -> str | None:
    name = re.sub(r"[^a-z]", "", (agency or "").lower())
    if "mood" in name:
        return "moody"
    if "fitch" in name or "poor" in name or name.startswith("sp"):
        return "sp_fitch"
    return None


def notch(agency: str, grade: str) -> int | None:
    column = _column(agency)
    if column is None:
        return None
    target = norm_space(grade).replace(" ", "").lower()
    for row in _table()["notches"]:
        if row[column].lower() == target:
            return row["notch"]
    return None


def category(notch: int) -> str:
    for row in _table()["notches"]:
        if row["notch"] == notch:
            return row["category"]
    return ""


def is_default(grade: str) -> bool:
    return norm_space(grade).replace(" ", "").upper() in _table()["defaults"]


def sp_grade(notch: int) -> str:
    for row in _table()["notches"]:
        if row["notch"] == notch:
            return row["sp_fitch"]
    return ""
