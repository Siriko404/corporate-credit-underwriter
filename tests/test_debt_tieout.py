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
from fixtures._facts51 import f, base_debt_facts, kop_facts


def debt_total(total_debt, unit="millions", **values):
    row = {
        "kind": "debt_total",
        "total_debt": Decimal(str(total_debt)),
        "principal_total": None,
        "current_portion": None,
        "issuance_costs": None,
        "discount": None,
        "unit": unit,
    }
    for key, value in values.items():
        row[key] = None if value is None else Decimal(str(value))
    return row


def maturity(amount, unit="millions"):
    return {
        "kind": "maturity",
        "year": 2027,
        "amount": Decimal(str(amount)),
        "unit": unit,
    }


def facility(commitment, unit="millions"):
    return {
        "kind": "facility",
        "name": "facility",
        "commitment": Decimal(str(commitment)),
        "drawn": None,
        "rate_text": None,
        "maturity_date": None,
        "letters_of_credit": None,
        "availability": None,
        "unit": unit,
    }


class DebtTieTest(unittest.TestCase):
    def _by_check(self, results, name):
        return [c for c in results if c["check"] == name]

    def _entry(self, results, name):
        entries = self._by_check(results, name)
        self.assertEqual(len(entries), 1)
        return entries[0]

    def test_kop_debt_tie(self):
        facts = kop_facts()
        facts["2025"]["debt_noncurrent"] = f("919.2", "millions")
        kept = [debt_total("928.3", issuance_costs="9.1", discount=None)]
        carrying = self._entry(checks51.debt_tie(facts, kept), "carrying")
        self.assertEqual(carrying["status"], "pass")
        self.assertEqual(carrying["variance"], Decimal(0))
        self.assertEqual(carrying["tol"], Decimal("9192000"))

    def test_maturity_fail_no_lease(self):
        kept = [
            debt_total(1000, principal_total=1000, issuance_costs=5),
            maturity(510),
            maturity(510),
        ]
        results = checks51.debt_tie(base_debt_facts(), kept)
        self.assertEqual(self._entry(results, "carrying")["status"], "pass")
        maturity_check = self._entry(results, "maturity")
        self.assertEqual(maturity_check["status"], "FAIL")
        self.assertEqual(maturity_check["variance"], Decimal("20000000"))

    def test_filing_unit_rule(self):
        cases = [
            (
                "debt_total",
                {"2025": {"debt_current": f(100)}},
                [debt_total("0.1", unit="thousands")],
                "carrying",
                Decimal(1000),
            ),
            (
                "largest_facility",
                {"2025": {"total_debt": f(100)}},
                [facility(100, "thousands"), facility(500, "millions"), maturity(100, "USD")],
                "maturity",
                Decimal(1000000),
            ),
            (
                "default",
                {"2025": {"total_debt": f(100)}},
                [maturity(100, "USD")],
                "maturity",
                Decimal(1000),
            ),
        ]
        for name, facts, kept, check, expected in cases:
            with self.subTest(name):
                entry = self._entry(checks51.debt_tie(facts, kept), check)
                self.assertEqual(entry["status"], "pass")
                self.assertEqual(entry["tol"], expected)

    def test_no_debt_total_row(self):
        results = checks51.debt_tie(base_debt_facts(), [])
        self.assertEqual(self._entry(results, "carrying"), {
            "check": "carrying",
            "status": "not computed",
            "text": "not computed (no debt total row)",
        })

    def test_no_maturity_rows(self):
        kept = [debt_total(1000, issuance_costs=5)]
        results = checks51.debt_tie(base_debt_facts(), kept)
        self.assertEqual(self._entry(results, "maturity"), {
            "check": "maturity",
            "status": "not computed",
            "text": "not computed (no maturity rows)",
        })

    def test_bonds_only_no_current(self):
        facts = {"2025": {"debt_noncurrent": f(1000, "millions")}}
        kept = [debt_total(1000), maturity(1000)]
        results = checks51.debt_tie(facts, kept)
        for name in ("carrying", "maturity"):
            with self.subTest(name):
                entry = self._entry(results, name)
                self.assertEqual(entry["status"], "pass")
                self.assertEqual(entry["variance"], Decimal(0))

    def test_no_bs_debt(self):
        kept = [debt_total(1000), maturity(1000)]
        results = checks51.debt_tie({"2025": {}}, kept)
        self.assertEqual(self._entry(results, "carrying"), {
            "check": "carrying",
            "status": "not computed",
            "text": "not computed (no balance-sheet debt)",
        })

    def test_largest_debt_total_row(self):
        kept = [
            debt_total(800),
            debt_total(1000, issuance_costs=5),
            maturity(1000),
        ]
        results = checks51.debt_tie(base_debt_facts(), kept)
        for name in ("carrying", "maturity"):
            with self.subTest(name):
                entry = self._entry(results, name)
                self.assertEqual(entry["status"], "pass")
                self.assertEqual(entry["variance"], Decimal(0))

    def test_lease_from_xbrl(self):
        cases = [
            ("disclosed", f(20, "millions"), "variance"),
            ("zero", f(0, "millions"), "FAIL"),
            ("absent", None, "FAIL"),
        ]
        for name, lease, expected in cases:
            with self.subTest(name):
                facts = base_debt_facts()
                if lease is not None:
                    facts["2025"]["lease_or_other_debt"] = lease
                kept = [debt_total(1020, issuance_costs=5)]
                carrying = self._entry(checks51.debt_tie(facts, kept), "carrying")
                self.assertEqual(carrying["status"], expected)
                self.assertEqual(carrying["variance"], Decimal("20000000"))

    def test_debt_structures(self):
        cases = {
            "bonds_only": (
                {"2025": {"debt_current": f(0), "debt_noncurrent": f(1000, "millions")}},
                [debt_total(1000), maturity(1000)],
                "pass",
            ),
            "revolver_only": (
                {"2025": {"debt_current": f(500, "millions"), "debt_noncurrent": f(0)}},
                [debt_total(500), maturity(500)],
                "pass",
            ),
            "multi_tranche": (
                base_debt_facts(),
                [debt_total(1000, issuance_costs=5), maturity(400), maturity(600)],
                "pass",
            ),
            "unit_mismatch": (
                {"2025": {"debt_current": f(100, "thousands"), "debt_noncurrent": f(900, "thousands")}},
                [debt_total(1, "millions"), maturity(1, "millions")],
                "pass",
            ),
            "lease_difference": (
                {"2025": {"debt_current": f(975, "millions"),
                          "lease_or_other_debt": f(20, "millions")}},
                [debt_total(1000, issuance_costs=5), maturity(400), maturity(600)],
                "variance",
            ),
        }
        for name, (facts, kept, expected) in cases.items():
            with self.subTest(name):
                results = checks51.debt_tie(facts, kept)
                self.assertEqual({c["check"] for c in results}, {"carrying", "maturity"})
                carrying = self._entry(results, "carrying")
                maturity_check = self._entry(results, "maturity")
                self.assertEqual(carrying["status"], expected, name)
                if expected == "variance":
                    self.assertEqual(carrying["variance"], Decimal("20000000"))
                    self.assertGreater(carrying["variance"], carrying["tol"])
                    self.assertEqual(maturity_check["status"], "pass")
                    self.assertEqual(maturity_check["variance"], Decimal(0))
                else:
                    self.assertEqual(carrying["variance"], Decimal(0), name)
                    self.assertEqual(maturity_check["status"], "pass", name)
                    self.assertEqual(maturity_check["variance"], Decimal(0), name)

    def test_debt_plus2_no_lease(self):
        kept = [debt_total(1020, issuance_costs=5), maturity(400), maturity(600)]
        results = checks51.debt_tie(base_debt_facts(), kept)
        carrying = self._entry(results, "carrying")
        maturity_check = self._entry(results, "maturity")
        self.assertEqual(carrying["status"], "FAIL")
        self.assertEqual(carrying["variance"], Decimal("20000000"))
        self.assertGreater(carrying["variance"], carrying["tol"])
        self.assertEqual(maturity_check["status"], "FAIL")
        self.assertEqual(maturity_check["variance"], Decimal("-20000000"))
        self.assertLess(maturity_check["variance"], -maturity_check["tol"])


if __name__ == "__main__":
    unittest.main()
