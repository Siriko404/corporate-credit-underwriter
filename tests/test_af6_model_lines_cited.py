"""A final AF6: every figure in a model-grade line is cited as the model's, so the citation audit passes the
grade boundary's own lines; an uncited figure outside them still fails."""
import sys
import unittest
from pathlib import Path

_TOOLS = Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import audit  # noqa: E402
import render_review  # noqa: E402

LINES = [
    "Model grades: not computed for FY end 2025-09-30 (no licensed market data for any fiscal year to 2024)",
    "input outside training 1st-99th percentile: td_ta",
    "model tested up to FY2024; reviewed FY2025 is later",
    "Model grades: S&P predicted BB+ as of FY2024 (licensed market data ends 2024-12-30) (notch 11, category BB) [data:model_grades.json#S&P.notch]",
    "scores come from agency-rated companies; an unrated company may differ",
]


class ModelLinesCitedTest(unittest.TestCase):
    def test_model_lines_pass_the_audit(self):
        out = render_review._model_lines({"model": {"lines": LINES}})
        self.assertTrue(all(("[model grade]" in x) or not any(c.isdigit() for c in x) for x in out), out)
        self.assertEqual(audit.check("\n".join(out), {}), [])

    def test_uncited_figure_elsewhere_still_fails(self):
        out = render_review._model_lines({"model": {"lines": LINES}})
        problems = audit.check("\n".join(out + ["Leverage was 4.2x at year end."]), {})
        self.assertTrue(problems)


if __name__ == "__main__":
    unittest.main()
