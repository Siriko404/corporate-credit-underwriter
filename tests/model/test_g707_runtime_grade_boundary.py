import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_SRC = str(_ROOT / "src")
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
for p in (_SRC, _TOOLS):
    if p not in sys.path:
        sys.path.insert(0, p)

from crmodel import build_prices, features, grade_cli, infer
import model_gate


class G707RuntimeGradeBoundaryTest(unittest.TestCase):
    def test_max_price_gap_rejects_stale_2025_and_accepts_2024(self):
        prices = {
            "stocks": {"80000": [["2024-12-30", 0.01, 20.0, 100000.0]]},
            "index": [["2024-12-30", 0.005]],
            "cpi": {2024: 310.0, 2025: 315.0},
        }
        ok_2024, _ = infer._price_gap_status(prices, "80000", "2024-12-31")
        self.assertTrue(ok_2024)
        ok_2025, reason_2025 = infer._price_gap_status(prices, "80000", "2025-12-31")
        self.assertFalse(ok_2025)
        self.assertIn("2024-12-30", reason_2025)
        self.assertIn(str(features.MAX_PRICE_GAP_DAYS), reason_2025)

    def test_build_prices_produces_infer_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "stocks.csv").write_text("permno,date,ret,prc,shrout\n80000,2024-12-30,0.01,25.0,1000\n")
            (t / "index.csv").write_text("date,vwretd\n2024-12-30,0.002\n")
            (t / "cpi.csv").write_text("year,cpi\n2024,310.5\n")
            (t / "panel.csv").write_text("fy,beta,se\n2023,1.2,0.03\n2024,0.8,0.05\n")
            out = t / "prices.json"
            payload = build_prices.build_prices(
                stocks_csv=t / "stocks.csv",
                index_csv=t / "index.csv",
                cpi_csv=t / "cpi.csv",
                panel_csv=t / "panel.csv",
                split_year=2023,
                out_path=out,
            )
            self.assertIn("80000", payload["stocks"])
            self.assertEqual(payload["cpi"]["2024"], 310.5)
            # fy_means computed from train years <= split_year only
            self.assertAlmostEqual(payload["fy_means"]["beta"], 1.2)
            self.assertAlmostEqual(payload["fy_means"]["se"], 0.03)

    def test_grade_cli_boundary_strips_licensed_fields(self):
        raw = {
            "state": "graded",
            "grades": [{"agency": "S&P", "notch": 9, "grade": "BBB", "category": "BBB", "size": 12.3, "beta": 1.1}],
            "lines": ["Model grades: S&P predicted BBB (notch 9, category BBB)"],
            "size": 12.3,
            "beta": 1.1,
            "se": 0.02,
            "permno": "80000",
        }
        san = grade_cli.sanitize_response(raw)
        serialized = json.dumps(san)
        for forbidden in ("size", "beta", "permno", "12.3"):
            self.assertNotIn(forbidden, serialized)
        self.assertEqual(san["state"], "graded")
        self.assertEqual(san["grades"][0]["grade"], "BBB")

    def test_model_gate_uses_grade_boundary_cmd(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            wrapper = t / "fake_boundary.py"
            wrapper.write_text(
                "import json, sys\n"
                "print(json.dumps({'state': 'no price', 'grades': [], 'date': '2025-12-31', "
                "'reason': 'last price 2024-12-30 exceeds 14-day max gap', "
                "'lines': ['Model grades: not computed (no licensed price data for 2025-12-31)']}))\n",
                encoding="utf-8",
            )
            env = {"CREDIT_REVIEW_GRADE_CMD": f"{sys.executable} {wrapper}"}
            res = model_gate.grades({"fy_end": "2025-12-31", "rows": []}, {"cik": "0000000001"}, env)
            self.assertEqual(res["state"], "no price")
            self.assertEqual(res["grades"], [])
            self.assertIn("2025-12-31", res["lines"][0])

    def test_g7_compact_rounded_score_lines(self):
        row = {
            "scores": {
                "F0": 0.345678912345, "DC": 0.123456789, "ADC": 0.987654321,
                "stdY": 1.23456789, "cat_exact": 0.555555555, "cat_w1": 0.87654321,
                "off2plus": 0.04321, "log_loss7": 0.9123456789, "ece10": 0.0412345,
                "ccc_ratio": 1.111111, "base_log_loss": 1.7654321,
            },
            "baseline": {"F0": 0.123456789, "cat_w1": 0.543210987, "log_loss7": 1.7654321},
        }
        lines = infer._score_lines(row, "S&P", "rf", "set1")
        self.assertLessEqual(len(lines), 5)
        for l in lines:
            self.assertNotIn("0.3456789", l)
            self.assertIn("[data:results_a.json#", l)


if __name__ == "__main__":
    unittest.main()
