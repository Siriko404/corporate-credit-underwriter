"""G206 (Item 15 TRAIN-SERVE): infer.py and features.py produce identical feature values including missing parts."""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src"))

from crmodel import features, infer  # noqa: E402


def _make_facts(include_short_term: bool = True):
    rows = [
        {"line": "operating_income", "value": 100.0, "period_end": "2025-12-31"},
        {"line": "dep_amort", "value": 20.0, "period_end": "2025-12-31"},
        {"line": "interest_expense", "value": 10.0, "period_end": "2025-12-31"},
        {"line": "net_income", "value": 60.0, "period_end": "2025-12-31"},
        {"line": "revenue", "value": 1000.0, "period_end": "2025-12-31"},
        {"line": "total_assets", "value": 1000.0, "period_end": "2025-12-31"},
        {"line": "total_equity", "value": 400.0, "period_end": "2025-12-31"},
        {"line": "current_assets", "value": 300.0, "period_end": "2025-12-31"},
        {"line": "current_liabilities", "value": 150.0, "period_end": "2025-12-31"},
        {"line": "debt_current", "value": 50.0, "period_end": "2025-12-31"},
        {"line": "debt_noncurrent", "value": 200.0, "period_end": "2025-12-31"},
        {"line": "goodwill", "value": 10.0, "period_end": "2025-12-31"},
        {"line": "intangibles", "value": 15.0, "period_end": "2025-12-31"},
        {"line": "ppe_net", "value": 500.0, "period_end": "2025-12-31"},
    ]
    if include_short_term:
        rows.append({"line": "short_term_borrowings", "value": 30.0, "period_end": "2025-12-31"})
    return {"rows": rows}


class TrainServeParityTest(unittest.TestCase):
    def test_missing_debt_part_matches_training_exactly(self):
        facts_partial = _make_facts(include_short_term=False)
        vals = features.flat(facts_partial["rows"])
        train_td = features.total_debt_parts(vals)
        serve_td = infer._total_debt(vals)
        self.assertEqual(train_td, 250.0)
        self.assertEqual(serve_td, float(train_td))
        self.assertEqual(infer._critical_missing(vals), [])

        # Full features match identically between training and serving
        train_s2 = features.set2(facts_partial)
        serve_all = infer.compute_features(facts_partial, "2025-12-31")
        self.assertEqual(serve_all["set2"], train_s2)

    def test_complete_debt_parts_match_training_exactly(self):
        facts_full = _make_facts(include_short_term=True)
        vals = features.flat(facts_full["rows"])
        train_td = features.total_debt_parts(vals)
        serve_td = infer._total_debt(vals)
        self.assertEqual(serve_td, 280.0)
        self.assertEqual(serve_td, float(train_td))
        self.assertEqual(infer._critical_missing(vals), [])
        self.assertEqual(infer.compute_features(facts_full, "2025-12-31")["set2"], features.set2(facts_full))


if __name__ == "__main__":
    unittest.main()
