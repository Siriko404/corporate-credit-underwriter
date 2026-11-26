import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.acceptance import skill_test


class G708PricingModelChecksTest(unittest.TestCase):
    def _make_run(self, root: Path, ticker: str, review_text: str, kept: list):
        run = root / "credit-review" / "run"
        run.mkdir(parents=True, exist_ok=True)
        (run / f"review_{ticker}.md").write_text(review_text, encoding="utf-8")
        (run / "checked.json").write_text(json.dumps({"kept": kept, "set_aside": []}), encoding="utf-8")
        (run / "meta.json").write_text(json.dumps({"ticker": ticker, "name": "Test Corp", "cik": "0000000001"}), encoding="utf-8")
        (run / "facts.json").write_text(json.dumps({"fy_end": "2025-12-31", "rows": []}), encoding="utf-8")
        return root

    def test_pricing_check_passes_correct_and_fails_tampered_required_rate(self):
        kept = [{"kind": "facility", "name": "Revolver", "commitment": 2.0, "drawn": 0, "unit": "billions"}]
        good_review = (
            "## 6. Ratings & Model Grades\n\nModel grades: not available on this device\n\n"
            "## 7. Loan Pricing & Whole-Client Return\n\n"
            "- amount: 2000.0 [R1]\n"
            "- grade: BBB [R2]\n"
            "- PD: 0.16% [data:pd_table.json#categories.BBB]\n"
            "- expected_loss: 0.07% [calc]\n"
            "- required_rate: 5.43% [calc]\n"
        )
        bad_review = good_review.replace("5.43%", "9.99%")
        with tempfile.TemporaryDirectory() as tmp:
            p1 = self._make_run(Path(tmp) / "good", "TST", good_review, kept)
            res_good = skill_test.pricing_check(p1, "TST")
            self.assertTrue(res_good["pass"], res_good)

            p2 = self._make_run(Path(tmp) / "bad", "TST", bad_review, kept)
            res_bad = skill_test.pricing_check(p2, "TST")
            self.assertFalse(res_bad["pass"])
            self.assertIn("required_rate", res_bad["reason"])

    def test_model_grade_check_passes_matching_no_price_and_fails_wrong_claim(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            wrapper = t / "boundary.py"
            wrapper.write_text(
                "import json\n"
                "print(json.dumps({'state': 'no price', 'grades': [], 'date': '2025-12-31', "
                "'reason': 'no licensed market data for any fiscal year to 2024', "
                "'lines': ['Model grades: not computed (no licensed price data for 2025-12-31)']}))\n",
                encoding="utf-8",
            )
            env = {"CREDIT_REVIEW_GRADE_CMD": f"{sys.executable} {wrapper}"}
            good_rev = ("## 6. Ratings & Model Grades\n\nModel grades: not computed for FY end 2025-12-31 "
                        "(no licensed market data for any fiscal year to 2024)\n")
            bad_rev = "## 6. Ratings & Model Grades\n\nModel grades: S&P predicted AAA (notch 1, category AAA)\n"

            p1 = self._make_run(t / "ok", "TST", good_rev, [])
            r1 = skill_test.model_grade_check(p1, "TST", env=env)
            self.assertTrue(r1["pass"], r1)

            p2 = self._make_run(t / "wrong", "TST", bad_rev, [])
            r2 = skill_test.model_grade_check(p2, "TST", env=env)
            self.assertFalse(r2["pass"])


if __name__ == "__main__":
    unittest.main()
