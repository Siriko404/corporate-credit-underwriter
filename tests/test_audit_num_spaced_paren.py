"""L405: a parenthesised figure with inner spaces keeps its parentheses (a negative), as on the base."""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit  # noqa: E402


def _shown(text):
    return [(m.group("open") or "") + (m.group("sign") or "") + m.group("num") + (m.group("close") or "")
            for m in audit._NUM.finditer(text)]


class AuditNumSpacedParenTest(unittest.TestCase):
    def test_spaced_parentheses_keep_open(self):
        self.assertEqual(_shown("( 5.75 )"), ["(5.75)"])
        self.assertEqual(_shown("net ( 12.0 ) million"), ["(12.0)"])

    def test_hyphenated_identifier_still_unsigned(self):
        self.assertEqual(_shown("Class A-2"), ["2"])
        self.assertEqual(_shown("-5.75"), ["-5.75"])


if __name__ == "__main__":
    unittest.main()
