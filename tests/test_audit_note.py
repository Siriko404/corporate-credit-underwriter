"""G103 (Item 3 AUDIT-NOTE): 'in breach at 0%' inside a downside table row passes; uncited 0% fails."""
import sys
import unittest
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit  # noqa: E402
from ledger import Ledger  # noqa: E402


class AuditNoteTest(unittest.TestCase):
    def test_in_breach_at_zero_percent_in_table_row_passes(self):
        led = Ledger()
        c1 = led.fig(Decimal("0.95"), 2, "[f:ds:cov:-10%]", "x")
        c2 = led.fig(Decimal("0.84"), 2, "[f:ds:cov:-20%]", "x")
        c3 = led.fig(Decimal("0.74"), 2, "[f:ds:cov:-30%]", "x")
        line = f"| cov | {c1} (breach) | {c2} (breach) | {c3} (breach) | in breach at 0% |"
        sources = {
            "derived": {
                "ds:cov:-10%": Decimal("0.95"),
                "ds:cov:-20%": Decimal("0.84"),
                "ds:cov:-30%": Decimal("0.74"),
            },
            "ledger": led.entries,
        }
        self.assertEqual(audit.check(line, sources), [])

    def test_standalone_uncited_zero_percent_still_fails(self):
        problems = audit.check("Interest rate was 0%.", {})
        self.assertEqual(problems, ["uncited number '0%'"])


if __name__ == "__main__":
    unittest.main()
