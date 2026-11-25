import contextlib
import hashlib
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parents[1]
_FIX = _ROOT / "tests" / "fixtures"
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import common
import fetch
import sec

LATEST = "0001315257-26-000012"
PRIOR = "0000950170-25-028542"
NO_10K = "No 10-K found; only US 10-K filers are supported"
META_KEYS = {
    "ticker", "cik", "name", "sic", "as_of", "offline", "latest_accn",
    "latest_filed", "latest_fy_end", "prior_accn", "prior_filed",
    "amendments_10ka", "made_utc", "statement_unit",
}


def _unexpected_client(contact):
    raise AssertionError("client must not be created")


def _write_checksums(cache, extra=()):
    paths = [p for p in cache.rglob("*") if p.is_file() and p.name != "SHA256SUMS"]
    for root in extra:
        paths.extend(p for p in root.rglob("*") if p.is_file())
    lines = []
    for path in sorted(paths, key=lambda p: os.path.relpath(p, cache)):
        rel = os.path.relpath(path, cache).replace(os.sep, "/")
        lines.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {rel}\n")
    (cache / "SHA256SUMS").write_text("".join(lines), encoding="utf-8", newline="\n")


def _metadata(ticker, cik, name, exchange="NYSE"):
    return {
        "ticker": ticker,
        "cik": cik,
        "name": name,
        "as_of": "2026-03-01",
        "tickers_entry": [cik, name, ticker, exchange],
        "submissions_file": f"{ticker}/submissions.json",
        "companyfacts_file": f"{ticker}/companyfacts.json",
        "latest_doc": None,
        "prior_doc": None,
    }


def _metadata_cache(cache, entries):
    cache.mkdir(parents=True)
    for item in entries:
        ticker, cik, name = item[:3]
        exchange = item[3] if len(item) > 3 else "NYSE"
        common.write_json(cache / f"{ticker}.json", _metadata(ticker, cik, name, exchange))
    _write_checksums(cache)


class _FailingClient:
    def get(self, url):
        raise sec.FetchError("SEC request failed")

    def get_json(self, url):
        raise sec.FetchError("SEC request failed")


class _FixtureClient:
    def __init__(self, tickers, submissions, companyfacts, docs):
        self.tickers = tickers
        self.submissions = submissions
        self.companyfacts = companyfacts
        self.docs = docs

    def get_json(self, url):
        if url == "https://www.sec.gov/files/company_tickers_exchange.json":
            return self.tickers
        if url.startswith("https://data.sec.gov/submissions/"):
            return self.submissions
        if url.startswith("https://data.sec.gov/api/xbrl/companyfacts/"):
            return self.companyfacts
        raise AssertionError(f"unexpected JSON URL: {url}")

    def get(self, url):
        if url in self.docs:
            return self.docs[url]
        return json.dumps(self.get_json(url), sort_keys=True).encode("utf-8")


class FetchCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "project"
        self.fixtures = self.root / "fixtures"
        self.cache = self.fixtures / "cache"
        self.kop = self.fixtures / "KOP"
        shutil.copytree(_FIX / "cache", self.cache)
        shutil.copytree(_FIX / "KOP", self.kop)
        self.home = self.root / "home"
        self.now = datetime(2026, 3, 1, 12, 30, 45, tzinfo=timezone.utc)
        self.run = common.run_dir(self.project)

    def tearDown(self):
        self.tmp.cleanup()

    def run_fetch(self, argv, env=None, client_factory=None):
        environ = {"CREDIT_REVIEW_CACHE": str(self.cache), "HOME": str(self.home)}
        environ.update(env or {})
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = fetch.main(
                argv, self.project, environ, self.now,
                client_factory=client_factory or fetch.sec.Client,
            )
        return code, out.getvalue(), err.getvalue()

    def read_json(self, name):
        return json.loads((self.run / name).read_text(encoding="utf-8"))

    def stale_review(self):
        self.run.mkdir(parents=True, exist_ok=True)
        (self.run / "review_KOP.md").write_text("stale", encoding="utf-8")

    def assert_no_failed(self):
        self.assertFalse((self.run / "FAILED.md").exists())

    def test_offline_kop_ok(self):
        code, out, err = self.run_fetch(["KOP", "--offline"], client_factory=_unexpected_client)
        self.assertEqual(code, 0, err)
        self.assertEqual(
            {p.name for p in self.run.iterdir()},
            {"meta.json", "passages.md", "passages.json", "facts.json", "manifest.json", "src"},
        )
        meta = self.read_json("meta.json")
        self.assertEqual(set(meta), META_KEYS)
        self.assertIs(meta["offline"], True)
        self.assertEqual(meta["as_of"], "2026-03-01")
        self.assertEqual(meta["latest_accn"], LATEST)
        self.assertEqual(meta["prior_accn"], PRIOR)
        self.assertEqual(meta["made_utc"], "2026-03-01T12:30:45Z")
        self.assertEqual(meta["statement_unit"], "USD")
        self.assertIn("firm: KOP = ", out)
        self.assertEqual(err, "")
        self.assertEqual(self.read_json("facts.json")["model_inputs"], {})
        self.assertIsNone(common.verify_manifest(self.run))

    def test_offline_network_blocked(self):
        with patch("socket.socket", side_effect=AssertionError("network disabled")):
            code, _, err = self.run_fetch(["KOP", "--offline"], client_factory=_unexpected_client)
        self.assertEqual(code, 0, err)
        self.assert_no_failed()

    def test_offline_as_of_later(self):
        code, _, _ = self.run_fetch(["KOP", "--offline", "--as-of", "2026-03-02"])
        self.assertEqual(code, 2)
        self.assert_no_failed()

    def test_offline_as_of_before_filing(self):
        code, out, _ = self.run_fetch(["KOP", "--offline", "--as-of", "2026-02-01"])
        self.assertEqual(code, 2)
        self.assertIn(NO_10K, out)
        self.assert_no_failed()

    def test_offline_uncached(self):
        cache = self.root / "uncached"
        _metadata_cache(cache, [
            ("ZZZ", 9000003, "Zulu Examples"),
            ("AAA", 9000001, "Alpha Examples"),
            ("MMM", 9000002, "Middle Examples"),
        ])
        code, out, _ = self.run_fetch(
            ["NOPE", "--offline"], {"CREDIT_REVIEW_CACHE": str(cache)},
            client_factory=_unexpected_client,
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "Cached companies: AAA, MMM, ZZZ\n")
        self.assert_no_failed()

    def test_two_companies(self):
        code, _, _ = self.run_fetch(["KOP", "HON", "--offline"])
        self.assertEqual(code, 2)
        self.assert_no_failed()

    def test_bad_date(self):
        code, _, _ = self.run_fetch(["KOP", "--offline", "--as-of", "2026-13-01"])
        self.assertEqual(code, 2)
        self.assert_no_failed()

    def test_online_no_contact(self):
        code, out, _ = self.run_fetch(
            ["KOP"], {"TCF_SEC_CONTACT": "Legacy Person legacy@example.com"},
            client_factory=_unexpected_client,
        )
        self.assertEqual(code, 2)
        self.assertIn("Set SEC_CONTACT", out)
        self.assert_no_failed()

    def test_online_contact_file_from_env_home(self):
        contact_path = self.home / ".config" / "credit-review" / "contact.txt"
        contact_path.parent.mkdir(parents=True)
        contact_path.write_text("File Person file@contact.invalid\n", encoding="utf-8")
        code, out, _ = self.run_fetch(
            ["KOP"], client_factory=lambda contact: _FailingClient(),
        )
        self.assertEqual(code, 1)
        self.assertNotIn("Set SEC_CONTACT", out)
        self.assertTrue((self.run / "FAILED.md").is_file())

    def test_online_http_500(self):
        self.stale_review()
        code, _, _ = self.run_fetch(
            ["KOP"], {"SEC_CONTACT": "Test Person test@contact.invalid"},
            client_factory=lambda contact: _FailingClient(),
        )
        self.assertEqual(code, 1)
        lines = (self.run / "FAILED.md").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "step: fetch")
        self.assertFalse((self.run / "review_KOP.md").exists())

    def test_manifest_written(self):
        code, _, _ = self.run_fetch(["KOP", "--offline"], client_factory=_unexpected_client)
        self.assertEqual(code, 0)
        manifest = self.read_json("manifest.json")
        src = {f"src/{p.name}" for p in (self.run / "src").iterdir() if p.is_file()}
        self.assertEqual(set(manifest["files"]), src | {"passages.json", "facts.json"})
        self.assertEqual(manifest["accn"], LATEST)
        self.assertIsNone(common.verify_manifest(self.run))

    def test_cache_tamper(self):
        _write_checksums(self.cache, (self.kop,))
        doc = self.kop / f"{LATEST}.htm"
        doc.write_bytes(b"X" + doc.read_bytes()[1:])
        self.stale_review()
        code, _, _ = self.run_fetch(["KOP", "--offline"], client_factory=_unexpected_client)
        self.assertEqual(code, 1)
        lines = (self.run / "FAILED.md").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "step: fetch")
        self.assertEqual(lines[1], "reason: input changed after FETCH")
        self.assertFalse((self.run / "review_KOP.md").exists())

    def test_10ka_recorded(self):
        path = self.kop / "submissions.json"
        submissions = json.loads(path.read_text(encoding="utf-8"))
        recent = submissions["filings"]["recent"]
        values = {
            "accessionNumber": "0001315257-26-000013",
            "form": "10-K/A",
            "filingDate": "2026-02-27",
            "reportDate": "2025-12-31",
            "primaryDocument": "kop-20251231-10ka.htm",
        }
        for key, value in values.items():
            recent[key].insert(0, value)
        common.write_json(path, submissions)
        _write_checksums(self.cache, (self.kop,))
        code, _, _ = self.run_fetch(["KOP", "--offline"], client_factory=_unexpected_client)
        self.assertEqual(code, 0)
        self.assertEqual(self.read_json("meta.json")["amendments_10ka"], [{
            "accn": "0001315257-26-000013", "filed": "2026-02-27",
        }])

    def test_cli_scope_stop(self):
        path = self.kop / "submissions.json"
        submissions = json.loads(path.read_text(encoding="utf-8"))
        submissions["sic"] = "6021"
        common.write_json(path, submissions)
        _write_checksums(self.cache, (self.kop,))
        self.stale_review()
        code, out, _ = self.run_fetch(["KOP", "--offline"], client_factory=_unexpected_client)
        self.assertEqual(code, 2)
        self.assertIn("Out of scope: financial or utility SIC 6021", out)
        self.assertFalse((self.run / "review_KOP.md").exists())
        self.assert_no_failed()

    def test_cli_resolution_stops(self):
        tickers = json.loads((_FIX / "tickers.json").read_text(encoding="utf-8"))
        client = _FixtureClient(tickers, {}, {}, {})
        env = {"SEC_CONTACT": "Test Person test@contact.invalid"}
        code, out, _ = self.run_fetch(
            ["Liberty"], env, client_factory=lambda contact: client,
        )
        self.assertEqual(code, 2)
        self.assertEqual(
            out,
            "  LBC  CIK 1000004  Liberty Bell Manufacturing (NYSE)\n"
            "  LCS  CIK 1000005  Liberty Cove Systems (NASDAQ)\n"
            "  LFG  CIK 1000006  Liberty Fields Group (NASDAQ)\n",
        )
        self.assert_no_failed()

        code, out, _ = self.run_fetch(
            ["ZZZZZZ999"], env, client_factory=lambda contact: client,
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "No SEC filer matches ZZZZZZ999.\n")
        self.assert_no_failed()

        cache = self.root / "foreign"
        _metadata_cache(cache, [("FORTY", 9000010, "Forty Annual Reporter")])
        metadata_path = cache / "FORTY.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        metadata["companyfacts_file"] = None
        common.write_json(metadata_path, metadata)
        common.write_json(cache / "FORTY" / "submissions.json", {
            "cik": 9000010,
            "name": "Forty Annual Reporter",
            "sic": "1234",
            "filings": {"recent": {
                "accessionNumber": ["0009000010-26-000001"],
                "form": ["40-F"],
                "filingDate": ["2026-02-20"],
                "reportDate": ["2025-12-31"],
                "primaryDocument": ["forty-20251231.htm"],
            }},
        })
        _write_checksums(cache)
        code, out, _ = self.run_fetch(
            ["FORTY", "--offline"], {"CREDIT_REVIEW_CACHE": str(cache)},
            client_factory=_unexpected_client,
        )
        self.assertEqual(code, 2)
        self.assertIn(NO_10K, out)
        self.assert_no_failed()

    def test_prior_fields_null_when_one_10k(self):
        path = self.kop / "submissions.json"
        submissions = json.loads(path.read_text(encoding="utf-8"))
        recent = submissions["filings"]["recent"]
        keep = [i for i, (accn, form) in enumerate(zip(
            recent["accessionNumber"], recent["form"]
        )) if form != "10-K" or accn == LATEST]
        submissions["filings"]["recent"] = {
            key: [values[i] for i in keep] for key, values in recent.items()
        }
        common.write_json(path, submissions)
        _write_checksums(self.cache, (self.kop,))
        code, _, _ = self.run_fetch(["KOP", "--offline"], client_factory=_unexpected_client)
        self.assertEqual(code, 0)
        meta = self.read_json("meta.json")
        self.assertIsNone(meta["prior_accn"])
        self.assertIsNone(meta["prior_filed"])

    def test_revenue_scope_uses_every_tag(self):
        path = self.kop / "companyfacts.json"
        companyfacts = {"facts": {"us-gaap": {"SalesRevenueNet": {"units": {"USD": [{
            "start": "2025-01-01", "end": "2025-12-31", "val": 100,
            "accn": LATEST, "filed": "2026-02-26",
        }]}}}}}
        common.write_json(path, companyfacts)
        _write_checksums(self.cache, (self.kop,))
        code, _, _ = self.run_fetch(["KOP", "--offline"], client_factory=_unexpected_client)
        self.assertEqual(code, 0)
        row = next(r for r in self.read_json("facts.json")["rows"] if r["line"] == "revenue")
        self.assertEqual(row["tag"], "SalesRevenueNet")

    def test_revenue_scope_ignores_other_periods(self):
        path = self.kop / "companyfacts.json"
        companyfacts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [{
            "start": "2024-01-01", "end": "2024-12-31", "val": 100,
            "accn": PRIOR, "filed": "2025-02-27",
        }]}}}}}
        common.write_json(path, companyfacts)
        _write_checksums(self.cache, (self.kop,))
        code, out, _ = self.run_fetch(["KOP", "--offline"], client_factory=_unexpected_client)
        self.assertEqual(code, 2)
        self.assertIn("Out of scope: no USD revenue facts", out)
        self.assert_no_failed()

    def test_online_success(self):
        entry = json.loads((self.cache / "KOP.json").read_text(encoding="utf-8"))
        tickers = {"fields": ["cik", "name", "ticker", "exchange"], "data": [entry["tickers_entry"]]}
        submissions = json.loads((self.kop / "submissions.json").read_text(encoding="utf-8"))
        companyfacts = json.loads((self.kop / "companyfacts.json").read_text(encoding="utf-8"))
        docs = {
            "https://www.sec.gov/Archives/edgar/data/1315257/000131525726000012/kop-20251231.htm":
                (self.kop / f"{LATEST}.htm").read_bytes(),
            "https://www.sec.gov/Archives/edgar/data/1315257/000095017025028542/kop-20241231.htm":
                (self.kop / f"{PRIOR}.htm").read_bytes(),
        }
        client = _FixtureClient(tickers, submissions, companyfacts, docs)
        contact = "Test Person test@contact.invalid"
        code, out, err = self.run_fetch(
            ["KOP"], {"SEC_CONTACT": contact}, client_factory=lambda who: client,
        )
        self.assertEqual(code, 0, err)
        self.assertIn("firm: KOP = ", out)
        self.assertNotIn(contact, out + err)
        meta = self.read_json("meta.json")
        self.assertIs(meta["offline"], False)
        self.assertEqual(meta["latest_accn"], LATEST)
        self.assertEqual(meta["prior_accn"], PRIOR)
        self.assertIsNone(common.verify_manifest(self.run))


if __name__ == "__main__":
    unittest.main()
