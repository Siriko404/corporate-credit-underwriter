import sys
import unittest
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit
import downside
import render_review
import render_termsheet
import verdict
from ledger import Ledger
from tests._ctx import make_ctx, make_sources

_REVIEW_SECTIONS = [
    "## Header & Warnings",
    "## 1. Recommendation",
    "## 2. Facility & Debt Checks",
    "## 3. Covenants & Downside",
    "## 4. Financial Statements",
    "## 5. Ratios",
    "## 6. Ratings & Model Grades",
    "## 7. Loan Pricing & Whole-Client Return",
    "## 8. Policy Check",
    "## 9. Key Risks",
    "## Appendix A Sources",
    "## Appendix B Event Phrases Searched",
    "## Appendix C Limits",
]
_TERM_SECTIONS = [
    "## 1. Parties",
    "## 2. Facilities",
    "## 3. Maturity",
    "## 4. Pricing Changes in Latest Amendment",
    "## 5. Financial Covenants",
    "## 6. Conditions at Renewal",
    "## 7. Reporting and Review",
    "## Appendix A Sources",
]
_NO_RATING = "Agency ratings stated in the 10-K: no agency rating stated in the 10-K"


def _render(ctx, module):
    return module.render(ctx, Ledger())


def _section(text, heading):
    return text.split(heading, 1)[1].split("\n## ", 1)[0]


def _render_with_sources(ctx, module):
    led = Ledger()
    rendered = module.render(ctx, led)
    return rendered, make_sources(ctx, led, rendered)


class RenderTest(unittest.TestCase):
    def test_sections_present(self):
        ctx = make_ctx()
        review = _render(ctx, render_review)
        term = _render(ctx, render_termsheet)
        self.assertEqual([line for line in review.splitlines() if line.startswith("## ")], _REVIEW_SECTIONS)
        self.assertEqual([line for line in term.splitlines() if line.startswith("## ")], _TERM_SECTIONS)
        self.assertEqual(
            review.splitlines()[0],
            "# Example Industrial Co — annual credit review (10-K filed 2026-03-01; as of 2026-03-15)",
        )

    def test_no_rating_literal(self):
        ctx = make_ctx()
        ctx["checked"]["kept"] = [row for row in ctx["checked"]["kept"] if row["kind"] != "rating"]
        review = _render(ctx, render_review)
        self.assertIn(_NO_RATING, _section(review, "## 6. Ratings & Model Grades"))

    def test_rated_lists_rows(self):
        review = _render(make_ctx(), render_review)
        section = _section(review, "## 6. Ratings & Model Grades")
        self.assertIn("- S&P: BB+ (issuer credit rating, 2026-01-15) [R6]", section)
        self.assertNotIn(_NO_RATING, section)

    def test_warnings(self):
        cases = (
            ("2025-10-15", "2025-07-07", False, "met"),
            ("2025-10-31", "2025-07-23", True, "not met (10-K older than 15 months)"),
        )
        for as_of, filed, old, policy_status in cases:
            with self.subTest(as_of=as_of):
                ctx = make_ctx()
                ctx["facts"]["fy_end"] = "2024-06-30"
                ctx["args"]["as_of"] = as_of
                ctx["meta"]["latest_filed"] = filed
                review, sources = _render_with_sources(ctx, render_review)
                header = _section(review, "## Header & Warnings")
                self.assertEqual("10-K older than 15 months" in header, old)
                self.assertIn("later 10-Q and 8-K filings were not read", header)
                self.assertIn(
                    f"| Current statements | {policy_status} |",
                    review.splitlines(),
                )
                self.assertEqual(audit.check(review, sources), [])

    def test_termsheet_not_stated(self):
        ctx = make_ctx()
        ctx["checked"]["kept"] = [row for row in ctx["checked"]["kept"] if row["kind"] != "facility"]
        term = _render(ctx, render_termsheet)
        self.assertIn("not stated in filing", _section(term, "## 2. Facilities"))

    def test_adjusted_ebitda_flag(self):
        for value, flagged in ((130.0, True), (115.0, False)):
            with self.subTest(value=value):
                ctx = make_ctx()
                next(row for row in ctx["checked"]["kept"] if row["kind"] == "adjusted_ebitda")["value"] = value
                review = _render(ctx, render_review)
                self.assertEqual(
                    "adjusted EBITDA differs from GAAP EBITDA by >20%" in review,
                    flagged,
                )

    def test_adjusted_ebitda_nonpositive_gaap(self):
        ctx = make_ctx()
        ctx["ratios"]["ebitda"][2025] = Decimal(-100000000)
        review = _render(ctx, render_review)
        self.assertIn("adjusted EBITDA not compared (GAAP EBITDA not positive)", review)

    def test_every_figure_marked(self):
        ctx = make_ctx()
        for module in (render_review, render_termsheet):
            with self.subTest(module=module.__name__):
                rendered, sources = _render_with_sources(ctx, module)
                self.assertEqual(audit.check(rendered, sources), [])

    def test_non_calendar_fiscal_year_periods(self):
        ctx = make_ctx()
        ctx["facts"]["fy_end"] = "2025-06-30"
        for row in ctx["facts"]["rows"]:
            row["period_end"] = row["period_end"].replace("-12-31", "-06-30")
        review = _render(ctx, render_review)
        self.assertIn("1,000.0 [x:X_revenue_2025:2025-06-30]", review)
        self.assertIn("950.0 [x:X_revenue_2024:2024-06-30]", review)
        self.assertIn("900.0 [x:X_revenue_2023:2023-06-30]", review)

    def test_model_lines_copied(self):
        ctx = make_ctx()
        lines = [
            "Model grades: not available on this device",
            "scores come from agency-rated companies; an unrated company may differ",
        ]
        ctx["model"]["lines"] = lines
        section = _section(_render(ctx, render_review), "## 6. Ratings & Model Grades")
        for line in lines:
            self.assertIn(line, section.splitlines())

    def test_recommendation_and_table_headers(self):
        review = _render(make_ctx(), render_review)
        section = _section(review, "## 1. Recommendation")
        self.assertIn("verdict: renew (rule line 5)", section.splitlines())
        self.assertIn("binding covenant: interest coverage (headroom 20.00%) [f:hr:interest coverage]", section.splitlines())
        self.assertIn("| Covenant | Facility | Type | Level | Reported | Headroom | Status |", review)
        self.assertIn("| Covenant | -10% | -20% | -30% | Note |", review)
        self.assertIn(
            "| Facility | Commitment | Drawn | Availability | Letters of Credit | Rate | Maturity |",
            review,
        )
        self.assertIn("| Check | Status | Variance | Tolerance |", review)
        self.assertIn("| Line | FY2025 | FY2024 | FY2023 |", review)
        self.assertIn("| Ratio | FY2025 | FY2024 | FY2023 |", review)
        self.assertIn("| Item | Status |", review)
        self.assertIn("| Marker | Source |", review)

    def test_pricing_lines_and_precision(self):
        section = _section(_render(make_ctx(), render_review), "## 7. Loan Pricing & Whole-Client Return")
        expected = [
            "- amount: 500.0 millions [R1]",
            "- term_years: 5 [desk assumption]",
            "- grade: BB+ [R6]",
            "- PD: 2.00% [data:pd_table.json#categories.BB]",
            "- LGD: 45.00% [desk assumption]",
            "- risk_weight: 100% [data:risk_weights.json#weights.BB]",
            "- capital_ratio: 10.50% [desk assumption]",
            "- ROE_target: 12.00% [desk assumption]",
            "- operating_cost: 0.50% [desk assumption]",
            "- deposit_margin: 1.50% [desk assumption]",
            "- funding_cost: 4.25% [desk assumption]",
            "- deposits: 50.0 [labelled example]",
            "- fees: 0.4 [labelled example]",
            "- expected_loss: 0.90% [f:el]",
            "- capital_charge: 0.81% [f:cc]",
            "- rate_floor: 5.15% [f:rate_floor]",
            "- required_rate: 6.46% [f:req_rate]",
            "- roe_at_current: 7.6% [f:roe_curr]",
            "- wc_income: 2.9 [f:wc_inc]",
            "- wc_required_rate: 6.23% [f:wc_req_rate]",
            "- wc_roe: 9.8% [f:wc_roe]",
        ]
        for line in expected:
            self.assertIn(line, section.splitlines())
        positions = [section.splitlines().index(line) for line in expected]
        self.assertEqual(positions, sorted(positions))

    def test_policy_check_has_eight_items_and_next_review(self):
        section = _section(_render(make_ctx(), render_review), "## 8. Policy Check")
        rows = [
            line for line in section.splitlines()
            if line.startswith("| ")
            and line not in ("| Item | Status |", "| --- | --- |")
        ]
        self.assertEqual(len(rows), 8)
        self.assertIn("| Repayment capacity over 3 years | met |", rows[2])
        self.assertIn("2027-03-15", rows[-1])
        self.assertTrue(rows[-1].endswith("| met |"))

    def test_policy_special_statuses(self):
        ctx = make_ctx()
        ctx["checked"]["kept"] = [row for row in ctx["checked"]["kept"] if row["kind"] != "covenant"]
        ctx["verdict"] = verdict.decide(ctx["checked"]["kept"])
        ctx["downside"] = downside.table(ctx["checked"]["kept"], ctx["ratios"])
        review, sources = _render_with_sources(ctx, render_review)
        section = _section(review, "## 8. Policy Check")
        self.assertIn("no covenants stated", section)
        self.assertIn("computed ratios only (no limit to compare)", section)
        self.assertEqual(audit.check(review, sources), [])

        ctx = make_ctx()
        ctx["ratios"]["ebit_to_interest"][2023] = None
        review, sources = _render_with_sources(ctx, render_review)
        section = _section(review, "## 8. Policy Check")
        self.assertIn(
            "partial (2 [f:policy_years] of 3 [f:policy_window] years)",
            section,
        )
        self.assertEqual(audit.check(review, sources), [])

    def test_limits_phrases_risks_and_sources(self):
        ctx = make_ctx()
        review = _render(ctx, render_review)
        self.assertIn("- Refinancing conditions may tighten. [R7]", _section(review, "## 9. Key Risks"))
        for limit in ctx["limits"]:
            self.assertIn(f"- {limit}", _section(review, "## Appendix C Limits"))
        phrases = _section(review, "## Appendix B Event Phrases Searched")
        self.assertIn("- substantial doubt", phrases)
        self.assertIn("- payment default", phrases)
        sources = _section(review, "## Appendix A Sources")
        self.assertIn("| [R1] | checked.json; kept facility row |", sources)
        self.assertIn("| [f:req_rate] |", sources)

    def test_termsheet_sections_use_bullets(self):
        term = _render(make_ctx(), render_termsheet)
        facilities = _section(term, "## 2. Facilities")
        content = [line for line in facilities.splitlines() if line.strip() and not line.startswith("##")]
        self.assertTrue(content)
        self.assertTrue(all(line.startswith("- ") for line in content))
        self.assertIn("FY2029", _section(term, "## 3. Maturity"))
        self.assertIn("2027-03-15", _section(term, "## 7. Reporting and Review"))


if __name__ == "__main__":
    unittest.main()
