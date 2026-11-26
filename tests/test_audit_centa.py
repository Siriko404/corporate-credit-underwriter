"""G301 (Item 3 AUDIT-CENTA + baseline audit fix): multi-line risk prose collapses cleanly and unquoted figures still fail."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit  # noqa: E402
import render_review  # noqa: E402
from ledger import Ledger  # noqa: E402


class AuditCentaTest(unittest.TestCase):
    def test_multiline_risk_quote_renders_single_line_and_passes_audit(self):
        quote = (
            "On July 27, 2026, we entered into a Sale and Purchase Agreement to acquire approximately 80% "
            "of the outstanding shares for total consideration of up to €400 million, consisting of €340 million "
            "at closing and an earn-out of up to €60 million based on 2026 performance.\n"
            "Completion is expected in the second quarter of fiscal 2027."
        )
        row = {"id": "R8", "kind": "risk", "text": quote, "quote": quote}
        led = Ledger()
        rendered = "- " + render_review._verbatim_prose(led, row["text"], "[R8]", row)
        self.assertNotIn("\n", rendered)
        sources = {"kept": {"R8": row}, "ledger": led.entries}
        self.assertEqual(audit.check(rendered, sources), [])

    def test_control_unquoted_figure_in_multiline_risk_still_fails(self):
        quote = (
            "On July 27, 2026, we entered into an agreement for up to €400 million.\n"
            "Completion is expected in fiscal 2027."
        )
        row = {"id": "R8", "kind": "risk", "text": quote, "quote": quote}
        led = Ledger()
        rendered = "- " + render_review._verbatim_prose(led, row["text"], "[R8]", row)
        tampered = rendered.replace("€400", "€999")
        sources = {"kept": {"R8": row}, "ledger": led.entries}
        problems = audit.check(tampered, sources)
        self.assertTrue(problems, "tampered figure not in quote must fail audit")


if __name__ == "__main__":
    unittest.main()
