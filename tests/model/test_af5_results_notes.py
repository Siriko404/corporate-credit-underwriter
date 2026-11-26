"""A final AF5: the combined RESULTS-A.md of a set1 run states set1 inputs truly and carries both bar verdicts."""
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for p in (str(_ROOT / "src"), str(_ROOT / "skills" / "credit-review" / "tools"), str(_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from crmodel import run_agency  # noqa: E402
from tests.model import test_af_set1_bar_runtime as af1  # noqa: E402


class Set1ResultsNotesTest(unittest.TestCase):
    def test_set1_csv_run_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            af1._panel(t / "panel.csv")
            md = t / "RESULTS-A.md"
            rc = run_agency.main(["--agency", "sp", "--input-set", "set1", "--panel", str(t / "panel.csv"),
                                  "--out", str(t / "out"), "--lock-dir", str(t / "lock"), "--results-md", str(md)])
            self.assertEqual(rc, 0)
            text = md.read_text()
            self.assertNotIn("model run without market-return covariate", text)
            self.assertIn(run_agency.SET1_INPUTS_NOTE, text)
            self.assertIn("Fixed bar (bar.json sha256", text)
            self.assertIn("Fixed bar (bar_amended.json sha256", text)
            self.assertEqual(text.count("- calibration no worse than naive:"), 2)


if __name__ == "__main__":
    unittest.main()
