"""Test-only helpers: deterministic synthetic model data (public values only)."""
from __future__ import annotations

import random

_NS = "urn:credit-review:17g7"


def _esc(value) -> str:
    if value is None:
        return ""
    text = str(value)
    for old, new in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"), ('"', "&quot;")):
        text = text.replace(old, new)
    return text


def panel(n_firms: int, years: int, seed: int) -> list[dict]:
    """Return a deterministic synthetic panel of company-year rows."""
    rng = random.Random(seed)
    grades = ["AAA", "AA+", "A", "BBB-", "BB+", "B", "CCC", "CC"]
    rows = []
    for firm in range(n_firms):
        cik = 1000000 + firm
        for year in range(years):
            rows.append({
                "cik": f"{cik:010d}",
                "fy": 2015 + year,
                "agency": "S&P",
                "grade": grades[rng.randrange(len(grades))],
                "notch": rng.randrange(1, 22),
                "assets": round(rng.uniform(1e8, 1e11), 2),
                "debt": round(rng.uniform(1e7, 1e10), 2),
                "interest": round(rng.uniform(1e6, 1e8), 2),
            })
    return rows


def ratings_xml(agency: str, rows: list[dict]) -> bytes:
    """Render synthetic 17g-7 obligor/rating XML for one agency."""
    parts = ['<?xml version="1.0" encoding="UTF-8"?>', f'<r:RatingData xmlns:r="{_NS}">']
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        grouped.setdefault(str(row.get("obligor_id", "")), []).append(row)
    for oid, events in grouped.items():
        first = events[0]
        parts.append("<r:OD>")
        for tag, key in (("OI", "obligor_id"), ("OBNAME", "name"), ("LEI", "lei"),
                         ("CIK", "cik"), ("OSC", "sec_class")):
            parts.append(f"<r:{tag}>{_esc(first.get(key, ''))}</r:{tag}>")
        for event in events:
            parts.append("<r:ORD>")
            for tag, key in (("R", "grade"), ("RAD", "action_date"), ("RAC", "action_class"),
                             ("RT", "rating_type"), ("RST", "rating_subtype"), ("RTT", "rating_term")):
                parts.append(f"<r:{tag}>{_esc(event.get(key, ''))}</r:{tag}>")
            parts.append("</r:ORD>")
        parts.append("</r:OD>")
    parts.append("</r:RatingData>")
    return ("\n".join(parts) + "\n").encode("utf-8")
