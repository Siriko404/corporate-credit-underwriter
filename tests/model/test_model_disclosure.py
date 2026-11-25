import json
import sys
import tempfile
import unittest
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

import model_gate
from crmodel import infer
from tests import _evidence
from tests.model.test_missing_inputs import (
    _facts, _meta, _model_dir, _write_json, _write_prices,
)

_CAVEAT = "scores come from agency-rated companies; an unrated company may differ"


class ModelDisclosureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        ranges = {name: [-100.0, 100.0] for name in (
            "Debt/EBITDA", "FFO/Total Debt", "EBITDA/Interest", "FFO/Interest",
            "CFO/Debt", "FFO/Net Profit", "NWC/Revenue",
            "Current Assets/Current Liabilities", "(FFO + Cash)/Current Liabilities",
            "EBITDA/Revenues", "Cash/Total Debt", "Total Debt/Tangible Net Worth",
            "Total Debt/Revenue", "Debt/Capital", "Cash/Asset",
            "Total Fixed Capital/Total Fixed Assets", "Equity/Asset", "NWC/Total Assets",
            "Retained Earnings/Total Assets",
        )}
        ranges["Debt/EBITDA"] = [0.0, 1.0]
        self.model_dir = _model_dir(self.root, ranges=ranges)
        self.env = {"CREDIT_REVIEW_MODEL_DIR": str(self.model_dir)}

    def _assert_disclosure(self, lines):
        joined = "\n".join(lines)
        self.assertTrue(any(
            "S&P predicted" in line and "notch" in line and "category" in line
            for line in lines
        ))
        self.assertIn("training window FY2015-FY2019", joined)
        self.assertIn("test window FY2020-FY2024", joined)
        self.assertIn("model build date 2026-01-15", joined)
        self.assertIn("vs baseline", joined)
        self.assertIn(
            "[data:results_a.json#S&P.bagged_trees.set2.F0]", joined
        )
        self.assertIn(
            "[data:results_a.json#S&P.baseline.set2.F0]", joined
        )
        self.assertIn("model tested up to FY2024; reviewed FY2025 is later", lines)
        self.assertIn(
            "input outside training 1st-99th percentile: Debt/EBITDA", lines
        )
        self.assertIn(_CAVEAT, lines)

    def test_disclosure_strings(self):
        result = infer.grade(_facts(), _meta(), self.model_dir, self.env)
        self.assertEqual(result["state"], "graded")
        self.assertEqual(len(result["grades"]), 1)
        self._assert_disclosure(result["lines"])
        _evidence.write("mod09_model_disclosure.json", {
            "graded_state": result["state"],
            "grades": result["grades"],
            "lines": result["lines"],
        })

    def test_gate_renders_canonical_disclosure(self):
        expected = infer.grade(_facts(), _meta(), self.model_dir, self.env)
        result = model_gate.grades(_facts(), _meta(), self.env)
        self.assertEqual(result["state"], "graded")
        self.assertEqual(result["lines"], expected["lines"])
        self._assert_disclosure(result["lines"])

    def test_interviewer_machine_output(self):
        result = model_gate.grades(_facts(), _meta(), {})
        self.assertEqual(result["state"], "not available")
        self.assertEqual(result["grades"], [])
        self.assertEqual(
            result["lines"], ["Model grades: not available on this device"]
        )

    def test_set1_fewer_than_three_years(self):
        model_dir = _model_dir(self.root / "set1", input_set="set1")
        price_dir = _write_prices(self.root / "set1", None, days=252)
        result = infer.grade(
            _facts(), _meta(), model_dir,
            {
                "CREDIT_REVIEW_MODEL_DIR": str(model_dir),
                "CREDIT_REVIEW_PRICE_DIR": str(price_dir),
            },
        )
        self.assertEqual(result["state"], "graded")
        self.assertIn("fewer than 3 years", "\n".join(result["lines"]))

    def test_set1_uses_actual_fiscal_year_end(self):
        end = "2025-09-30"
        facts = _facts()
        facts["fy_end"] = end
        for row in facts["rows"]:
            row["period_end"] = end
            if row.get("period_start"):
                row["period_start"] = "2024-10-01"
        meta = _meta()
        meta["fy_end"] = end
        model_dir = _model_dir(
            self.root / "noncalendar", input_set="set1", ranges={"size": [1.0, 2.0]}
        )
        price_dir = _write_prices(
            self.root / "noncalendar", None, days=252, end=end
        )
        price_path = price_dir / "prices.json"
        payload = json.loads(price_path.read_text(encoding="utf-8"))
        payload["stocks"]["10001"].append(["2025-10-15", 0.01, 100.0, 100.0])
        _write_json(price_path, payload)
        result = infer.grade(
            facts, meta, model_dir,
            {
                "CREDIT_REVIEW_MODEL_DIR": str(model_dir),
                "CREDIT_REVIEW_PRICE_DIR": str(price_dir),
            },
        )
        self.assertEqual(result["state"], "graded")
        self.assertFalse(any(
            "percentile: size" in line for line in result["lines"]
        ))

    def test_covariate_flag_is_agency_specific(self):
        model_dir = _model_dir(
            self.root / "agencies", agencies=("S&P", "Moody's"),
            ranges={
                "S&P": {"Debt/EBITDA": [0.0, 1.0]},
                "Moody's": {"Debt/EBITDA": [0.0, 3.0]},
            },
        )
        result = infer.grade(
            _facts(), _meta(), model_dir,
            {"CREDIT_REVIEW_MODEL_DIR": str(model_dir)},
        )
        self.assertEqual(result["state"], "graded")
        self.assertEqual(len(result["grades"]), 2)
        flag = "input outside training 1st-99th percentile: Debt/EBITDA"
        self.assertEqual(result["lines"].count(flag), 1)
        moodys = next(
            index for index, line in enumerate(result["lines"])
            if "Moody's predicted" in line
        )
        sp = next(
            index for index, line in enumerate(result["lines"])
            if "S&P predicted" in line
        )
        self.assertLess(moodys, sp)
        self.assertLess(sp, result["lines"].index(flag))

    def test_unpaired_score_does_not_claim_baseline(self):
        result = infer.grade(_facts(), _meta(), self.model_dir, self.env)
        joined = "\n".join(result["lines"])
        self.assertNotIn("mean notch distance vs baseline", joined)
        self.assertIn("mean notch distance: test 0.1", joined)

    def test_no_staleness_notice_when_review_year_is_tested(self):
        model_dir = _model_dir(self.root / "current", test_window="2020-2025")
        result = infer.grade(
            _facts(), _meta(), model_dir,
            {"CREDIT_REVIEW_MODEL_DIR": str(model_dir)},
        )
        self.assertEqual(result["state"], "graded")
        self.assertFalse(any(
            line.startswith("model tested up to FY") for line in result["lines"]
        ))


if __name__ == "__main__":
    unittest.main()
