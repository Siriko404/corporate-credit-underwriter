"""G111 (Item 11 SCALE): --n default 100, --exclude-ids, --append-ids, --shard, --merge, and warmup."""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tests.acceptance import skill_test  # noqa: E402

NOW = datetime(2026, 11, 26, tzinfo=timezone.utc)


def _sub(sic=7370):
    return {
        "sic": str(sic),
        "filings": {
            "recent": {
                "accessionNumber": ["0000000001-26-000001"],
                "form": ["10-K"],
                "filingDate": ["2026-06-01"],
                "reportDate": ["2025-12-31"],
                "primaryDocument": ["doc.htm"],
            }
        },
    }


class Scale100Test(unittest.TestCase):
    def test_default_n_is_100(self):
        args = skill_test.parse_args(["--seed", "1", "--out", "/tmp/o"])
        self.assertEqual(args.n, 100)

    def test_exclude_and_append_ids_with_synthetic_files(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            excl = td / "exclude.tsv"
            excl.write_text("# comment\n1000001\tF1\told\n", encoding="utf-8")
            app = td / "append.tsv"
            tickers = {
                "fields": ["cik", "name", "ticker", "exchange"],
                "data": [
                    [1000001, "Firm 1", "F1", "NYSE"],
                    [1000002, "Firm 2", "F2", "NYSE"],
                    [1000003, "Firm 3", "F3", "NYSE"],
                ],
            }
            subs = {1000001: _sub(), 1000002: _sub(), 1000003: _sub()}

            def fetch(url):
                if url == skill_test.TICKER_URL:
                    return tickers
                for cik in subs:
                    if url == skill_test.SUBMISSIONS_URL.format(cik=cik):
                        return subs[cik]
                    if url == skill_test.FACTS_URL.format(cik=cik):
                        return {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
                            {"start": "2025-01-01", "end": "2025-12-31", "val": 1000000}]}}}}}
                raise KeyError(url)

            excluded = skill_test.load_exclude_ids(excl)
            self.assertEqual(excluded, {1000001})
            res = skill_test.draw(
                1, 5, td / "out", fetch, now=NOW,
                exclude_ids=excluded, append_ids=app, source_label="run99",
            )
            self.assertEqual(sorted(f["cik"] for f in res["firms"]), [1000002, 1000003])
            lines = app.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            self.assertTrue(all(line.endswith("\trun99") for line in lines))

    def test_shard_and_merge(self):
        cases = [{"kind": "in_scope", "input": f"F{i}"} for i in range(6)]
        s1 = skill_test.select_shard(cases, "1/2")
        s2 = skill_test.select_shard(cases, "2/2")
        self.assertEqual(len(s1), 3)
        self.assertEqual(len(s2), 3)
        self.assertEqual({c["input"] for c in s1} | {c["input"] for c in s2}, {c["input"] for c in cases})

        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            d1, d2, merged_dir = td / "s1", td / "s2", td / "merged"
            d1.mkdir(); d2.mkdir()
            (d1 / "results.json").write_text(json.dumps([
                {"kind": "in_scope", "input": "F0", "pass": True},
                {"kind": "junk", "input": "J1", "pass": True},
                {"kind": "junk", "input": "J2", "pass": True},
            ]), encoding="utf-8")
            (d2 / "results.json").write_text(json.dumps([
                {"kind": "in_scope", "input": "F1", "pass": True},
                {"kind": "junk", "input": "J3", "pass": True},
                {"kind": "junk", "input": "J4", "pass": True},
                {"kind": "junk", "input": "J5", "pass": True},
            ]), encoding="utf-8")
            code, rows = skill_test.merge_shards([d1, d2], merged_dir, n=2)
            self.assertEqual(code, 0)
            self.assertEqual(len(rows), 7)
            self.assertIn("in-scope pass 2/2; junk pass 5/5", (merged_dir / "summary.md").read_text(encoding="utf-8"))

    def test_warmup_runs_before_pool(self):
        events = []

        def fake_spawn(argv, *, cwd, env=None, timeout=None):
            events.append(("warmup", argv))
            return {"exit": 0, "stdout": "OK", "stderr": ""}

        skill_test.warmup_agent("test-model", fake_spawn)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][1][:4], ["opencode", "run", "-m", "test-model"])


if __name__ == "__main__":
    unittest.main()
