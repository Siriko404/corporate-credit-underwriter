import json
import re
import sys
import unittest
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import ratios

_DEFS_PATH = _ROOT / "skills" / "credit-review" / "data" / "ratio_defs.json"
_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "ratios_kop.json"
_IDS = (
    "ebitda",
    "ebitda_before_impairment",
    "gross_margin",
    "ebitda_margin",
    "revenue_growth",
    "debt_carrying",
    "net_debt_carrying",
    "debt_to_ebitda",
    "net_debt_to_ebitda",
    "ebitda_to_interest",
    "ebit_to_interest",
    "ebit_before_impairment_to_interest",
    "free_cash_flow",
    "fcf_to_debt",
    "fixed_charge_cover",
    "current_ratio",
    "days_receivable",
    "days_inventory",
    "days_payable",
    "liabilities_to_equity",
)


def _fixture():
    with open(_FIXTURE_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def _defs():
    with open(_DEFS_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def _rows_facts():
    rows = []
    for key, value in _fixture()["facts"].items():
        match = re.fullmatch(r"X_(.+)_([0-9]{4})", key)
        if match is None:
            continue
        line, year = match.group(1), match.group(2)
        rows.append(
            {"line": line, "period_end": "{0}-12-31".format(year), "value": value}
        )
    return {"rows": rows}


def _without(facts, line, year):
    dropped = "{0}-".format(year)
    kept = [
        row
        for row in facts["rows"]
        if not (row["line"] == line and row["period_end"].startswith(dropped))
    ]
    return {"rows": kept}


_EBIT_2025_MISSING = {
    "ratio_id": "ebit_to_interest",
    "year": 2025,
    "missing": ["interest_expense"],
}


class RatiosTest(unittest.TestCase):
    def test_twenty_ratios(self):
        result = ratios.build(_fixture()["facts"], _defs())
        self.assertEqual(len(result), 20)
        self.assertEqual(set(result), set(_IDS))
        self.assertTrue(all(isinstance(row, dict) for row in result.values()))

    def test_kop_values(self):
        fixture = _fixture()
        result = ratios.build(fixture["facts"], _defs())
        units = {name: definition["unit"] for name, definition in _defs().items()}
        for name, years in fixture["expected"].items():
            for year, expected in years.items():
                actual = result[name][int(year)]
                self.assertIsNotNone(actual, (name, year))
                tol = Decimal(str(ratios._TOL[units[name]]))
                self.assertLessEqual(
                    abs(Decimal(str(expected)) - actual), tol, (name, year)
                )
        for name, year, _input in fixture["skipped"]:
            self.assertIsNone(result[name][year], (name, year))

    def test_missing_input_none(self):
        facts = {
            key: value
            for key, value in _fixture()["facts"].items()
            if "interest_expense" not in key
        }
        result, _missing = ratios.build_with_missing(facts, _defs())
        for name in ("ebit_to_interest", "ebitda_to_interest",
                     "ebit_before_impairment_to_interest", "fixed_charge_cover"):
            for year in (2023, 2024, 2025):
                self.assertIsNone(result[name][year], (name, year))
        self.assertIn(_EBIT_2025_MISSING, _missing)

    def test_build_with_missing(self):
        facts = _without(_rows_facts(), "interest_expense", 2025)
        result, missing = ratios.build_with_missing(facts, _defs())
        self.assertIsNone(result["ebit_to_interest"][2025])
        self.assertIn(_EBIT_2025_MISSING, missing)
        self.assertTrue(
            all(set(item) == {"ratio_id", "year", "missing"} for item in missing)
        )

    def test_no_module_missing(self):
        self.assertFalse(hasattr(ratios, "missing"))
        missing_a = ratios.build_with_missing(
            _without(_rows_facts(), "interest_expense", 2025), _defs()
        )[1]
        missing_b = ratios.build_with_missing(_rows_facts(), _defs())[1]
        self.assertIsNot(missing_a, missing_b)
        self.assertIn(_EBIT_2025_MISSING, missing_a)
        self.assertNotIn(_EBIT_2025_MISSING, missing_b)
        missing_a.append({"sentinel": True})
        self.assertNotIn({"sentinel": True}, missing_b)


if __name__ == "__main__":
    unittest.main()
