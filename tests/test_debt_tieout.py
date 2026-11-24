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
from fixtures._facts51 import f, row, base_debt_facts, base_kept


class DebtTieTest(unittest.TestCase):
    def _by_check(self, results, name):
        return [c for c in results if c["check"] == name]

    def test_debt_structures(self):
        cases = {
            "bonds_only": (
                {"2025": {"debt_current": f(0), "debt_noncurrent": f(1000, "millions")}},
                [row("total_debt", 1000, "millions"), row("maturity", 1000, "millions")],
                "pass",
            ),
            "revolver_only": (
                {"2025": {"debt_current": f(500, "millions"), "debt_noncurrent": f(0)}},
                [row("total_debt", 500, "millions"), row("maturity", 500, "millions")],
                "pass",
            ),
            "multi_tranche": (
                base_debt_facts(),
                base_kept(),
                "pass",
            ),
            "unit_mismatch": (
                {"2025": {"debt_current": f(100, "thousands"), "debt_noncurrent": f(900, "thousands")}},
                [row("total_debt", 1, "millions"), row("maturity", 1, "millions")],
                "pass",
            ),
            "lease_difference": (
                {"2025": {"debt_current": f(975, "millions")}},
                base_kept() + [row("lease", 20, "millions")],
                "variance",
            ),
        }
        for name, (facts, kept, expected) in cases.items():
            with self.subTest(name):
                results = checks51.debt_tie(facts, kept)
                self.assertEqual({c["check"] for c in results}, {"carrying", "maturity"})
                carrying = self._by_check(results, "carrying")[0]
                maturity = self._by_check(results, "maturity")[0]
                self.assertEqual(carrying["status"], expected, name)
                if expected == "variance":
                    self.assertEqual(carrying["variance"], Decimal("20000000"))
                    self.assertGreater(carrying["variance"], carrying["tol"])
                    self.assertEqual(maturity["status"], "pass")
                    self.assertEqual(maturity["variance"], Decimal(0))
                else:
                    self.assertEqual(carrying["variance"], Decimal(0), name)
                    self.assertEqual(maturity["status"], "pass", name)
                    self.assertEqual(maturity["variance"], Decimal(0), name)

    def test_debt_plus2_no_lease(self):
        kept = base_kept()
        kept[0] = row("total_debt", 1020, "millions")
        results = checks51.debt_tie(base_debt_facts(), kept)
        carrying = self._by_check(results, "carrying")[0]
        maturity = self._by_check(results, "maturity")[0]
        self.assertEqual(carrying["status"], "FAIL")
        self.assertEqual(carrying["variance"], Decimal("20000000"))
        self.assertGreater(carrying["variance"], carrying["tol"])
        self.assertEqual(maturity["status"], "FAIL")
        self.assertEqual(maturity["variance"], Decimal("-20000000"))
        self.assertLess(maturity["variance"], -maturity["tol"])


if __name__ == "__main__":
    unittest.main()
