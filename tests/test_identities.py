import sys
import unittest
from decimal import Decimal
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)
_TESTS = str(Path(__file__).resolve().parent)
if _TESTS not in sys.path:
    sys.path.insert(0, _TESTS)

import checks51
from _facts51 import kop_facts, nci_bridge_facts


class IdentityTest(unittest.TestCase):
    def _balance(self, facts, year="2025"):
        return [c for c in checks51.identities(facts)
                if c["check"] == "balance" and c["year"] == year]

    def test_kop_pass(self):
        checks = checks51.identities(kop_facts())
        balances = [c for c in checks if c["check"] == "balance"]
        self.assertTrue(balances)
        for c in balances:
            self.assertEqual(c["status"], "pass")
            self.assertEqual(c["residual"], Decimal(0))

    def test_planted_025(self):
        facts = kop_facts()
        facts["2025"]["total_assets"] = {"amount": Decimal("10025"), "unit": "millions"}
        check = self._balance(facts)[0]
        self.assertEqual(check["status"], "warn")
        self.assertEqual(check["residual"], Decimal("25000000"))

    def test_planted_10(self):
        facts = kop_facts()
        facts["2025"]["total_assets"] = {"amount": Decimal("11000"), "unit": "millions"}
        check = self._balance(facts)[0]
        self.assertEqual(check["status"], "warn")
        self.assertEqual(check["residual"], Decimal("1000000000"))

    def test_nci_bridge(self):
        check = self._balance(nci_bridge_facts())[0]
        self.assertEqual(check["status"], "pass")
        self.assertEqual(check["residual"], Decimal(0))

    def test_missing_disc_ops(self):
        facts = kop_facts()
        del facts["2025"]["disc_ops"]
        facts["2025"]["total_equity"] = {"amount": Decimal("3800"), "unit": "millions"}
        check = self._balance(facts)[0]
        self.assertNotEqual(check["status"], "pass")
        self.assertEqual(check["status"], "unverifiable")
        self.assertGreater(check["residual"], Decimal("10000000"))
        self.assertIn("unverifiable (discontinued operations not reported; residual 100000000)", check["text"])


if __name__ == "__main__":
    unittest.main()
