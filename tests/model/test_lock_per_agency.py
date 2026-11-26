"""L602: test years are read once per agency; a rebuilt panel (new sha256) does not reopen them."""
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src"))

from crmodel import lock as shared_lock  # noqa: E402


class LockPerAgencyTest(unittest.TestCase):
    def test_new_panel_hash_does_not_reopen_test_years(self):
        with tempfile.TemporaryDirectory() as tmp:
            shared_lock.record_test_read(tmp, {"agency": "S&P"}, agency="S&P", panel_sha256="a" * 64)
            with self.assertRaises(shared_lock.TestLockError):
                shared_lock.check_test_lock(tmp, agency="S&P", panel_sha256="b" * 64)
            with self.assertRaises(shared_lock.TestLockError):
                shared_lock.record_test_read(tmp, {"agency": "S&P"}, agency="S&P", panel_sha256="b" * 64)

    def test_other_agency_still_free(self):
        with tempfile.TemporaryDirectory() as tmp:
            shared_lock.record_test_read(tmp, {"agency": "S&P"}, agency="S&P", panel_sha256="a" * 64)
            shared_lock.check_test_lock(tmp, agency="Fitch", panel_sha256="a" * 64)
            shared_lock.check_test_lock(tmp, agency="Moody's", panel_sha256="b" * 64)


if __name__ == "__main__":
    unittest.main()
