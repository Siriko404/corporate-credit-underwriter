"""Acceptance tests for the T17 offline cache."""
import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_FIX = _ROOT / "tests" / "fixtures"
_CACHE = _ROOT / "skills" / "credit-review" / "cache"
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import check
import common
import fetch
import resolve

FIRMS = ("CAT", "KOP", "KSS")
NOW = datetime(2026, 3, 1, 12, 0, 0, tzinfo=timezone.utc)


def _offline(project, cache, ticker):
    def no_client(_contact):
        raise AssertionError("offline fetch must not create an SEC client")

    out, err = io.StringIO(), io.StringIO()
    env = {"CREDIT_REVIEW_CACHE": str(cache), "HOME": str(project.parent / "home")}
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = fetch.main(
            [ticker, "--offline"], project, env, NOW, client_factory=no_client
        )
    return code, out.getvalue(), err.getvalue()


class CacheTest(unittest.TestCase):
    def test_cache_three_firms(self):
        for ticker in FIRMS:
            with self.subTest(ticker=ticker):
                meta_path = _CACHE / f"{ticker}.json"
                self.assertTrue(meta_path.is_file(), f"missing offline cache for {ticker}")
                with tempfile.TemporaryDirectory() as tmp:
                    project = Path(tmp) / "project"
                    code, out, err = _offline(project, _CACHE, ticker)
                    self.assertEqual(code, 0, out + err)
                    self.assertIn(f"firm: {ticker} = ", out)
                    meta = json.loads((common.run_dir(project) / "meta.json").read_text("utf-8"))
                    self.assertEqual(meta["ticker"], ticker)
                    self.assertEqual(meta["as_of"], "2026-03-01")
                    self.assertIs(meta["offline"], True)

    def test_kop_rows_fixture_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "cache"
            shutil.copytree(_CACHE, cache)
            project = root / "project"
            code, out, err = _offline(project, cache, "KOP")
            self.assertEqual(code, 0, out + err)
            run = common.run_dir(project)
            shutil.copy(cache / "KOP" / "rows.json", run / "rows.json")
            with contextlib.redirect_stdout(io.StringIO()):
                code = check.main(project)
            self.assertEqual(code, 0)
            kept = json.loads((run / "checked.json").read_text("utf-8"))["kept"]
            covenants = [row for row in kept
                         if row["kind"] == "covenant" and row["name"] == "leverage"
                         and row["type"] == "maximum" and row["filing"] == "latest"]
            self.assertTrue(covenants, kept)
            self.assertEqual(covenants[0]["level"], 4.75)

    def test_cache_in_scope(self):
        metas = [path for path in sorted(_CACHE.glob("*.json"))
                 if path.stem != "check_case"]
        self.assertTrue(metas, "no cached firms")
        for meta_path in metas:
            with self.subTest(firm=meta_path.stem):
                data = json.loads(meta_path.read_text("utf-8"))
                submissions = json.loads(
                    (_CACHE / data["submissions_file"]).read_text("utf-8")
                )
                sic = int(submissions["sic"])
                self.assertFalse(4900 <= sic <= 4999)
                self.assertFalse(6000 <= sic <= 6999)
                self.assertIsNone(resolve.scope(submissions, {"USD"}))


if __name__ == "__main__":
    unittest.main()
