"""G102 (Item 2 AUDIT-MULTI): multi-source markers and cited 10%/maturity lines pass; bad source still fails."""
import sys
import unittest
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit  # noqa: E402
import render_termsheet  # noqa: E402
from ledger import Ledger  # noqa: E402


class AuditMultiTest(unittest.TestCase):
    def test_two_valid_sources_pass(self):
        led = Ledger()
        v1 = led.fig(Decimal("100.0"), 1, "[R1]", "num")
        led.fig(Decimal("100.0"), 1, "[R2]", "num")
        line = f"Commitment {v1} [R2]"
        sources = {
            "kept": {"R1": {"id": "R1", "a": 100}, "R2": {"id": "R2", "b": 100}},
            "ledger": led.entries,
        }
        self.assertEqual(audit.check(line, sources), [])

    def test_one_bad_source_in_multi_marker_fails(self):
        led = Ledger()
        v1 = led.fig(Decimal("100.0"), 1, "[R1]", "num")
        led.fig(Decimal("100.0"), 1, "[R2]", "num")
        line = f"Commitment {v1} [R2]"
        sources = {
            "kept": {"R1": {"id": "R1", "a": 100}, "R2": {"id": "R2", "b": 250}},
            "ledger": led.entries,
        }
        problems = audit.check(line, sources)
        self.assertTrue(any("does not match source for [R2]" in p for p in problems), problems)

    def test_cited_ten_percent_does_not_orphan_marker(self):
        led = Ledger()
        drawn = led.fig(Decimal("7710000.0"), 1, "[R11]", "num")
        rate = led.fig(Decimal("10"), 0, "[R11]", "num").replace(" [R11]", "% [R11]")
        line = f"| Notes | {drawn} | {rate} per annum |"
        sources = {
            "kept": {"R11": {"id": "R11", "drawn": 7710000.0, "rate_text": "10% per annum"}},
            "ledger": led.entries,
        }
        self.assertEqual(audit.check(line, sources), [])

    def test_numbered_facility_maturity_bullet_passes(self):
        led = Ledger()
        ctx = {
            "checked": {
                "kept": [{
                    "id": "R6", "kind": "facility",
                    "name": "2.800 percent Senior Unsecured Notes",
                    "maturity_date": "2031-03-01",
                }]
            }
        }
        lines = render_termsheet._maturity_bullets(ctx, led)
        sources = {"kept": {"R6": ctx["checked"]["kept"][0]}, "ledger": led.entries}
        self.assertEqual(audit.check("\n".join(lines), sources), [])


if __name__ == "__main__":
    unittest.main()
