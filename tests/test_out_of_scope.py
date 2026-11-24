import sys
import unittest
from pathlib import Path

_TOOLS = str(Path(__file__).resolve().parents[1] / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import resolve


def _submissions(sic: str | None) -> dict:
    if sic is None:
        return {}
    return {"sic": sic}


class ScopeTest(unittest.TestCase):
    def test_out_of_scope_cases(self):
        for sic in ("6021", "6311", "4911"):
            with self.subTest(sic=sic):
                with self.assertRaises(resolve.Stop):
                    resolve.scope(_submissions(sic), {"USD"})
        with self.subTest(revenue_units="CAD"):
            with self.assertRaises(resolve.Stop):
                resolve.scope(_submissions("1234"), {"CAD"})
        with self.subTest(sic="missing"):
            with self.assertRaises(resolve.Stop):
                resolve.scope(_submissions(None), {"USD"})
        for sic in (4900, 4999, 6000, 6798, 6999):
            with self.subTest(sic=sic):
                with self.assertRaises(resolve.Stop):
                    resolve.scope(_submissions(str(sic)), {"USD"})
        for sic in (4899, 5000, 5999, 7000):
            with self.subTest(sic=sic):
                self.assertIsNone(resolve.scope(_submissions(str(sic)), {"USD"}))


if __name__ == "__main__":
    unittest.main()
