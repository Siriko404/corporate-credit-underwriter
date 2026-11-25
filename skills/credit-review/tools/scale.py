"""The 21-notch long-term rating scale (s.6): agency grade to notch, notch to category, default detection."""
from __future__ import annotations

import json
import re
from pathlib import Path

from common import norm_space

_DATA = Path(__file__).parents[1] / "data" / "scale.json"
_TABLE = None
_DEFAULTS = frozenset({"D", "SD", "RD"})


def _table() -> dict:
    global _TABLE
    if _TABLE is None:
        with open(_DATA, encoding="utf-8") as fh:
            _TABLE = json.load(fh)
    return _TABLE


def _column(agency: str) -> str | None:
    name = re.sub(r"[^a-z]", "", (agency or "").lower())
    if "mood" in name:
        return "moodys"
    if "fitch" in name or "poor" in name or name.startswith("sp"):
        return "sp_fitch"
    return None


def notch(agency: str, grade: str) -> int | None:
    column = _column(agency)
    if column is None:
        return None
    target = norm_space(grade).replace(" ", "").lower()
    for key, value in _table()[column].items():
        if key.replace(" ", "").lower() == target:
            return value
    return None


def category(notch: int) -> str:
    for name, first, last in _table()["categories"]:
        if first <= notch <= last:
            return name
    return ""


def is_default(grade: str) -> bool:
    return norm_space(grade).replace(" ", "").upper() in _DEFAULTS


def sp_grade(notch: int) -> str:
    if not 1 <= notch <= 21:
        raise ValueError(f"notch out of range: {notch}")
    for grade, value in _table()["sp_fitch"].items():
        if value == notch:
            return grade
    return ""
