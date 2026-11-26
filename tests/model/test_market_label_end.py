"""M7 market check fails closed; Moody's label end comes from the history files' publication date."""
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import numpy as np  # noqa: F401
except ImportError:
    raise unittest.SkipTest("model deps absent")

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT / "src"))

from crmodel import models, run_agency  # noqa: E402


class MarketCheckFailsClosedTest(unittest.TestCase):
    def test_missing_inputs_mean_not_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(run_agency._check_market_covariate(None, None, None, Path(tmp)))


class MoodysFileDateTest(unittest.TestCase):
    def test_earliest_publication_date_in_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("20241115 Corporate.csv", "20241201 Financial.csv", "SHA256SUMS.txt"):
                (root / name).write_text("x", encoding="utf-8")
            self.assertEqual(run_agency._moodys_file_date(root), "2024-11-15")

    def test_none_and_undated(self):
        self.assertEqual(run_agency._moodys_file_date(None), "")
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "history.csv").write_text("x", encoding="utf-8")
            self.assertEqual(run_agency._moodys_file_date(tmp), "")

    def test_fit_argv_passes_label_end(self):
        argv = run_agency.build_fit_argv(agency="moodys", panel_path="p.csv", out_dir="o",
                                         dev=True, label_end="2024-11-15")
        self.assertEqual(argv[argv.index("--label-end") + 1], "2024-11-15")


class NormalizeEmptyRowTest(unittest.TestCase):
    """A probability row with no mass on any seen notch must not become NaN (rehearsal crash, S&P)."""

    def test_zero_and_nan_rows_fall_back_to_uniform_over_seen(self):
        model = models.Model({}, [3, 5, 9])
        proba = np.zeros((3, models.N_NOTCHES))
        proba[0, 0] = 1.0          # all mass on an unseen notch
        proba[1, :] = np.nan       # non-finite scores
        proba[2, 4] = 2.0          # normal row
        out = model._normalize(proba)
        self.assertFalse(np.isnan(out).any())
        np.testing.assert_allclose(out.sum(axis=1), 1.0)
        for row in (0, 1):
            np.testing.assert_allclose(out[row, [2, 4, 8]], 1.0 / 3)
        self.assertEqual(out[2, 4], 1.0)


if __name__ == "__main__":
    unittest.main()
