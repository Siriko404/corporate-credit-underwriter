"""A801: Covenant scope alignment across SKILL.md and cross_read_prompt, plus cross_compare normalization and controls."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.acceptance import skill_test  # noqa: E402

SKILL_MD = _ROOT / "skills" / "credit-review" / "SKILL.md"


class A801CovenantScopeAlignmentTest(unittest.TestCase):
    def test_skill_md_and_cross_prompt_share_covenant_boundary(self):
        skill_text = SKILL_MD.read_text(encoding="utf-8")
        cross_text = skill_test.cross_read_prompt("SYNTH")

        # Both texts share the exact INCLUDE/EXCLUDE boundary elements
        for phrase in (
            "INCLUDE:",
            "EXCLUDE:",
            "current/latest",
            "repaid/terminated",
            "pricing-grid/margin step-downs",
            "negative-covenant baskets",
            "collateral/LC/endowment/royalty pledges",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, skill_text)
                self.assertIn(phrase, cross_text)

        # Dedicated covenant-only sweep in SKILL.md READ step
        self.assertIn("dedicated covenant-only sweep", skill_text)
        # Caveman-ultra length cap and no causal arrows
        self.assertLess(len(skill_text), 6200)
        self.assertNotIn("→", skill_text)
        self.assertNotIn("→", cross_text)

    def test_cross_compare_normalizes_consolidated_spacing_and_test_suffix(self):
        kept = [
            {"kind": "covenant", "name": "Consolidated Total Leverage Ratio", "level": 3.5, "filing": "latest"},
            {"kind": "covenant", "name": "Funded Debt / EBITDA", "level": 4.0, "filing": "latest"},
            {"kind": "covenant", "name": "Interest Coverage Ratio Test", "level": 2.5, "filing": "latest"},
        ]
        cross = [
            {"kind": "covenant", "name": "Total Leverage Ratio", "level": 3.50, "filing": "latest"},
            {"kind": "covenant", "name": "Funded Debt/EBITDA", "level": 4, "filing": "latest"},
            {"kind": "covenant", "name": "Interest Coverage Ratio", "level": 2.50, "filing": "latest"},
        ]
        res = skill_test.cross_compare(kept, cross)
        self.assertTrue(res["pass"], res)
        self.assertEqual(res["missing"], [])
        self.assertEqual(res["extra"], [])

    def test_cross_compare_controls_still_fail_on_real_mismatches(self):
        # Different level still fails
        res_lvl = skill_test.cross_compare(
            [{"kind": "covenant", "name": "Consolidated Total Leverage Ratio", "level": 3.5, "filing": "latest"}],
            [{"kind": "covenant", "name": "Total Leverage Ratio", "level": 4.0, "filing": "latest"}],
        )
        self.assertFalse(res_lvl["pass"])

        # Extra covenant in cross still fails
        res_extra = skill_test.cross_compare(
            [{"kind": "covenant", "name": "Total Leverage Ratio", "level": 3.5, "filing": "latest"}],
            [
                {"kind": "covenant", "name": "Total Leverage Ratio", "level": 3.5, "filing": "latest"},
                {"kind": "covenant", "name": "Minimum Liquidity", "level": 50.0, "filing": "latest"},
            ],
        )
        self.assertFalse(res_extra["pass"])
        self.assertEqual(len(res_extra["extra"]), 1)

        # Distinct covenants with same level in same quote still fail
        q = "Maintain a minimum fixed charge coverage ratio of 1.25x and minimum interest coverage ratio of 1.25x."
        res_distinct = skill_test.cross_compare(
            [{"kind": "covenant", "name": "Fixed Charge Coverage Ratio", "type": "minimum", "level": 1.25, "filing": "latest", "quote": q}],
            [{"kind": "covenant", "name": "Interest Coverage Ratio", "type": "minimum", "level": 1.25, "filing": "latest", "quote": q}],
        )
        self.assertFalse(res_distinct["pass"])


if __name__ == "__main__":
    unittest.main()
