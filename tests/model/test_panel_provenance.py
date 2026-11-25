"""Panel provenance: first-filed facts, feature verification and rating-state ties."""
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

try:
    import numpy
except ImportError:
    raise unittest.SkipTest("model deps absent")

_ROOT = Path(__file__).resolve().parents[2]
for _part in ("src", "skills/credit-review/tools"):
    _path = str(_ROOT / _part)
    if _path not in sys.path:
        sys.path.insert(0, _path)

from crmodel import build_panel, features


CIK = "0000001000"
FILED = date(2017, 2, 15)


def _snapshot(restate=False):
    filed = FILED.isoformat()
    lines = {
        "revenue": 1000, "operating_income": 130, "dep_amort": 70,
        "net_income": 80, "interest_expense": 20, "long_term_debt": 200,
        "current_assets": 300, "current_liabilities": 150,
        "debt_current": 150, "debt_noncurrent": 200, "short_term_borrowings": 50,
        "total_equity": 400, "goodwill": 0, "intangibles": 100, "ppe_net": 500,
        "total_assets": 1000, "retained_earnings": 250, "cfo": 160,
    }
    rows = [{"line": k, "value": v, "filed": filed, "accn": "ACC-2016"} for k, v in lines.items()]
    if restate:
        rows.append({"line": "interest_expense", "value": 999, "filed": "2025-01-01", "accn": "ACC-2025"})
    return {
        "accn": "ACC-2016", "filed": FILED, "fy": 2016,
        "fy_end": date(2016, 12, 31), "rows": rows,
    }


def _panel(restate=False):
    snap = _snapshot(restate)
    filings = [{
        "cik": CIK, "fy": 2016, "filed": FILED,
        "fy_end": date(2016, 12, 31), "accn": "ACC-2016", "agency": "S&P",
    }]
    ratings = [{
        "obligor_id": "OB1", "agency": "S&P",
        "action_date": date(2017, 1, 10), "grade": "BBB+", "notch": 8,
    }]
    rows = build_panel.build(filings, {CIK: [snap]}, ratings, {"OB1": CIK})
    return rows, snap


class PanelProvenanceTest(unittest.TestCase):
    def test_first_filed_only(self):
        rows, snap = _panel()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["cik"], row["fy"], row["agency"], row["notch"]), (CIK, 2016, "S&P", 8))
        self.assertEqual(row["provenance"]["interest_expense"]["filed"], FILED.isoformat())
        self.assertEqual(build_panel.verify_provenance(row, snap), [])

        restated_rows, restated_snap = _panel(restate=True)
        self.assertEqual(build_panel.verify_provenance(restated_rows[0], restated_snap), [])
        self.assertEqual(restated_rows[0]["provenance"]["interest_expense"]["filed"], FILED.isoformat())

        bad = dict(row)
        bad["provenance"] = dict(row["provenance"])
        bad["provenance"]["interest_expense"] = {"filed": "2025-01-01"}
        self.assertEqual(len(build_panel.verify_provenance(bad, snap)), 1)

    def test_zero_unverified(self):
        rows, snap = _panel()
        row = rows[0]
        first_filed = features.flat(snap["rows"])
        facts = {"history": [dict(first_filed, fy=2016)], "current": {"rows": snap["rows"]}}
        self.assertEqual(features.verify(row, facts), [])
        bad = dict(row)
        bad["set2"] = dict(row["set2"])
        bad["set2"]["Debt/EBITDA"] = 0.0
        self.assertEqual(len(features.verify(bad, facts)), 1)
        self.assertIn("Debt/EBITDA", features.verify(bad, facts)[0])

    def test_zero_restated(self):
        rows, snap = _panel()
        self.assertEqual(len(build_panel.verify_provenance(rows[0], snap)), 0)
        bad = dict(rows[0])
        bad["provenance"] = dict(rows[0]["provenance"])
        bad["provenance"]["revenue"] = {"filed": "2025-01-01"}
        self.assertEqual(len(build_panel.verify_provenance(bad, snap)), 1)

    def test_rating_state_ties(self):
        actions = [
            {"action_date": date(2020, 1, 1), "grade": "A+", "notch": 5, "seq": 1},
            {"action_date": date(2020, 1, 1), "grade": "BBB", "notch": 9, "seq": 2},
        ]
        state = build_panel.rating_state(actions, date(2020, 2, 1))
        self.assertEqual(state["notch"], 9)

        tied = [
            {"action_date": date(2020, 1, 1), "grade": "A+", "notch": 5, "seq": 2},
            {"action_date": date(2020, 1, 1), "grade": "BBB", "notch": 9, "seq": 2},
        ]
        self.assertEqual(build_panel.rating_state(tied, date(2020, 2, 1))["notch"], 9)

        with_today = actions + [{"action_date": date(2020, 2, 1), "grade": "AAA", "notch": 1, "seq": 3}]
        self.assertEqual(build_panel.rating_state(with_today, date(2020, 2, 1))["notch"], 9)
        self.assertIsNone(build_panel.rating_state([], date(2020, 2, 1)))
        at_filing = [
            {"action_date": date(2017, 1, 1), "grade": "BBB", "notch": 9, "seq": 1},
            {"action_date": FILED, "grade": "BBB+", "notch": 8, "seq": 2},
        ]
        self.assertEqual(
            build_panel.rating_state(at_filing, FILED + timedelta(days=1))["notch"], 8
        )


if __name__ == "__main__":
    unittest.main()
