"""A final AF3 (Overseer Amendment 3, branch 3): the bar addendum. bar.json is untouched; bar_amended.json scores
criterion 4 by log loss and Brier only and reports ECE; the fit writes both verdicts."""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for p in (str(_ROOT / "src"), str(_ROOT / "skills" / "credit-review" / "tools"), str(_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from crmodel import gate, r2_fit  # noqa: E402
from tests.model import test_af_set1_bar_runtime as af1  # noqa: E402

RECORDED_SHA = "5880a704e7f1243a3aaa65d4d0700f7c7c570393c15facb12ac3349edbf750bd"
B = dict(af1.BarTest.B)
OP = dict(af1.BarTest.OP)
# Skilled model, better log loss and Brier than naive, but ECE above the naive's (the validation pattern).
S = dict(af1.BarTest.S, ece10=0.09)


class BarAddendumTest(unittest.TestCase):
    def test_recorded_bar_is_untouched(self):
        self.assertEqual(hashlib.sha256(gate.BAR_PATH.read_bytes()).hexdigest(), RECORDED_SHA)
        amended = json.loads(gate.BAR_AMENDED_PATH.read_text())
        self.assertEqual(amended["amends"]["sha256"], RECORDED_SHA)
        recorded = json.loads(gate.BAR_PATH.read_text())
        for key in ("beat_comparators", "rank_ordering", "notch_accuracy"):
            self.assertEqual(amended["criteria"][key], recorded["criteria"][key])

    def test_ece_scored_as_recorded_but_only_reported_as_amended(self):
        rec = gate.evaluate_bar("S&P", S, B, OP, chosen_name="random_forest")
        am = gate.evaluate_bar("S&P", S, B, OP, chosen_name="random_forest", bar_path=gate.BAR_AMENDED_PATH)
        self.assertFalse(rec["criteria"]["calibration"]["pass"])
        self.assertTrue(am["criteria"]["calibration"]["pass"], am)
        self.assertEqual(am["criteria"]["calibration"]["ece10_reported"],
                         {"chosen": 0.09, "naive": B["ece10"], "ordered_probit": OP["ece10"]})

    def test_amended_still_fails_on_worse_brier_or_log_loss(self):
        for key, value in (("brier7", 0.71), ("log_loss7", 1.6)):
            bad = dict(S, **{key: value})
            am = gate.evaluate_bar("S&P", bad, B, OP, chosen_name="random_forest", bar_path=gate.BAR_AMENDED_PATH)
            self.assertFalse(am["criteria"]["calibration"]["pass"], key)
            self.assertFalse(am["passed"], key)

    def test_addendum_must_amend_the_recorded_bar(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "bar_amended.json"
            data = json.loads(gate.BAR_AMENDED_PATH.read_text())
            data["amends"]["sha256"] = "0" * 64
            fake.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                gate.evaluate_bar("S&P", S, B, OP, chosen_name="random_forest", bar_path=fake)


class FitWritesBothVerdictsTest(unittest.TestCase):
    def test_fit_writes_recorded_and_amended(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            af1._panel(t / "panel.csv")
            out = t / "fit"
            rc = r2_fit.main(["--panel", str(t / "panel.csv"), "--agency", "sp", "--out", str(out),
                              "--input-set", "set1", "--lock-dir", str(t / "lock")])
            self.assertEqual(rc, 0)
            rec = json.loads((out / "bar_result.json").read_text())
            am = json.loads((out / "bar_result_amended.json").read_text())
            self.assertEqual(rec["bar_sha256"], RECORDED_SHA)
            self.assertEqual(am["bar_version"], "2.1")
            md = (out / "RESULTS-A.md").read_text()
            self.assertIn("Fixed bar (bar.json sha256 " + RECORDED_SHA, md)
            self.assertIn("Fixed bar (bar_amended.json sha256", md)
            self.assertIn("ten-bin calibration error (reported, not scored)", md)


if __name__ == "__main__":
    unittest.main()
