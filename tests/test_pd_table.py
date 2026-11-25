import json
import re
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse

_ROOT = Path(__file__).resolve().parents[1]
_DATA = _ROOT / "skills" / "credit-review" / "data"
_TOOLS = _ROOT / "skills" / "credit-review" / "tools"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import pricing

from tests import _pricing

_ORDER = ["AAA-AA", "A", "BBB", "BB", "B", "CCC", "CC-C"]
_VALUES = {
    "AAA-AA": "0.0003",
    "A": "0.0003",
    "BBB": "0.0016",
    "BB": "0.0048",
    "B": "0.0207",
    "CCC": "0.0714",
    "CC-C": "0.1640",
}
_FOUR_PLACES = re.compile(r"^\d+\.\d{4}$")


def _load(name):
    with open(_DATA / name, encoding="utf-8") as fh:
        return json.load(fh)


class PdTableTest(unittest.TestCase):
    def test_pd_table_filled(self):
        table = _load("pd_table.json")
        self.assertTrue(table["filled"])
        for key in ("study_title", "study_url", "published_date", "table_ref"):
            self.assertIsInstance(table[key], str)
            self.assertTrue(table[key])
        self.assertEqual(urlparse(table["study_url"]).hostname, "www.sec.gov")
        date.fromisoformat(table["published_date"])
        categories = table["categories"]
        self.assertEqual(set(categories), set(_ORDER))
        for value in categories.values():
            self.assertIsInstance(value, str)
            self.assertRegex(value, _FOUR_PLACES)

    def test_pd_table_values(self):
        self.assertEqual(_load("pd_table.json")["categories"], _VALUES)

    def test_pd_table_floor_and_order(self):
        values = [_load("pd_table.json")["categories"][key] for key in _ORDER]
        for value in values:
            self.assertGreaterEqual(Decimal(value), Decimal("0.0003"))
        for earlier, later in zip(values, values[1:]):
            self.assertLessEqual(Decimal(earlier), Decimal(later))

    def test_pricing_uses_table(self):
        data = {
            "pricing_assumptions": _load("pricing_assumptions.json"),
            "risk_weights": _load("risk_weights.json"),
            "pd_table": _load("pd_table.json"),
        }
        kept = [_pricing.facility(), _pricing.rating("BB")]
        result = pricing.price(kept, None, {}, data)
        self.assertEqual(result["pd"], Decimal("0.0048"))
        self.assertNotIn("not computed (PD table not filled)", result["messages"])


if __name__ == "__main__":
    unittest.main()
