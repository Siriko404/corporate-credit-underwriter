"""G405 (Item 10a DPZ & TSLA): hyphen immediately after [R#] in cited_text is a separator, not a negative sign."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit  # noqa: E402
from ledger import Ledger, cited_text  # noqa: E402


class AuditHyphenMarkerTest(unittest.TestCase):
    def test_series_hyphen_amendment_passes_audit(self):
        quote = (
            "In connection with the issuance of the 2025 Variable Funding Notes, "
            "our previous $200.0 million Series 2021-1 and $120.0 million Series 2022-1 "
            "variable funding note facilities were canceled."
        )
        row = {"id": "R14", "kind": "amendment", "date": "2025-09-05", "change": quote, "quote": quote}
        led = Ledger()
        line = f"- 2025-09-05: {cited_text(led, quote, '[R14]')}"
        sources = {"kept": {"R14": row}, "ledger": led.entries}
        self.assertEqual(audit.check(line, sources), [])

    def test_rate_range_cited_text_passes_audit(self):
        quote = "Contractual Interest Rates: 4.70-5.75%"
        row = {"id": "R2", "kind": "facility", "name": "Other", "rate_text": "4.70-5.75%", "quote": quote}
        led = Ledger()
        line = f"| Other | {cited_text(led, '4.70-5.75%', '[R2]')} |"
        sources = {"kept": {"R2": row}, "ledger": led.entries}
        self.assertEqual(audit.check(line, sources), [])

    def test_planted_uncited_or_wrong_figure_still_fails(self):
        quote = "Series 2021-1 facility canceled."
        row = {"id": "R14", "kind": "amendment", "change": quote, "quote": quote}
        led = Ledger()
        line = f"- 2025-09-05: {cited_text(led, quote, '[R14]')}"
        sources = {"kept": {"R14": row}, "ledger": led.entries}
        # Planted wrong figure after hyphen must fail
        tampered = line.replace("-1 [R14]", "-999 [R14]")
        self.assertTrue(audit.check(tampered, sources))
        # Uncited figure after hyphen must fail
        uncited = line.replace("-1 [R14]", "-1")
        self.assertTrue(audit.check(uncited, sources))

    def test_genuine_negative_number_with_space_still_checked_as_negative(self):
        row = {"id": "R1", "kind": "covenant", "quote": "EBITDA was 100 and net loss was -50."}
        led = Ledger()
        # Ledger records +50, but line prints -50 after a space -> must fail
        s1 = led.fig(100, 0, "[R1]", "num")
        s2 = led.fig(50, 0, "[R1]", "num")
        line = f"- metric {s1} -{s2}"
        sources = {"kept": {"R1": row}, "ledger": led.entries}
        self.assertTrue(audit.check(line, sources))


if __name__ == "__main__":
    unittest.main()
