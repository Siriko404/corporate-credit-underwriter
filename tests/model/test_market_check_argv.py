"""L604: run_agency's market check calls r1_market with the flags r1_market's own parser takes."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src"))

from crmodel import r1_market, run_agency  # noqa: E402


class MarketCheckArgvTest(unittest.TestCase):
    def test_real_parser_accepts_argv_and_rc_is_used(self):
        seen = {}

        def fake_run(args):
            seen.update(vars(args))
            return 3

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(r1_market, "_run", fake_run):
            ok = run_agency._check_market_covariate(
                Path("/d/dsf"), Path("/d/dsf.zip"), Path("/d/msi.parquet"), Path(tmp))
        self.assertFalse(ok)
        self.assertEqual(seen["dsf_dir"], "/d/dsf")
        self.assertEqual(seen["dsf_zip"], "/d/dsf.zip")
        self.assertEqual(seen["msi"], "/d/msi.parquet")


if __name__ == "__main__":
    unittest.main()
