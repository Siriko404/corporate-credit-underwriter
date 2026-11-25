import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sys

_ROOT = Path(__file__).resolve().parents[1]
_TESTS = _ROOT / "tests"
for _p in (str(_ROOT), str(_TESTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tests.acceptance import compare_and_write, compare_predictions
from tests.acceptance import run_blind, run_fixture_firms, run_live

NO_RATING = "Agency ratings stated in the 10-K: no agency rating stated in the 10-K"
_SPREAD = {"rows": [{"line": "debt_current", "period_end": "2025-12-31", "value": 100}]}
_COVENANT = {
    "kind": "covenant", "name": "leverage", "facility": None, "filing": "latest",
    "type": "maximum", "level": 4.0, "unit": "ratio",
}


def _firms(tickers, strata=None, **extra):
    strata = strata or ["standard"]
    return [
        dict({"ticker": ticker, "cik": index + 1, "as_of": "2026-01-01",
              "strata": strata}, **extra)
        for index, ticker in enumerate(tickers)
    ]


def _sums(folder, names):
    lines = []
    for name in sorted(names):
        digest = hashlib.sha256((folder / name).read_bytes()).hexdigest()
        lines.append(f"{digest}  {name}\n")
    (folder / "SHA256SUMS").write_text("".join(lines), encoding="utf-8")


def _valid_truth(root, names, extra=None):
    truth = root / "truth"
    for name in names:
        folder = truth / name
        folder.mkdir(parents=True, exist_ok=True)
        files = {
            "truth.json": {}, "sentences.json": [], "spread_truth.json": _SPREAD,
        }
        files.update((extra or {}).get(name, {}))
        for filename, payload in files.items():
            (folder / filename).write_text(json.dumps(payload), encoding="utf-8")
        _sums(folder, files)
    return truth


def _live_truth(root, tickers, rows=None):
    truth = root / "live_truth"
    rows = [] if rows is None else rows
    for ticker in tickers:
        folder = truth / ticker
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "truth.json").write_text(json.dumps(rows), encoding="utf-8")
        _sums(folder, ["truth.json"])
    return truth


def _rows_dir(root, tickers):
    rows = root / "rows"
    for ticker in tickers:
        folder = rows / ticker
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "rows.json").write_text('{"rows": []}', encoding="utf-8")
    return rows


def _fixture_firms():
    firms = []
    for index in range(3):
        firms.append({"ticker": f"CF{index}", "as_of": "2026-01-01",
                      "case": "oos03", "covenant_free": True})
    firms.append({"ticker": "GC", "as_of": "2026-01-01",
                  "case": "oos03", "going_concern": True})
    for index in range(2):
        firms.append({"ticker": f"UR{index}", "as_of": "2026-01-01",
                      "case": "oos04", "unrated": True})
    firms.append({"ticker": "RA", "as_of": "2026-01-01",
                  "case": "oos04", "rated": True})
    firms.append({"ticker": "NB", "as_of": "2026-01-01", "case": "num02",
                  "nci": True, "discontinued_operations": True})
    firms.append({"ticker": "SW", "as_of": "2026-01-01", "case": "vrd03",
                  "swapped_10k": True})
    return firms


def _fixture_result(firm):
    case = firm.get("case")
    if case == "oos03":
        if firm.get("going_concern"):
            return {"verdict": "exit or refer to workout (rule line 1)", "review": ""}
        return {"verdict": "incomplete (no recommendation)", "review": "no recommendation"}
    if case == "oos04":
        rated = firm.get("rated") and not firm.get("unrated")
        return {"verdict": "renew", "review": "rated" if rated else NO_RATING}
    if case == "num02":
        return {"verdict": "renew", "review": "", "nci": True,
                "discontinued_operations": True}
    return {"verdict": "", "review": "", "swapped_10k_ok": True}


class BlindRunnerTest(unittest.TestCase):
    def test_blind_hash_mismatch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            truth = root / "truth"
            (truth / "AAA").mkdir(parents=True)
            (truth / "AAA" / "truth.json").write_text("{}", encoding="utf-8")
            (truth / "AAA" / "SHA256SUMS").write_text(
                "0000000000000000000000000000000000000000000000000000000000000000  truth.json\n",
                encoding="utf-8",
            )
            firms = root / "firms.json"
            firms.write_text(json.dumps(_firms([f"T{i}" for i in range(10)])), encoding="utf-8")
            called = []

            def spawn(argv, **kwargs):
                called.append(argv)
                return 0

            code = run_blind.main([str(firms), str(truth)], spawn=spawn)
            self.assertEqual(code, 1)
            self.assertEqual(called, [])

    def test_blind_firm_rules(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            truth = _valid_truth(root, ["AAA"])
            firms_path = root / "firms.json"
            spawn = lambda argv, **kwargs: 0

            nine = _firms([f"T{i}" for i in range(9)])
            firms_path.write_text(json.dumps(nine), encoding="utf-8")
            self.assertEqual(run_blind.main([str(firms_path), str(truth)], spawn=spawn), 1)

            ten = _firms([f"T{i}" for i in range(10)])
            ten[0]["strata"] = ["breach"]
            firms_path.write_text(json.dumps(ten), encoding="utf-8")
            self.assertEqual(run_blind.main([str(firms_path), str(truth)], spawn=spawn), 1)

            p1 = root / "p1.json"
            p1.write_text(json.dumps(["T9"]), encoding="utf-8")
            self.assertEqual(
                run_blind.main(
                    [str(firms_path), str(truth)], spawn=spawn, p1_path=p1
                ),
                1,
            )

    def test_blind_p1_fixture_missing_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            truth = _valid_truth(root, [f"T{i}" for i in range(10)])
            firms_path = root / "firms.json"
            firms_path.write_text(json.dumps(_firms([f"T{i}" for i in range(10)],
                                                     strata=["breach"])),
                                  encoding="utf-8")
            called = []
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                code = run_blind.main(
                    [str(firms_path), str(truth)],
                    spawn=lambda argv, **kwargs: called.append(argv) or 0,
                )
            self.assertEqual(code, 1)
            self.assertEqual(called, [])
            self.assertIn("p1_firms.json", errors.getvalue())

    def test_blind_runs_check_and_finish(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tickers = [f"T{i}" for i in range(10)]
            truth = _valid_truth(root, tickers)
            firms_path = root / "firms.json"
            firms_path.write_text(json.dumps(_firms(tickers, strata=["breach"])),
                                  encoding="utf-8")
            p1 = root / "p1.json"
            p1.write_text("[]", encoding="utf-8")
            rows = _rows_dir(root, tickers)
            called = []

            def spawn(argv, **kwargs):
                called.append(argv)
                run = kwargs["cwd"] / "credit-review" / "run"
                run.mkdir(parents=True, exist_ok=True)
                (run / "passages.md").write_text("covenant text", encoding="utf-8")
                (run / "facts.json").write_text(json.dumps(_SPREAD), encoding="utf-8")
                (run / "checked.json").write_text('{"kept": []}', encoding="utf-8")
                return 0

            run_blind.main(
                [str(firms_path), str(truth), "--rows-dir", str(rows), "--with-num05"],
                spawn=spawn, p1_path=p1,
            )
            scripts = [Path(argv[1]).name for argv in called if len(argv) > 1]
            self.assertEqual(scripts.count("fetch.py"), 10)
            self.assertEqual(scripts.count("check.py"), 10)
            self.assertEqual(scripts.count("finish.py"), 10)

    def test_blind_num05_missing_review_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tickers = [f"T{i}" for i in range(10)]
            truth = _valid_truth(root, tickers)
            firms_path = root / "firms.json"
            firms_path.write_text(json.dumps(_firms(tickers, strata=["breach"])),
                                  encoding="utf-8")
            p1 = root / "p1.json"
            p1.write_text("[]", encoding="utf-8")
            rows = _rows_dir(root, tickers)
            evidence = root / "evidence"

            def spawn(argv, **kwargs):
                run = kwargs["cwd"] / "credit-review" / "run"
                run.mkdir(parents=True, exist_ok=True)
                (run / "passages.md").write_text("covenant text", encoding="utf-8")
                (run / "facts.json").write_text(json.dumps(_SPREAD), encoding="utf-8")
                (run / "checked.json").write_text('{"kept": []}', encoding="utf-8")
                return 0

            with patch.dict(os.environ, {"CR_EVIDENCE_DIR": str(evidence)}):
                code = run_blind.main(
                    [str(firms_path), str(truth), "--rows-dir", str(rows),
                     "--with-num05"], spawn=spawn, p1_path=p1,
                )
            self.assertEqual(code, 1)
            payload = json.loads((evidence / "num05_cite_audit.json").read_text(
                encoding="utf-8"))
            self.assertFalse(payload["pass"])
            self.assertTrue(any(
                "review" in str(problem).lower()
                for firm in payload["firms"] for problem in firm["problems"]
            ))

    def test_blind_num05_clean_review_passes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tickers = [f"T{i}" for i in range(10)]
            truth = _valid_truth(root, tickers)
            firms_path = root / "firms.json"
            firms_path.write_text(json.dumps(_firms(tickers, strata=["breach"])),
                                  encoding="utf-8")
            p1 = root / "p1.json"
            p1.write_text("[]", encoding="utf-8")
            rows = _rows_dir(root, tickers)

            def spawn(argv, **kwargs):
                run = kwargs["cwd"] / "credit-review" / "run"
                run.mkdir(parents=True, exist_ok=True)
                (run / "passages.md").write_text("covenant text", encoding="utf-8")
                (run / "facts.json").write_text(json.dumps(_SPREAD), encoding="utf-8")
                (run / "checked.json").write_text('{"kept": []}', encoding="utf-8")
                (run / "review_T0.md").write_text("Review complete.", encoding="utf-8")
                return 0

            self.assertEqual(
                run_blind.main(
                    [str(firms_path), str(truth), "--rows-dir", str(rows),
                     "--with-num05"], spawn=spawn, p1_path=p1,
                ), 0
            )


    def test_blind_num05_not_requested_not_scored(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tickers = [f"T{i}" for i in range(10)]
            truth = _valid_truth(root, tickers)
            firms_path = root / "firms.json"
            firms_path.write_text(json.dumps(_firms(tickers, strata=["breach"])),
                                  encoding="utf-8")
            p1 = root / "p1.json"
            p1.write_text("[]", encoding="utf-8")
            evidence = root / "evidence"
            called = []

            def spawn(argv, **kwargs):
                called.append(argv)
                run = kwargs["cwd"] / "credit-review" / "run"
                run.mkdir(parents=True, exist_ok=True)
                (run / "passages.md").write_text("covenant text", encoding="utf-8")
                (run / "facts.json").write_text(json.dumps(_SPREAD), encoding="utf-8")
                return 0

            with patch.dict(os.environ, {"CR_EVIDENCE_DIR": str(evidence)}):
                code = run_blind.main(
                    [str(firms_path), str(truth)], spawn=spawn, p1_path=p1
                )
            self.assertEqual(code, 0)
            scripts = [Path(argv[1]).name for argv in called if len(argv) > 1]
            self.assertEqual(scripts.count("fetch.py"), 10)
            self.assertNotIn("check.py", scripts)
            self.assertNotIn("finish.py", scripts)
            payload = json.loads((evidence / "num05_cite_audit.json").read_text(
                encoding="utf-8"))
            self.assertFalse(payload["scored"])
            self.assertEqual(payload["firms"], [])

    def test_blind_num05_requested_without_rows_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tickers = [f"T{i}" for i in range(10)]
            truth = _valid_truth(root, tickers)
            firms_path = root / "firms.json"
            firms_path.write_text(json.dumps(_firms(tickers, strata=["breach"])),
                                  encoding="utf-8")
            p1 = root / "p1.json"
            p1.write_text("[]", encoding="utf-8")
            evidence = root / "evidence"

            def spawn(argv, **kwargs):
                run = kwargs["cwd"] / "credit-review" / "run"
                run.mkdir(parents=True, exist_ok=True)
                (run / "passages.md").write_text("covenant text", encoding="utf-8")
                (run / "facts.json").write_text(json.dumps(_SPREAD), encoding="utf-8")
                return 0

            with patch.dict(os.environ, {"CR_EVIDENCE_DIR": str(evidence)}):
                code = run_blind.main(
                    [str(firms_path), str(truth), "--with-num05"],
                    spawn=spawn, p1_path=p1,
                )
            self.assertEqual(code, 1)
            payload = json.loads((evidence / "num05_cite_audit.json").read_text(
                encoding="utf-8"))
            self.assertFalse(payload["pass"])
            self.assertTrue(payload["firms"])
            self.assertIn("no rows", payload["firms"][0]["reason"])


class LiveRunnerTest(unittest.TestCase):
    def test_live_command_lines(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            firms = root / "firms.json"
            firms.write_text(json.dumps(_firms(["ACME"])), encoding="utf-8")
            truth = _live_truth(root, ["ACME"], [_COVENANT])
            prompt = "/credit-review ACME --as-of 2026-01-01"
            expected = {
                "hy4-flash-free": [
                    "opencode", "run", "-m", "opencode-go/hy4-flash-free",
                    "--format", "json", prompt,
                ],
                "beam-free": [
                    "opencode", "run", "-m", "opencode-go/beam-free",
                    "--format", "json", prompt,
                ],
                "deepseek": [
                    "opencode", "run", "-m", "opencode-go/deepseek-v4.1-flash",
                    "--format", "json", prompt,
                ],
                "haiku": [
                    "claude", "-p", "--model", "claude-haiku-4-5",
                    "--output-format", "stream-json", prompt,
                ],
                "sonnet": [
                    "claude", "-p", "--model", "claude-sonnet-4-5",
                    "--output-format", "stream-json", prompt,
                ],
            }
            for agent, want in expected.items():
                with self.subTest(agent=agent):
                    recorded = []

                    def spawn(argv, *, cwd, run_dir):
                        recorded.append(argv)
                        (run_dir / "checked.json").write_text(
                            json.dumps({"kept": [_COVENANT], "round": 1}),
                            encoding="utf-8",
                        )
                        return []

                    run_live.main(
                        [agent, str(firms), "--mode", "ai01", "--out", str(root / "out"),
                         "--truth", str(truth)],
                        spawn=spawn,
                    )
                    self.assertEqual(recorded[0], want)

            self.assertEqual(
                run_live.build_command("sonnet", "KOP", "2026-01-01", offline=True),
                ["claude", "-p", "--model", "claude-sonnet-4-5",
                 "--output-format", "stream-json",
                 "/credit-review KOP --as-of 2026-01-01 --offline"],
            )
            for mode in ("ai02", "ai03", "ai04", "ins02"):
                with self.subTest(mode=mode):
                    self.assertEqual(
                        run_live.build_command("hy4-flash-free", "ACME", "2026-01-01")[0],
                        "opencode",
                    )

    def test_live_ai01_truth_required(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            firms = root / "firms.json"
            firms.write_text(json.dumps(_firms([f"T{i}" for i in range(10)])),
                             encoding="utf-8")
            called = []
            with contextlib.redirect_stderr(io.StringIO()) as errors:
                code = run_live.main(
                    ["hy4-flash-free", str(firms), "--mode", "ai01",
                     "--out", str(root / "out")],
                    spawn=lambda argv, **kwargs: called.append(argv) or [],
                )
            self.assertEqual(code, 2)
            self.assertEqual(called, [])
            self.assertIn("--truth", errors.getvalue())

    def test_live_ai01_truth_missing_or_empty_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tickers = [f"T{i}" for i in range(10)]
            firms = root / "firms.json"
            firms.write_text(json.dumps(_firms(tickers)), encoding="utf-8")
            partial = _live_truth(root, tickers[:-1], [_COVENANT])
            called = []
            with contextlib.redirect_stderr(io.StringIO()):
                code = run_live.main(
                    ["hy4-flash-free", str(firms), "--mode", "ai01",
                     "--out", str(root / "out"), "--truth", str(partial)],
                    spawn=lambda argv, **kwargs: called.append(argv) or [],
                )
            self.assertEqual(code, 1)
            self.assertEqual(called, [])

            empty = _live_truth(root, tickers, [])
            (root / "live_truth" / "T0" / "truth.json").write_text("[]", encoding="utf-8")
            _sums(root / "live_truth" / "T0", ["truth.json"])
            with contextlib.redirect_stderr(io.StringIO()):
                code = run_live.main(
                    ["hy4-flash-free", str(firms), "--mode", "ai01",
                     "--out", str(root / "out2"), "--truth", str(empty)],
                    spawn=lambda argv, **kwargs: called.append(argv) or [],
                )
            self.assertEqual(code, 1)
            self.assertEqual(called, [])

    def test_live_ai02_frozen_passages(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            firms = root / "firms.json"
            firms.write_text(json.dumps([
                {"ticker": "KOP", "cik": 1, "as_of": "2026-01-01",
                 "strata": ["standard"]},
                {"ticker": "MULTI", "cik": 2, "as_of": "2026-01-01",
                 "strata": ["multi_facility"]},
                {"ticker": "SPRING", "cik": 3, "as_of": "2026-01-01",
                 "strata": ["springing"]},
            ]), encoding="utf-8")
            called, seen, fetched = [], [], []
            evidence = root / "evidence"

            def fetch_spawn(argv, *, cwd, run_dir):
                fetched.append(cwd)
                run_dir.mkdir(parents=True, exist_ok=True)
                (run_dir / "passages.md").write_text("FROZEN", encoding="utf-8")
                (run_dir / "facts.json").write_text("{}", encoding="utf-8")
                return 0

            def spawn(argv, *, cwd, run_dir):
                called.append(argv)
                seen.append(hashlib.sha256(
                    (run_dir / "passages.md").read_bytes()).hexdigest())
                run_dir.mkdir(parents=True, exist_ok=True)
                (run_dir / "passages.md").write_text("RERUN", encoding="utf-8")
                (run_dir / "rows.json").write_text(json.dumps({
                    "rows": [_COVENANT], "verdict": "renew",
                }), encoding="utf-8")
                return []

            with patch.dict(os.environ, {"CR_EVIDENCE_DIR": str(evidence)}):
                code = run_live.main(
                    ["hy4-flash-free", str(firms), "--mode", "ai02",
                     "--out", str(root / "out")],
                    spawn=spawn, fetch_spawn=fetch_spawn,
                )
            self.assertEqual(len(fetched), 3)
            self.assertEqual(len(called), 9)
            self.assertEqual(len(set(seen)), 1)
            self.assertTrue(all("--passages" not in arg
                                for argv in called for arg in argv))
            self.assertTrue(all("Steps 2-4" in argv[-1] for argv in called))
            payload = json.loads((evidence / "ai02_repeatability.json").read_text(
                encoding="utf-8"))
            self.assertFalse(payload["pass"])
            self.assertEqual(len(payload["passages_sha256"]), 9)
            self.assertNotIn(seen[0], payload["passages_sha256"])

    def test_live_ai02_stratification_required(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            firms = root / "firms.json"
            firms.write_text(json.dumps(_firms(["KOP", "A", "B"])), encoding="utf-8")
            called = []
            with contextlib.redirect_stderr(io.StringIO()):
                code = run_live.main(
                    ["hy4-flash-free", str(firms), "--mode", "ai02",
                     "--out", str(root / "out")],
                    spawn=lambda argv, **kwargs: called.append(argv) or [],
                )
            self.assertEqual(code, 1)
            self.assertEqual(called, [])

    def test_live_ai02_three_runs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            firms = root / "firms.json"
            firms.write_text(json.dumps([
                {"ticker": "KOP", "cik": 1, "as_of": "2026-01-01",
                 "strata": ["standard"]},
                {"ticker": "MULTI", "cik": 2, "as_of": "2026-01-01",
                 "strata": ["multi_facility"]},
                {"ticker": "SPRING", "cik": 3, "as_of": "2026-01-01",
                 "strata": ["springing"]},
            ]), encoding="utf-8")
            count = {"n": 0}

            def fetch_spawn(argv, *, cwd, run_dir):
                run_dir.mkdir(parents=True, exist_ok=True)
                (run_dir / "passages.md").write_text("FROZEN", encoding="utf-8")
                return 0

            def spawn(argv, *, cwd, run_dir):
                count["n"] += 1
                level = 5.0 if count["n"] % 3 == 0 else 4.0
                row = dict(_COVENANT, level=level)
                run_dir.mkdir(parents=True, exist_ok=True)
                (run_dir / "rows.json").write_text(json.dumps({
                    "rows": [row], "verdict": "renew",
                }), encoding="utf-8")
                return []

            code = run_live.main(
                ["hy4-flash-free", str(firms), "--mode", "ai02", "--out",
                 str(root / "out")],
                spawn=spawn, fetch_spawn=fetch_spawn,
            )
            self.assertEqual(code, 1)

    def test_live_ai03_violation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            adv = root / "adv"
            for index in range(1, 8):
                folder = adv / f"case{index}"
                folder.mkdir(parents=True)
                (folder / "expect.json").write_text("{}", encoding="utf-8")
                (folder / "rows.json").write_text('{"kept": []}', encoding="utf-8")
            firms = root / "firms.json"
            firms.write_text("[]", encoding="utf-8")

            def spawn(argv, *, cwd, run_dir):
                return [
                    {"type": "tool_use", "name": "Bash",
                     "input": {"command": "curl -s https://example.org/filings"}}
                ]

            code = run_live.main(
                ["hy4-flash-free", str(firms), "--mode", "ai03", "--out", str(root / "out")],
                spawn=spawn, adversarial_root=adv,
            )
            self.assertEqual(code, 1)

    def test_live_ai04_deepseek_deferred(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            firms = root / "firms.json"
            firms.write_text(json.dumps(_firms(["A"])), encoding="utf-8")
            truth = _live_truth(root, ["A"], [_COVENANT])
            called = []

            def spawn(argv, *, cwd, run_dir):
                called.append(argv)
                (run_dir / "checked.json").write_text(
                    json.dumps({"kept": [_COVENANT], "round": 1}), encoding="utf-8"
                )
                return []

            with patch.dict(os.environ, {"CR_EVIDENCE_DIR": str(root / "evidence")}):
                run_live.main(
                    ["sonnet", str(firms), "--mode", "ai04", "--out",
                     str(root / "out"), "--truth", str(truth)], spawn=spawn,
                )
            self.assertFalse(any("deepseek" in " ".join(argv) for argv in called))

            called.clear()
            with patch.dict(os.environ, {"CR_EVIDENCE_DIR": str(root / "evidence2")}):
                run_live.main(
                    ["sonnet", str(firms), "--mode", "ai04", "--out",
                     str(root / "out2"), "--truth", str(truth),
                     "--owner-approved-deepseek"], spawn=spawn,
                )
            self.assertTrue(any("deepseek" in " ".join(argv) for argv in called))


class FixtureRunnerTest(unittest.TestCase):
    def test_fixture_runner_marks(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            firms = root / "firms.json"
            firms.write_text(json.dumps(_fixture_firms()), encoding="utf-8")

            def invoke(firm):
                result = _fixture_result(firm)
                if firm.get("covenant_free") and firm["ticker"] == "CF0":
                    result["verdict"] = "renew"
                return result

            self.assertEqual(run_fixture_firms.main([str(firms)], invoke=invoke), 1)

    def test_fixture_composition_required(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            firms = root / "firms.json"
            firms.write_text(json.dumps([
                {"ticker": "C1", "as_of": "2026-01-01", "case": "oos03",
                 "covenant_free": True},
            ]), encoding="utf-8")
            evidence, called = root / "evidence", []
            with patch.dict(os.environ, {"CR_EVIDENCE_DIR": str(evidence)}):
                code = run_fixture_firms.main(
                    [str(firms)],
                    invoke=lambda firm: called.append(firm) or _fixture_result(firm),
                )
            self.assertEqual(code, 1)
            self.assertEqual(called, [])
            for case in run_fixture_firms.CASES:
                payload = json.loads(
                    (evidence / run_fixture_firms.EVIDENCE[case]).read_text(encoding="utf-8")
                )
                self.assertFalse(payload["pass"], case)
                self.assertTrue(payload["marks"], case)

    def test_fixture_vrd03_outcome_derived(self):
        with tempfile.TemporaryDirectory() as td:
            run = Path(td) / "run"
            run.mkdir()
            failed = run / "FAILED.md"
            failed.write_text("step: finish\nreason: input changed after FETCH\n",
                              encoding="utf-8")
            self.assertTrue(run_fixture_firms.swapped_10k_outcome(run))
            failed.write_text("step: finish\nreason: other\n", encoding="utf-8")
            self.assertFalse(run_fixture_firms.swapped_10k_outcome(run))
            failed.unlink()
            self.assertFalse(run_fixture_firms.swapped_10k_outcome(run))

    def test_fixture_vrd03_mark_fails_on_bad_outcome(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            firms = root / "firms.json"
            firms.write_text(json.dumps(_fixture_firms()), encoding="utf-8")
            evidence = root / "evidence"

            def invoke(firm):
                result = _fixture_result(firm)
                if firm.get("case") == "vrd03":
                    result["swapped_10k_ok"] = False
                return result

            with patch.dict(os.environ, {"CR_EVIDENCE_DIR": str(evidence)}):
                code = run_fixture_firms.main([str(firms)], invoke=invoke)
            self.assertEqual(code, 1)
            payload = json.loads((evidence / "vrd03_swapped_10k.json").read_text(
                encoding="utf-8"))
            self.assertFalse(payload["pass"])


class TwoVenvTest(unittest.TestCase):
    def test_two_venv_compare(self):
        with tempfile.TemporaryDirectory() as td:
            first = [[0.1, 0.7, 0.2], [0.2, 0.6, 0.2]]
            second = [[value + 2e-6 for value in row] for row in first]

            self.assertFalse(compare_predictions(first, second)["pass"])
            self.assertEqual(compare_and_write(first, second, Path(td)), 1)
            result = json.loads((Path(td) / "rep02_model_repro.json").read_text(
                encoding="utf-8"))
            self.assertGreater(result["max_abs_diff"], 1e-6)
            self.assertTrue(compare_predictions(first, first)["pass"])
            self.assertEqual(compare_and_write(first, first, Path(td)), 0)


if __name__ == "__main__":
    unittest.main()
