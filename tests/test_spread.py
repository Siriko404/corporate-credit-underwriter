import json
import unittest
from datetime import date, timedelta
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_FIXTURE = _ROOT / "tests" / "fixtures" / "KOP" / "companyfacts.json"
_RULES_PATH = _ROOT / "skills" / "credit-review" / "data" / "tag_rules.json"

import spread

ACCN = "0001315257-26-000012"
FY_END = date(2025, 12, 31)
FY_END_S = "2025-12-31"


def _rules():
    return json.loads(_RULES_PATH.read_text(encoding="utf-8"))


def _companyfacts():
    return json.loads(_FIXTURE.read_text(encoding="utf-8"))["facts"]


def _row(result, line, end=FY_END_S):
    for row in result["rows"]:
        if row["line"] == line and row["period_end"] == end:
            return row
    raise AssertionError("no row for {0} at {1}".format(line, end))


class KopSpreadTest(unittest.TestCase):
    def setUp(self):
        self.result = spread.build(_companyfacts(), FY_END, ACCN, _rules())

    def test_kop_core(self):
        self.assertEqual(round(_row(self.result, "revenue")["value"] / 1e6, 1), 1879.3)
        self.assertEqual(round(_row(self.result, "operating_income")["value"] / 1e6, 1), 167.8)
        debt = (
            _row(self.result, "debt_current")["value"]
            + _row(self.result, "debt_noncurrent")["value"]
        )
        self.assertEqual(round(debt / 1e6, 1), 919.2)

    def test_debt_current_present(self):
        row = _row(self.result, "debt_current")
        self.assertEqual(row["tag"], "LongTermDebtCurrent")
        self.assertNotIn(["debt_current", FY_END_S], self.result["no_fact"])


class DepAmortTest(unittest.TestCase):
    def test_dep_amort_no_partial_sum(self):
        def fact(value):
            return {"start": "2025-01-01", "end": FY_END_S, "val": value,
                    "accn": ACCN, "filed": "2026-02-26"}

        companyfacts = {"us-gaap": {
            "Depreciation": {"units": {"USD": [fact(57600000)]}},
            "AmortizationOfIntangibleAssets": {"units": {"USD": [fact(16000000)]}},
        }}
        rules = [r for r in _rules() if r["line"] == "dep_amort"]
        result = spread.build(companyfacts, FY_END, ACCN, rules)
        self.assertFalse([r for r in result["rows"] if r["line"] == "dep_amort"])
        self.assertTrue(any(n[0] == "dep_amort" for n in result["no_fact"]))
        self.assertNotIn(73600000, [r["value"] for r in result["rows"]])


class FirstFiledTest(unittest.TestCase):
    def test_first_filed_wins(self):
        def fact(value, accn, filed):
            return {"start": "2025-01-01", "end": FY_END_S, "val": value,
                    "accn": accn, "filed": filed}

        companyfacts = {"us-gaap": {"Revenues": {"units": {"USD": [
            fact(1000, "ACC-LATE", "2026-03-01"),
            fact(900, "ACC-EARLY", "2026-02-01"),
        ]}}}}
        rules = [{"line": "revenue", "kind": "flow", "tags": ["Revenues"]}]
        result = spread.build(companyfacts, FY_END, "ACC-LATE", rules)
        row = _row(result, "revenue")
        self.assertEqual(row["value"], 900)
        self.assertIn(1000, [a["value"] for a in row["alternates"]])


class BridgeLineTest(unittest.TestCase):
    def _rule(self):
        return next(r for r in _rules() if r["line"] == "noncontrolling_interest")

    def test_noncontrolling_interest_accepts_instant_tag(self):
        rule = self._rule()
        self.assertIn("MinorityInterest", rule["tags"])
        companyfacts = {"us-gaap": {"MinorityInterest": {"units": {"USD": [
            {"end": FY_END_S, "val": 42000000, "accn": ACCN, "filed": "2026-02-26"},
        ]}}}}
        result = spread.build(companyfacts, FY_END, ACCN, [rule])
        row = _row(result, "noncontrolling_interest")
        self.assertEqual(row["value"], 42000000)
        self.assertEqual(row["tag"], "MinorityInterest")
        self.assertIsNone(row["period_start"])
        self.assertNotIn(["noncontrolling_interest", FY_END_S], result["no_fact"])

    def test_noncontrolling_interest_prefers_flow_tag(self):
        companyfacts = {"us-gaap": {
            "NetIncomeLossAttributableToNoncontrollingInterest": {"units": {"USD": [
                {"start": "2025-01-01", "end": FY_END_S, "val": 7000000,
                 "accn": ACCN, "filed": "2026-02-26"},
            ]}},
            "MinorityInterest": {"units": {"USD": [
                {"end": FY_END_S, "val": 42000000, "accn": ACCN, "filed": "2026-02-26"},
            ]}},
        }}
        result = spread.build(companyfacts, FY_END, ACCN, [self._rule()])
        row = _row(result, "noncontrolling_interest")
        self.assertEqual(row["tag"], "NetIncomeLossAttributableToNoncontrollingInterest")
        self.assertEqual(row["value"], 7000000)
        self.assertIn(42000000, [a["value"] for a in row["alternates"]])


class UndatedFactTest(unittest.TestCase):
    def test_undated_fact_does_not_outrank_filed(self):
        def fact(value, accn, filed=None):
            out = {"start": "2025-01-01", "end": FY_END_S, "val": value, "accn": accn}
            if filed is not None:
                out["filed"] = filed
            return out

        companyfacts = {"us-gaap": {"Revenues": {"units": {"USD": [
            fact(1000, "ACC-UNDATED"),
            fact(900, "ACC-DATED", "2026-02-01"),
        ]}}}}
        rules = [{"line": "revenue", "kind": "flow", "tags": ["Revenues"]}]
        result = spread.build(companyfacts, FY_END, "ACC-UNDATED", rules)
        row = _row(result, "revenue")
        self.assertEqual(row["value"], 900)
        self.assertEqual(row["accn"], "ACC-DATED")


class DurationTest(unittest.TestCase):
    def test_52_53_week_year(self):
        def flow(days):
            start = FY_END - timedelta(days=days)
            return {"start": start.isoformat(), "end": FY_END_S}

        self.assertTrue(spread._qualifies(flow(364), "flow", FY_END_S, ACCN))
        self.assertTrue(spread._qualifies(flow(371), "flow", FY_END_S, ACCN))
        self.assertFalse(spread._qualifies(flow(340), "flow", FY_END_S, ACCN))
        self.assertTrue(spread._qualifies({"end": FY_END_S, "val": 1},
                                          "balance", FY_END_S, ACCN))
        self.assertFalse(spread._qualifies(
            {"start": "2025-01-01", "end": FY_END_S, "val": 1},
            "balance", FY_END_S, ACCN))


class LeaseLineTest(unittest.TestCase):
    def test_lease_lines_spread(self):
        companyfacts = {"us-gaap": {"OperatingLeaseLiability": {"units": {"USD": [
            {"end": FY_END_S, "val": 50, "accn": ACCN, "filed": "2026-02-26"},
        ]}}}}
        result = spread.build(companyfacts, FY_END, ACCN, _rules())
        row = _row(result, "lease_or_other_debt")
        self.assertEqual(row["value"], 50)
        self.assertNotIn("lease_or_other_debt", result["model_inputs"])


class FiscalYearWindowTest(unittest.TestCase):
    def _fact(self, end):
        return {"end": end, "val": 10, "accn": ACCN, "filed": "2026-02-26"}

    def _result(self, end):
        companyfacts = {"us-gaap": {
            "CashAndCashEquivalentsAtCarryingValue": {"units": {"USD": [
                self._fact(end),
            ]}},
        }}
        rules = [{"line": "cash", "kind": "balance",
                  "tags": ["CashAndCashEquivalentsAtCarryingValue"]}]
        return spread.build(companyfacts, FY_END, ACCN, rules)

    def test_fy_window(self):
        near = (FY_END + timedelta(days=5)).isoformat()
        far = (FY_END + timedelta(days=9)).isoformat()
        self.assertTrue(any(r["line"] == "cash" for r in self._result(near)["rows"]))
        self.assertFalse(any(r["line"] == "cash" for r in self._result(far)["rows"]))


class ModelInputsTest(unittest.TestCase):
    def test_model_inputs_empty(self):
        result = spread.build(_companyfacts(), FY_END, ACCN, _rules())
        self.assertEqual(result["model_inputs"], {})


if __name__ == "__main__":
    unittest.main()
