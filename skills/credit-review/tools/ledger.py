"""One citation ledger: every rendered figure is formatted here and paired with its marker for the audit."""
from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_EVEN

from common import write_json

_FREE_NUM = re.compile(
    r"(?P<num>-?\d[\d,]*(?:\.\d+)?)(?P<suffix>:1|x|%|to\s+1\.00)?",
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


def cited_text(led: Ledger, text, marker: str) -> str:
    """Cite every figure in free text while printing each token exactly as written."""
    raw = str(text or "")

    def replace(match):
        token = match.group("num")
        places = len(token.partition(".")[2]) if "." in token else 0
        led.fig(Decimal(token.replace(",", "")), places, marker, "num")
        return f"{token}{match.group('suffix') or ''} {marker}"

    rendered, count = _FREE_NUM.subn(replace, raw)
    return rendered if count else f"{raw} {marker}"
