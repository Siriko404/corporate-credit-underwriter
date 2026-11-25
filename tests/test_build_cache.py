"""Offline unit tests for scripts/build_cache.py; the SEC fetch is faked."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(_ROOT), str(_ROOT / "scripts"),
               str(_ROOT / "skills" / "credit-review" / "tools")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import build_cache
import common
import fetch
import sec

CONTACT = "Ada Lovelace ada.lovelace@analytics.test"
NOW = datetime(2026, 3, 1, 12, 0, 0, tzinfo=timezone.utc)
LATEST = "0000000000-26-000001"
PRIOR = "0000000000-25-000001"


class _FakeFetch:
    """Stands in for fetch.main: builds a run folder exactly as online FETCH does."""

    def __init__(self, forbidden=False):
        self.calls = []
        self.forbidden = forbidden

    def __call__(self, argv, project, env, now, client_factory=None):
        self.calls.append((list(argv), dict(env), now, client_factory))
        if self.forbidden:
            client_factory.forbidden = True
            return 1
        run = common.run_dir(Path(project))
        src = run / "src"
        src.mkdir(parents=True)
        (src / "submissions.json").write_bytes(b'{"sic": "3531", "filings": {}}')
        (src / "companyfacts.json").write_bytes(b'{"facts": {}}')
        (src / (LATEST + ".htm")).write_bytes(b"<html>latest</html>")
        (src / (PRIOR + ".htm")).write_bytes(b"<html>prior</html>")
        common.write_json(run / "meta.json", {
            "ticker": "ACM", "cik": 111, "name": "Acme Industrial Inc.",
            "sic": "3531", "as_of": "2026-03-01", "offline": False,
            "latest_accn": LATEST, "latest_filed": "2026-02-20",
            "latest_fy_end": "2025-12-31", "prior_accn": PRIOR,
            "prior_filed": "2025-02-20", "amendments_10ka": [],
            "made_utc": "2026-03-01T12:00:00Z", "statement_unit": "USD",
        })
        print("firm: ACM = Acme Industrial Inc., CIK 111")
        return 0


def _call(fn, *args, **kwargs):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = fn(*args, **kwargs)
    return code, out.getvalue(), err.getvalue()


class BuildCacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.project = self.root / "project"
        self.home = self.root / "home"
        self.home.mkdir()
        self.env = {"SEC_CONTACT": CONTACT, "HOME": str(self.home)}

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, fetch_main, env=None, ticker="ACM"):
        return _call(
            build_cache.build, ticker, "2026-03-01", self.cache, self.project, NOW,
            client_factory=sec.Client, fetch_main=fetch_main,
            env=self.env if env is None else env, home=self.home,
        )

    def test_build_writes_cache_metadata_and_sums(self):
        (self.cache / "check_case.json").write_text('{"case": "ACM"}\n', encoding="utf-8")
        fake = _FakeFetch()
        code, out, err = self.build(fake)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(fake.calls[0][0], ["ACM", "--as-of", "2026-03-01"])
        meta = json.loads((self.cache / "ACM.json").read_text("utf-8"))
        self.assertEqual(set(meta), fetch._CACHE_KEYS)
        self.assertEqual(meta["ticker"], "ACM")
        self.assertEqual(meta["cik"], 111)
        self.assertEqual(meta["as_of"], "2026-03-01")
        self.assertEqual(meta["submissions_file"], "ACM/submissions.json")
        self.assertEqual(meta["companyfacts_file"], "ACM/companyfacts.json")
        self.assertEqual(meta["latest_doc"], f"ACM/{LATEST}.htm")
        self.assertEqual(meta["prior_doc"], f"ACM/{PRIOR}.htm")
        self.assertEqual(
            (self.cache / "ACM" / f"{LATEST}.htm").read_bytes(), b"<html>latest</html>"
        )
        lines = (self.cache / "SHA256SUMS").read_text("utf-8").splitlines()
        paths = [line.split("  ", 1)[1] for line in lines]
        self.assertEqual(paths, sorted(paths))
        self.assertIn("ACM.json", paths)
        self.assertIn("check_case.json", paths)
        for line in lines:
            digest, relative = line.split("  ", 1)
            self.assertEqual(digest, common.sha256(self.cache / relative))
        for path in self.cache.rglob("*"):
            if path.is_file():
                self.assertNotIn(CONTACT, path.read_bytes().decode("utf-8", "replace"))
        self.assertNotIn(CONTACT, out + err)

    def test_sec_403_stops_without_writing_cache(self):
        fake = _FakeFetch(forbidden=True)
        code, out, err = self.build(fake)
        self.assertEqual(code, 2, out + err)
        self.assertIn("403", out)
        self.assertFalse((self.cache / "ACM.json").exists())
        self.assertFalse((self.cache / "SHA256SUMS").exists())
        self.assertNotIn(CONTACT, out + err)

    def test_missing_contact_stops_before_fetch(self):
        fake = _FakeFetch()
        code, out, err = self.build(fake, env={"HOME": str(self.home)})
        self.assertEqual(code, 2, out + err)
        self.assertIn("SEC_CONTACT", out)
        self.assertEqual(fake.calls, [])
        self.assertFalse((self.cache / "ACM.json").exists())


if __name__ == "__main__":
    unittest.main()
