"""One citation ledger: every rendered figure is formatted here and paired with its marker for the audit."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_EVEN

from common import write_json


class Ledger:
    def __init__(self):
        self.entries: list[tuple[str, str]] = []

    def fig(self, value: Decimal, places: int, marker: str, kind: str = "num") -> str:
        amount = Decimal(value)
        if kind == "usd_m":
            amount /= Decimal(1000000)
            places = 1
        quantum = Decimal(1).scaleb(-places)
        rounded = amount.quantize(quantum, rounding=ROUND_HALF_EVEN)
        formatted = f"{rounded:,.{places}f}"
        if kind == "pct":
            formatted += "%"
        elif kind == "x":
            formatted += "x"
        self.entries.append((marker, formatted))
        return f"{formatted} {marker}"

    def dump(self, path) -> None:
        write_json(path, self.entries)
