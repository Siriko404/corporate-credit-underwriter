"""Offline tests for the seeded random-input acceptance runner.

No network, no agent: the SEC fetch and the agent spawn are always stubbed.
"""
import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
_TESTS = Path(__file__).resolve().parent
_TOOLS = _ROOT / "skills" / "credit-review" / "tools"
for _path in (str(_ROOT), str(_TESTS), str(_TOOLS)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from tests import _pipe  # noqa: E402
from tests.acceptance import skill_test  # noqa: E402

import common  # noqa: E402

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)
_FIELDS = ["cik", "name", "ticker", "exchange"]


def _tickers(rows):
    return {"fields": list(_FIELDS), "data": [list(row) for row in rows]}


def _submissions(sic, filings):
    recent = {key: [] for key in (
        "accessionNumber", "form", "filingDate", "reportDate", "primaryDocument",
    )}
    for index, (form, filed) in enumerate(filings):
        recent["accessionNumber"].append(f"0000000001-26-{index + 1:06d}")
        recent["form"].append(form)
        recent["filingDate"].append(filed)
        recent["reportDate"].append(filed)
        recent["primaryDocument"].append("doc.htm")
    return {"cik": 1000000, "sic": sic, "filings": {"recent": recent}}


def _facts(submissions):
    """Companyfacts with one year of USD revenue ending at each 10-K report date."""
    rows = []
    for end in submissions["filings"]["recent"]["reportDate"]:
        start = f"{int(end[:4]) - 1}{end[4:]}"
        rows.append({"start": start, "end": end, "val": 1000000})
    return {"facts": {"us-gaap": {"Revenues": {"units": {"USD": rows}}}}}


def _fetcher(tickers, by_cik):
    def fetch(url):
        if url == skill_test.TICKER_URL:
            return tickers
        if "/companyfacts/" in url:
            return _facts(by_cik[int(re.search(r"CIK(\d+)\.json", url).group(1))])
        match = re.search(r"CIK(\d+)\.json", url)
        if not match:
            raise AssertionError(f"unexpected url {url}")
        return by_cik[int(match.group(1))]
    return fetch


def _cross_spawn(rows):
    def spawn(argv, *, cwd, env=None, timeout=None):
        run = common.run_dir(Path(cwd))
        common.write_json(run / "cross_rows.json", {"rows": rows})
        return {"exit": 0, "stdout": "", "stderr": ""}
    return spawn


def _cov(name, level, reported=None, **overrides):
    row = {
        "kind": "covenant", "passage_id": "P1", "quote": "placeholder",
        "name": name, "type": "minimum", "basis": "earnings", "level": level,
        "reported": reported, "unit": "millions", "filing": "latest",
        "springing": False, "trigger": None, "trigger_met": None,
        "not_reported_reason": None,
    }
    row.update(overrides)
    return row


class DrawTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _firms(self, count):
        rows, by_cik = [], {}
        for index in range(count):
            cik = 1000000 + index
            rows.append((cik, f"Firm {index}", f"F{index}", "NYSE"))
            by_cik[cik] = _submissions(7370, [("10-K", "2026-09-01")])
        return _tickers(rows), by_cik

    def test_seeded_draw_reproducible(self):
        tickers, by_cik = self._firms(8)
        fetch = _fetcher(tickers, by_cik)
        first = skill_test.draw(11, 3, self.out / "a", fetch, now=NOW)
        second = skill_test.draw(11, 3, self.out / "b", fetch, now=NOW)
        self.assertEqual(first["firms"], second["firms"])
        self.assertEqual(len(first["firms"]), 3)
        self.assertEqual(first["seed"], 11)
        saved = json.loads((self.out / "a" / "draw.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["firms"], first["firms"])
        for firm in saved["firms"]:
            for field in ("ticker", "cik", "name", "sic", "10-K date", "seed"):
                self.assertIn(field, firm)
            self.assertEqual(firm["seed"], 11)

    def test_seed_changes_order(self):
        tickers, by_cik = self._firms(12)
        fetch = _fetcher(tickers, by_cik)
        first = skill_test.draw(1, 12, self.out / "a", fetch, now=NOW)["firms"]
        second = skill_test.draw(2, 12, self.out / "b", fetch, now=NOW)["firms"]
        self.assertNotEqual(
            [firm["ticker"] for firm in first],
            [firm["ticker"] for firm in second],
        )

    def test_scope_filter(self):
        rows = [
            (1000001, "Bank One", "BANK", "NYSE"),
            (1000002, "Utility One", "UTIL", "NYSE"),
            (1000003, "Foreign Ltd", "TWENTYF", "NYSE"),
            (1000004, "Old Corp", "OLDCO", "NYSE"),
            (1000005, "Good Corp", "GOOD", "NYSE"),
            (1000006, "Blank Sic", "NOSIC", "NYSE"),
        ]
        by_cik = {
            1000001: _submissions(6020, [("10-K", "2026-09-01")]),
            1000002: _submissions(4911, [("10-K", "2026-09-01")]),
            1000003: _submissions(7370, [("20-F", "2026-08-01"), ("40-F", "2026-07-01")]),
            1000004: _submissions(7370, [("10-K", "2024-11-25")]),
            1000005: _submissions(7370, [("10-K", "2026-08-25")]),
            1000006: _submissions("", [("10-K", "2026-09-01")]),
        }
        result = skill_test.draw(3, 5, self.out, _fetcher(_tickers(rows), by_cik), now=NOW)
        self.assertEqual([firm["ticker"] for firm in result["firms"]], ["GOOD"])
        reasons = {item["ticker"]: item["reason"].lower() for item in result["rejected"]}
        self.assertIn("sic", reasons["BANK"])
        self.assertIn("sic", reasons["UTIL"])
        self.assertIn("10-k", reasons["TWENTYF"])
        self.assertIn("18 months", reasons["OLDCO"])
        self.assertIn("sic", reasons["NOSIC"])

    def test_in_scope_boundaries(self):
        recent = {"form": ["10-K"], "filingDate": ["2026-09-01"]}
        self.assertFalse(skill_test.in_scope(6999, recent, now=NOW)[0])
        self.assertFalse(skill_test.in_scope(6000, recent, now=NOW)[0])
        self.assertFalse(skill_test.in_scope(4999, recent, now=NOW)[0])
        self.assertFalse(skill_test.in_scope(4900, recent, now=NOW)[0])
        self.assertTrue(skill_test.in_scope(7000, recent, now=NOW)[0])
        self.assertTrue(skill_test.in_scope(5999, recent, now=NOW)[0])
        self.assertFalse(skill_test.in_scope(7370, {"form": ["20-F"], "filingDate": ["2026-09-01"]}, now=NOW)[0])

    def test_months_before_handles_short_month(self):
        self.assertEqual(skill_test.months_before(date(2026, 3, 31), 3), date(2025, 12, 31))


class FetcherTest(unittest.TestCase):
    def test_user_agent_cache_and_rate_limit(self):
        calls, sleeps = [], []

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return b'{"ok": 1}'

        class Opener:
            def open(self, request, timeout):
                calls.append((request.full_url, request.get_header("User-agent"), timeout))
                return Response()

        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache"
            fetch = skill_test.make_fetcher(
                cache,
                env={"SEC_CONTACT": "credit-review-test"},
                sleep=sleeps.append,
                clock=lambda: 100.0,
                opener=Opener(),
            )
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                first = fetch("https://example.invalid/one")
                second = fetch("https://example.invalid/one")
                fetch("https://example.invalid/two")
            self.assertEqual(first, second)
            self.assertEqual({"ok": 1}, first)
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0][1], "credit-review credit-review-test")
            self.assertTrue(sleeps)
            self.assertGreaterEqual(sleeps[0], 0.19)
            self.assertNotIn("credit-review-test", out.getvalue())
            self.assertTrue(list(cache.glob("*.json")))


class JunkTest(unittest.TestCase):
    def test_fixed_junk_file(self):
        cases = skill_test.load_junk()
        self.assertEqual(len(cases), 5)
        self.assertEqual(
            [case["input"] for case in cases],
            ["ZZZZQX", "JPM", "DUK", "TM", "American"],
        )
        self.assertEqual(
            [case["kind"] for case in cases],
            ["bad_ticker", "bank", "utility", "foreign_20f_only", "ambiguous_name"],
        )
        for case in cases:
            self.assertEqual(case["exit"], 2)
            self.assertEqual(case["review_files"], 0)

    def test_junk_expectations(self):
        case = skill_test.load_junk()[0]
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            (run / "FAILED.md").write_text(
                "step: fetch\nreason: No SEC filer matches ZZZZQX.\n", encoding="utf-8"
            )
            good = skill_test.junk_result(case, exit_code=0, run=run)
            self.assertTrue(good["pass"])
            self.assertEqual(good["failure_class"], "expected_reject")
            empty = Path(tmp) / "empty"
            empty.mkdir()
            for exit_code in (0, 1, 2):
                bad = skill_test.junk_result(case, exit_code=exit_code, run=empty)
                self.assertFalse(bad["pass"])
                self.assertEqual(bad["failure_class"], "junk_not_rejected")
            (run / "review_TEST.md").write_text("bad", encoding="utf-8")
            bad = skill_test.junk_result(case, exit_code=0, run=run)
            self.assertFalse(bad["pass"])
            self.assertEqual(bad["failure_class"], "junk_not_rejected")

    def test_junk_pass_from_fetch_evidence_not_agent_exit(self):
        case = skill_test.load_junk()[1]
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            text = "Out of scope: financial or utility SIC 6020\n"
            passed = skill_test.junk_result(case, exit_code=0, run=run, log=text)
            self.assertTrue(passed["pass"], passed)
            self.assertEqual(passed["checks"]["fetch_stop"], "out of scope")
            # An agent exit of 2 is not evidence that FETCH stopped the skill.
            silent = skill_test.junk_result(case, exit_code=2, run=run, log="")
            self.assertFalse(silent["pass"], silent)


class RunInputTest(unittest.TestCase):
    @staticmethod
    def _junk_spawn(captured=None, text="Out of scope: financial or utility SIC 6020"):
        def spawn(argv, *, cwd, env=None, timeout=None):
            if captured is not None:
                captured.append((dict(env or {}), str(cwd)))
            run = common.run_dir(Path(cwd))
            run.mkdir(parents=True, exist_ok=True)
            (run / "FAILED.md").write_text(
                f"step: fetch\nreason: {text.strip()}\n", encoding="utf-8"
            )
            return {"exit": 0, "stdout": text, "stderr": ""}
        return spawn

    def test_agent_gets_fresh_home_and_parent_xdg(self):
        case = dict(skill_test.load_junk()[1], kind="junk")
        parent = {
            "HOME": "/parent/home",
            "XDG_DATA_HOME": "/parent/.local/share",
            "XDG_CONFIG_HOME": "/parent/.config",
            "PATH": os.environ.get("PATH", ""),
        }
        captured = []
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, parent, clear=True):
                result = skill_test.run_input(
                    case, model="agent", cross_model="cross",
                    spawn=self._junk_spawn(captured), install_fn=lambda *a, **k: 0,
                    out=Path(tmp) / "out",
                )
        self.assertTrue(result["pass"], result)
        env, cwd = captured[0]
        self.assertEqual(env["XDG_DATA_HOME"], parent["XDG_DATA_HOME"])
        self.assertEqual(env["XDG_CONFIG_HOME"], parent["XDG_CONFIG_HOME"])
        self.assertNotEqual(env["HOME"], parent["HOME"])
        self.assertTrue(env["HOME"])
        self.assertEqual(env["PWD"], cwd)

    def test_agent_xdg_derived_from_parent_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = skill_test.agent_env(Path(tmp) / "home", {"HOME": "/parent"})
        self.assertEqual(env["XDG_DATA_HOME"], "/parent/.local/share")
        self.assertEqual(env["XDG_CONFIG_HOME"], "/parent/.config")

    def test_evidence_copied_before_cleanup(self):
        case = {"kind": "in_scope", "input": "F0"}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"

            def spawn(argv, *, cwd, env=None, timeout=None):
                run = common.run_dir(Path(cwd))
                run.mkdir(parents=True, exist_ok=True)
                for name, text in (
                    ("passages.md", "P1 passage\n"),
                    ("rows.json", '{"rows": []}\n'),
                    ("checked.json", "{}\n"),
                    ("review_F0.md", "review\n"),
                    ("termsheet_F0.md", "termsheet\n"),
                    ("FAILED.md", "step: finish\nreason: x\n"),
                    ("run.log", "run log\n"),
                ):
                    (run / name).write_text(text, encoding="utf-8")
                (run / "src").mkdir()
                (run / "src" / "big.html").write_text("<html>large</html>", encoding="utf-8")
                return {"exit": 7, "stdout": "agent-out\n", "stderr": "agent-err\n"}

            skill_test.run_input(
                case, model="agent", cross_model="cross", spawn=spawn,
                install_fn=lambda *a, **k: 0, out=out,
            )
            base = out / "runs" / "F0"
            log = (base / "agent.log").read_text(encoding="utf-8")
            self.assertIn("agent-out", log)
            self.assertIn("agent-err", log)
            self.assertEqual((base / "exit_code.txt").read_text(encoding="utf-8").strip(), "7")
            for name in ("passages.md", "rows.json", "checked.json", "review_F0.md",
                         "termsheet_F0.md", "FAILED.md", "run.log"):
                self.assertTrue((base / name).is_file(), name)
            self.assertFalse((base / "src").exists())

    def test_agent_error_is_not_finish_exit(self):
        case = {"kind": "in_scope", "input": "F0"}
        text = "Error: UnknownError: Unexpected server error from the provider\n"

        def spawn(argv, *, cwd, env=None, timeout=None):
            return {"exit": 0, "stdout": text, "stderr": ""}

        with tempfile.TemporaryDirectory() as tmp:
            result = skill_test.run_input(
                case, model="agent", cross_model="cross", spawn=spawn,
                install_fn=lambda *a, **k: 0, out=Path(tmp) / "out",
            )
        self.assertFalse(result["pass"])
        self.assertEqual(result["failure_class"], "agent_error")
        self.assertTrue(skill_test.agent_error(log="Error: Insufficient balance."))

    def test_in_scope_pass_from_files_not_agent_exit(self):
        pipe = _pipe.Pipeline()
        try:
            code, out, err = pipe.full()
            assert code == 0, (out, err)
            matching = [
                {"kind": "covenant", "name": "leverage", "level": 4.75},
                {"kind": "covenant", "name": "coverage", "level": 2.0},
            ]

            def spawn(argv, *, cwd, env=None, timeout=None):
                project = Path(cwd)
                if "READ step only" in argv[-1]:
                    run = common.run_dir(project)
                    common.write_json(run / "cross_rows.json", {"rows": matching})
                    return {"exit": 0, "stdout": "", "stderr": ""}
                shutil.copytree(pipe.project, project, dirs_exist_ok=True)
                return {"exit": 9, "stdout": "agent finished\n", "stderr": ""}

            with tempfile.TemporaryDirectory() as tmp:
                result = skill_test.run_input(
                    {"kind": "in_scope", "input": "KOP"}, model="agent",
                    cross_model="cross", spawn=spawn, install_fn=lambda *a, **k: 0,
                    now=pipe.now, env=pipe.env, out=Path(tmp) / "out",
                )
            self.assertTrue(result["pass"], result)
            self.assertEqual(result["agent_exit"], 9)
        finally:
            pipe.close()


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.pipe = _pipe.Pipeline()
        code, out, err = self.pipe.full()
        assert code == 0, (out, err)

    def tearDown(self):
        self.pipe.close()

    def test_outputs_and_finish_exit(self):
        result = skill_test.check_outputs(self.pipe.project, "KOP")
        self.assertTrue(result["pass"], result)
        self.assertEqual(result["missing"], [])
        # The agent's process exit is not the skill exit: files and archive decide.
        exit_result = skill_test.finish_exit_ok(1, self.pipe.project, "KOP")
        self.assertTrue(exit_result["pass"], exit_result)
        self.assertTrue(exit_result["archive"])
        self.assertFalse(skill_test.finish_done(self.pipe.project, "OTHER")["pass"])
        (self.pipe.run / "review_KOP.md").unlink()
        missing = skill_test.check_outputs(self.pipe.project, "KOP")
        self.assertFalse(missing["pass"])
        self.assertTrue(any("review_KOP.md" in item for item in missing["missing"]))

    def test_audit_pass_then_tamper(self):
        clean = skill_test.citation_audit(
            self.pipe.project, "KOP", env=self.pipe.env, now=self.pipe.now
        )
        self.assertTrue(clean["pass"], clean)
        self.assertEqual(clean["problems"], [])
        with open(self.pipe.run / "review_KOP.md", "a", encoding="utf-8") as handle:
            handle.write("\nuncited 99 figure\n")
        tampered = skill_test.citation_audit(
            self.pipe.project, "KOP", env=self.pipe.env, now=self.pipe.now
        )
        self.assertFalse(tampered["pass"])
        self.assertTrue(any("uncited number '99'" in p for p in tampered["problems"]))

    def test_identity_statuses(self):
        result = skill_test.identity_statuses(
            self.pipe.project, env=self.pipe.env, now=self.pipe.now
        )
        self.assertTrue(result["pass"], result)
        self.assertTrue(result["statuses"])
        self.assertTrue(skill_test.identity_pass([{"status": "pass"}, {"status": "warn"}]))
        self.assertFalse(skill_test.identity_pass([{"status": "pass"}, {"status": "FAIL"}]))
        self.assertFalse(skill_test.identity_pass([{"status": "unverifiable"}]))

    def test_downside_not_computed(self):
        missing = skill_test.downside_problems([_cov("EBITDA leverage", 4.75)], {})
        self.assertTrue(missing)
        self.assertTrue(any("not computed" in problem for problem in missing))
        computed = skill_test.downside_problems(
            [_cov("EBITDA leverage", 4.75, reported=3.3)], {}
        )
        self.assertEqual(computed, [])
        result = skill_test.downside_check(
            self.pipe.project, env=self.pipe.env, now=self.pipe.now
        )
        self.assertTrue(result["pass"], result)

        rows = skill_test.downside.table(
            [_cov("EBITDA leverage", 4.75, reported=3.3, unit="ratio")], {}
        )
        self.assertEqual(
            set(rows[0]["falls"]), {"-10%", "-20%", "-30%"}
        )

    def test_cross_read_match_and_mismatch(self):
        kept = self.pipe.read_json("checked.json")["kept"]
        matching = [
            {"kind": "covenant", "name": "leverage", "level": 4.75},
            {"kind": "covenant", "name": "coverage", "level": 2.0},
        ]
        good = skill_test.cross_read(
            self.pipe.project, "KOP", "cross-model-a", _cross_spawn(matching),
            env=self.pipe.env,
        )
        self.assertTrue(good["pass"], good)
        self.assertEqual(len(good["kept"]), 2)
        self.assertEqual(len(good["cross"]), 2)

        extra = matching + [{"kind": "covenant", "name": "extra covenant", "level": 9.0}]
        bad = skill_test.cross_read(
            self.pipe.project, "KOP", "cross-model-a", _cross_spawn(extra),
            env=self.pipe.env,
        )
        self.assertFalse(bad["pass"])
        self.assertTrue(bad["extra"])
        self.assertIn("extra covenant", bad["extra"][0][0])

        missing = matching[:1]
        bad = skill_test.cross_read(
            self.pipe.project, "KOP", "cross-model-a", _cross_spawn(missing),
            env=self.pipe.env,
        )
        self.assertFalse(bad["pass"])
        self.assertTrue(bad["missing"])
        self.assertIn("coverage", bad["missing"][0][0])

    def test_check_run_composition(self):
        matching = [
            {"kind": "covenant", "name": "leverage", "level": 4.75},
            {"kind": "covenant", "name": "coverage", "level": 2.0},
        ]
        result = skill_test.check_run(
            self.pipe.project, "KOP", 0, spawn=_cross_spawn(matching),
            cross_model="cross-model-a", env=self.pipe.env, now=self.pipe.now,
        )
        self.assertTrue(result["pass"], result)
        self.assertTrue(all(item["pass"] for item in result["checks"].values()))
        bad = skill_test.check_run(
            self.pipe.project, "KOP", 0,
            spawn=_cross_spawn(matching + [{"kind": "covenant", "name": "extra", "level": 9.0}]),
            cross_model="cross-model-a", env=self.pipe.env, now=self.pipe.now,
        )
        self.assertFalse(bad["pass"])
        self.assertFalse(bad["checks"]["cross_read"]["pass"])


class OutputTest(unittest.TestCase):
    def test_summary_and_exit_code(self):
        results = []
        for index in range(20):
            results.append({
                "input": f"F{index}", "kind": "in_scope", "exit": 0,
                "checks": {}, "pass": index < 19, "failure_class": "ok" if index < 19 else "cross_read",
            })
        for case in skill_test.load_junk():
            results.append({
                "input": case["input"], "kind": "junk", "exit": 2, "checks": {},
                "pass": True, "failure_class": "expected_reject",
            })
        text = skill_test.summary_text(results, 20)
        self.assertIn("in-scope pass 19/20; junk pass 5/5", text)
        self.assertIn("cross_read: 1", text)
        self.assertEqual(skill_test.exit_code(results, 20), 1)
        for result in results:
            result["pass"] = True
        self.assertEqual(skill_test.exit_code(results, 20), 0)

    def test_write_outputs(self):
        results = [{
            "input": "ZZZZQX", "kind": "junk", "exit": 2, "checks": {},
            "pass": True, "failure_class": "expected_reject",
        }]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            skill_test.write_outputs(out, results, 20)
            saved = json.loads((out / "results.json").read_text(encoding="utf-8"))
            self.assertEqual(saved, results)
            summary = (out / "summary.md").read_text(encoding="utf-8")
            self.assertIn("in-scope pass 0/20; junk pass 1/5", summary)

    def test_write_outputs_converts_decimal(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            skill_test.write_outputs(
                out, [{"kind": "in_scope", "input": "F0", "pass": True,
                      "value": Decimal("4.75")}], 20
            )
            saved = json.loads((out / "results.json").read_text(encoding="utf-8"))
        self.assertEqual(saved[0]["value"], "4.75")


class MainTest(unittest.TestCase):
    def test_dry_draw_stops_before_agent(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            tickers, by_cik = {}, {}
            for index in range(3):
                cik = 1000000 + index
                tickers[str(index)] = {"cik_str": cik, "ticker": f"F{index}", "title": f"Firm {index}"}
                by_cik[cik] = _submissions(7370, [("10-K", "2026-09-01")])

            def fetch(url):
                if url == skill_test.TICKER_URL:
                    return tickers
                return by_cik[int(re.search(r"CIK(\d+)", url).group(1))]

            called = []

            def spawn(argv, **kwargs):
                called.append(argv)

            code = skill_test.main(
                ["--seed", "5", "--n", "2", "--out", str(out), "--dry-draw"],
                fetch=fetch, spawn=spawn, now=NOW,
            )
            self.assertEqual(code, 0)
            self.assertTrue((out / "draw.json").is_file())
            self.assertFalse((out / "results.json").exists())
            self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
