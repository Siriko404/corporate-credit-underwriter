"""L201: a covenant with a level but no reported value is never shown as a breach."""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import render_review  # noqa: E402
import verdict  # noqa: E402
from ledger import Ledger  # noqa: E402


def _row(row_id, name, level, reported, reason=None):
    return {
        "id": row_id, "kind": "covenant", "passage_id": "P1", "quote": "placeholder quote",
        "name": name, "type": "maximum", "basis": "earnings", "level": level,
        "reported": reported, "unit": "ratio", "period_end": None, "facility": None,
        "springing": False, "trigger": None, "trigger_met": None,
        "not_reported_reason": reason, "filing": "latest",
    }


def _status(lines, name):
    for line in lines:
        if line.startswith(f"| {name}"):
            return line.rstrip(" |").rsplit("|", 1)[1].strip()
    raise AssertionError(f"no covenant row for {name}: {lines}")


class CovenantStatusUnreportedTest(unittest.TestCase):
    def _lines(self, rows):
        ctx = {"checked": {"kept": rows}, "verdict": verdict.decide(rows)}
        return render_review._covenant_rows(ctx, Ledger())

    def test_unreported_without_reason_is_not_a_breach(self):
        lines = self._lines([_row("R1", "Placeholder leverage", 4.0, None)])
        status = _status(lines, "Placeholder leverage")
        self.assertNotIn("breach", status)
        self.assertTrue(status.startswith("not computed"), status)

    def test_unreported_with_reason_shows_reason(self):
        lines = self._lines([_row("R2", "Placeholder coverage", 3.0, None, "not reported in filing")])
        self.assertEqual(_status(lines, "Placeholder coverage").split(" [")[0], "not reported in filing")

    def test_real_breach_still_shows_breach(self):
        lines = self._lines([_row("R3", "Placeholder total", 4.0, 5.0)])
        self.assertTrue(_status(lines, "Placeholder total").startswith("not met (breach)"))

    def test_met_still_shows_met(self):
        lines = self._lines([_row("R4", "Placeholder senior", 4.0, 3.0)])
        self.assertTrue(_status(lines, "Placeholder senior").startswith("met"))


if __name__ == "__main__":
    unittest.main()
