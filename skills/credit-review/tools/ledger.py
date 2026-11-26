"""One citation ledger: every rendered figure is formatted here and paired with its marker for the audit."""
from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_EVEN

import common
from common import write_json

_FREE_NUM = re.compile(
    r"(?P<num>(?:(?<![A-Za-z0-9%])-)?\d[\d,]*(?:\.\d+)?)(?P<suffix>\s*(?::1|x|%|to\s+1(?:\.0+)?))?",
    re.I,
)
_MONTHS = (
    r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
)
PROSE_SKIP = re.compile(
    r"(?<!\$)\(\d{1,2}\)(?!\s*(?:%|bps|x|:1|million|thousand|billion))"
    r"|\b(?:" + _MONTHS + r")\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,\s*(?:19|20)\d{2})?\b"
    r"|\b(?:" + _MONTHS + r")\.?\s+(?:19|20)\d{2}\b",
    re.I,
)


class Ledger:
    def __init__(self):
        self.entries: list[tuple[str, str, Decimal, str, int]] = []

    def fig(self, value: Decimal, places: int, marker: str, kind: str = "num") -> str:
        raw = Decimal(value)
        amount = raw
        if kind == "usd_m":
            amount /= Decimal(1000000)
        elif kind == "pct":
            amount *= Decimal(100)
        elif kind == "bps":
            amount *= Decimal(10000)
        quantum = Decimal(1).scaleb(-places)
        rounded = amount.quantize(quantum, rounding=ROUND_HALF_EVEN)
        formatted = f"{rounded:,.{places}f}"
        if kind == "pct":
            formatted += "%"
        elif kind == "x":
            formatted += "x"
        elif kind == "bps":
            formatted += " bps"
        self.entries.append((marker, formatted, raw, kind, places))
        return f"{formatted} {marker}"

    def dump(self, path) -> None:
        write_json(
            path,
            [
                [marker, formatted, str(raw), kind, places]
                for marker, formatted, raw, kind, places in self.entries
            ],
        )


def cited_text(led: Ledger, text, marker: str, *, append_if_empty: bool = True) -> str:
    """Cite every figure in free text while printing each token exactly as written."""
    raw = str(text or "")

    def replace(match):
        token = match.group("num")
        places = len(token.partition(".")[2]) if "." in token else 0
        led.fig(Decimal(token.replace(",", "")), places, marker, "num")
        return f"{match.group(0)} {marker}"

    skips = sorted(
        [(m.start(), m.end()) for m in common._GRADE_TOKEN.finditer(raw)]
        + [(m.start(), m.end()) for m in PROSE_SKIP.finditer(raw)]
    )
    merged = []
    for start, end in skips:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    pieces = []
    count = 0
    pos = 0
    for start, end in merged:
        rendered, used = _FREE_NUM.subn(replace, raw[pos:start])
        pieces.append(rendered)
        pieces.append(raw[start:end])
        count += used
        pos = end
    rendered, used = _FREE_NUM.subn(replace, raw[pos:])
    pieces.append(rendered)
    count += used
    result = "".join(pieces)
    if count:
        return result
    return f"{raw} {marker}" if append_if_empty else raw
