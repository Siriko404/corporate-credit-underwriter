import sys
import unittest
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit

_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "audit"


def _default_md():
    return (_FIXTURES / "pricing_default.md").read_text(encoding="utf-8")


def _default_sources():
    return {
        "facts": {},
        "kept": {},
        "derived": {},
        "data": {},
        "ledger": [
            ("[desk assumption]", "0.45", Decimal("0.45"), "num", 2),
            ("[labelled example]", "50.0", Decimal("50.0"), "num", 1),
            ("[labelled example]", "0.02", Decimal("0.02"), "num", 2),
            ("[desk assumption]", "6.46%", Decimal("0.0646375"), "pct", 2),
        ],
        "labels": {
            "LGD": "[desk assumption]",
            "deposits": "[labelled example]",
            "PD": "[labelled example]",
            "rate": "[desk assumption]",
        },
    }


def _user_md():
    return (_FIXTURES / "pricing_user.md").read_text(encoding="utf-8")


def _user_sources():
    return {
        "facts": {},
        "kept": {},
        "derived": {},
        "data": {},
        "ledger": [
            ("[user input]", "0.40", Decimal("0.40"), "num", 2),
            ("[user input]", "75.0", Decimal("75.0"), "num", 1),
            ("[user input]", "7.00%", Decimal("0.07"), "pct", 2),
        ],
        "labels": {
            "LGD": "[user input]",
            "deposits": "[user input]",
            "rate": "[user input]",
        },
    }


class PricingCitationTest(unittest.TestCase):
    def test_pricing_citations_variants(self):
        self.assertEqual(audit.check(_default_md(), _default_sources()), [])
        self.assertEqual(audit.check(_user_md(), _user_sources()), [])

    def test_pricing_tamper(self):
        tampered = _default_md().replace("6.46%", "0.45%")
        self.assertEqual(
            audit.check(tampered, _default_sources()),
            ["value 0.45 does not match ledger for [desk assumption]"],
        )


if __name__ == "__main__":
    unittest.main()
