import sys
import unittest
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import resolve
from tests import _evidence


def _submissions(sic: str | None) -> dict:
    if sic is None:
        return {}
    return {"sic": sic}


_SCOPE_CASES = (
    ("6021", {"USD"}, "Out of scope: financial or utility SIC 6021"),
    ("6311", {"USD"}, "Out of scope: financial or utility SIC 6311"),
    ("4911", {"USD"}, "Out of scope: financial or utility SIC 4911"),
    (None, {"USD"}, "Out of scope: SIC code missing"),
    ("", {"USD"}, "Out of scope: SIC code missing"),
    ("invalid", {"USD"}, "Out of scope: SIC code missing"),
    ("1234", {"CAD"}, "Out of scope: revenue not reported in USD"),
    ("1234", set(), "Out of scope: no USD revenue facts"),
    ("4900", {"USD"}, "Out of scope: financial or utility SIC 4900"),
    ("4999", {"USD"}, "Out of scope: financial or utility SIC 4999"),
    ("6000", {"USD"}, "Out of scope: financial or utility SIC 6000"),
    ("6798", {"USD"}, "Out of scope: financial or utility SIC 6798"),
    ("6999", {"USD"}, "Out of scope: financial or utility SIC 6999"),
)


class ScopeTest(unittest.TestCase):
    def test_out_of_scope_cases(self):
        for sic, units, message in _SCOPE_CASES:
            with self.subTest(sic=sic, revenue_units=units):
                with self.assertRaises(resolve.Stop) as caught:
                    resolve.scope(_submissions(sic), units)
                self.assertEqual(str(caught.exception), message)
        for sic in (4899, 5000, 5999, 7000):
            with self.subTest(sic=sic):
                self.assertIsNone(resolve.scope(_submissions(str(sic)), {"USD"}))

    def test_scope_messages(self):
        messages = []
        for sic, units, message in _SCOPE_CASES:
            with self.subTest(sic=sic, revenue_units=units):
                with self.assertRaises(resolve.Stop) as caught:
                    resolve.scope(_submissions(sic), units)
                observed = str(caught.exception)
                self.assertEqual(observed, message)
                messages.append(observed)
        mixed_result = resolve.scope({"sic": "1234"}, {"USD", "EUR"})
        self.assertIsNone(mixed_result)
        in_scope = []
        for sic in (4899, 5000, 5999, 7000):
            with self.subTest(sic=sic):
                self.assertIsNone(resolve.scope(_submissions(str(sic)), {"USD"}))
                in_scope.append(sic)
        _evidence.write("oos01_excluded_sectors.json", {
            "messages": messages,
            "boundary_in_scope_sic": in_scope,
            "mixed_currency_in_scope": mixed_result is None,
        })


if __name__ == "__main__":
    unittest.main()
