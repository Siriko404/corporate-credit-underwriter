import unittest
from datetime import timedelta

from tests import _pipe

_TOOLS = str(_pipe._ROOT / "skills" / "credit-review" / "tools")
import sys
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import common
from tests import _evidence

CORE = ("review_KOP.md", "termsheet_KOP.md", "facts.json", "checked.json")


def _hashes(pipe):
    return {name: common.sha256(pipe.run / name) for name in CORE}


class DeterminismTest(unittest.TestCase):
    def setUp(self):
        later = _pipe.NOW + timedelta(days=3)
        self.p1 = _pipe.Pipeline(now=_pipe.NOW, as_of="2026-03-01")
        self.p2 = _pipe.Pipeline(now=later, as_of="2026-03-01")

    def tearDown(self):
        self.p1.close()
        self.p2.close()

    def test_determinism(self):
        code, out, err = self.p1.full()
        self.assertEqual(code, 0, (out, err))
        code, out, err = self.p2.full()
        self.assertEqual(code, 0, (out, err))
        hashes1, hashes2 = _hashes(self.p1), _hashes(self.p2)
        self.assertEqual(hashes1, hashes2)
        for name, path in ((n, self.p1.run / n) for n in CORE):
            self.assertNotIn(b"\r", path.read_bytes(), name)

        runs = self.p1.project / "credit-review" / "runs"
        archived = sorted(runs.iterdir())
        self.assertEqual(len(archived), 1)
        first_before = {p.relative_to(archived[0]).as_posix(): p.read_bytes() for p in archived[0].rglob("*") if p.is_file()}
        code, out, err = self.p1.do_finish()
        self.assertEqual(code, 0, (out, err))
        self.assertEqual(len(list(runs.iterdir())), 2)
        first_after = {p.relative_to(archived[0]).as_posix(): p.read_bytes() for p in archived[0].rglob("*") if p.is_file()}
        self.assertEqual(first_before, first_after)

        facts = self.p2.read_json("facts.json")
        for row in facts["rows"]:
            if row.get("id") == "X_revenue_2025":
                row["value"] = row["value"] + 1
        common.write_json(self.p2.run / "facts.json", facts)
        self.p2.refresh_manifest()
        code, out, err = self.p2.do_finish()
        self.assertEqual(code, 0, (out, err))
        self.assertNotEqual(_hashes(self.p1), _hashes(self.p2))
        _evidence.write("rep01_determinism.json", {
            "clone_1": hashes1, "clone_2": hashes2,
            "prior_archive_unchanged": first_before == first_after,
        })


if __name__ == "__main__":
    unittest.main()
