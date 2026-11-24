import json
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
DATA = _ROOT / "skills" / "credit-review" / "data"

FILLED_PD = {
    "filled": True,
    "pd": {
        "AAA-AA": "0.0001",
        "A": "0.001",
        "BBB": "0.004",
        "BB": "0.02",
        "B": "0.08",
        "CCC": "0.25",
        "CC-C": "0.40",
    },
}


def load(name):
    with open(DATA / name, encoding="utf-8") as fh:
        return json.load(fh)


def data(pd_table=None):
    return {
        "pricing_assumptions": load("pricing_assumptions.json"),
        "risk_weights": load("risk_weights.json"),
        "pd_table": FILLED_PD if pd_table is None else pd_table,
    }


def facility(**fields):
    row = {
        "kind": "facility",
        "name": "Revolver",
        "commitment": 480.3,
        "drawn": 480.3,
        "unit": "millions",
        "rate_text": "6.22%",
    }
    row.update(fields)
    return row


def rating(grade, agency="S&P", what="issuer credit rating"):
    return {
        "kind": "rating",
        "agency": agency,
        "grade": grade,
        "what_is_rated": what,
        "date": "2026-03-01",
    }
