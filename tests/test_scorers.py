import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import score_ai_read
import diff_runs


def _cov(name, facility="Revolver", filing="latest", kind_type="maximum",
         level=3.5, unit="ratio", reported=None):
    return {
        "passage_id": "P1", "kind": "covenant", "quote": "quote " + name,
        "name": name, "type": kind_type, "basis": "earnings", "level": level,
        "reported": reported, "unit": unit, "period_end": None,
        "facility": facility, "springing": False, "trigger": None,
        "trigger_met": "unknown", "not_reported_reason": None, "filing": filing,
    }


def _event(quote="the company breached a covenant",
           event_type="covenant_breach"):
    return {"passage_id": "P2", "kind": "event", "quote": quote,
            "event_type": event_type}


def _facility(name, commitment, drawn=10, rate_text="SOFR + 1.75%",
              maturity_date="2029-06-30"):
    return {
        "passage_id": "P3", "kind": "facility", "quote": "quote " + name,
        "name": name, "commitment": commitment, "drawn": drawn,
        "rate_text": rate_text, "maturity_date": maturity_date,
        "letters_of_credit": None, "availability": None, "unit": "millions",
    }


def _truth_rows(n=10):
    rows = [_cov("Leverage Ratio %d" % i) for i in range(1, n + 1)]
    rows.append(_event())
    return rows


def _cov_two_quote(reported=3.3):
    row = _cov("Leverage Ratio", reported=reported)
    row["reported_passage_id"] = "P4"
    row["reported_quote"] = "The reported ratio was 3.30 at year end."
    return row


def _write_json(path, obj):
    path.write_text(json.dumps(obj, indent=2, sort_keys=True), encoding="utf-8")


class ScoreTest(unittest.TestCase):
    def test_perfect_rows_pass(self):
        truth = _truth_rows()
        result = score_ai_read.score(copy.deepcopy(truth), truth)
        self.assertEqual(result["covenant_recall"], 1.0)
        self.assertEqual(result["value_match"], 1.0)
        self.assertEqual(result["missed_breach_waiver"], 0)
        self.assertTrue(result["pass"])

    def test_delete_one_covenant_recall_090_passes(self):
        truth = _truth_rows()
        kept = copy.deepcopy(truth)
        kept.pop(0)
        result = score_ai_read.score(kept, truth)
        self.assertAlmostEqual(result["covenant_recall"], 0.9)
        self.assertEqual(result["value_match"], 1.0)
        self.assertTrue(result["pass"])

    def test_delete_two_covenants_fails(self):
        truth = _truth_rows()
        kept = copy.deepcopy(truth)
        kept.pop(0)
        kept.pop(0)
        result = score_ai_read.score(kept, truth)
        self.assertAlmostEqual(result["covenant_recall"], 0.8)
        self.assertFalse(result["pass"])

    def test_flip_type_fails_value_match(self):
        truth = _truth_rows()
        kept = copy.deepcopy(truth)
        for row in kept:
            if row["kind"] == "covenant":
                row["type"] = "minimum"
                break
        result = score_ai_read.score(kept, truth)
        self.assertAlmostEqual(result["value_match"], 0.9)
        self.assertFalse(result["pass"])

    def test_flip_level_fails_value_match(self):
        truth = _truth_rows()
        kept = copy.deepcopy(truth)
        for row in kept:
            if row["kind"] == "covenant":
                row["level"] = 9.9
                break
        result = score_ai_read.score(kept, truth)
        self.assertAlmostEqual(result["value_match"], 0.9)
        self.assertFalse(result["pass"])

    def test_numbers_in_normalization_matches(self):
        truth = [_cov("Leverage Ratio", level=3.5)]
        kept = [_cov("Leverage Ratio", level="3.50x")]
        result = score_ai_read.score(kept, truth)
        self.assertEqual(result["covenant_recall"], 1.0)
        self.assertEqual(result["value_match"], 1.0)

    def test_type_mismatch_counts(self):
        truth = [_cov("Leverage Ratio", level=3.5)]
        kept = [_cov("Leverage Ratio", level="3.50x", kind_type="minimum")]
        result = score_ai_read.score(kept, truth)
        self.assertEqual(result["covenant_recall"], 1.0)
        self.assertEqual(result["value_match"], 0.0)
        self.assertFalse(result["pass"])

    def test_q3_both_quotes(self):
        truth = [_cov_two_quote()]
        raw = copy.deepcopy(truth)
        checked = {
            "kept": [],
            "set_aside": [{
                "rows_json_row": raw[0],
                "kind": "covenant",
                "reason": "reported quote not in passage",
                "quote": raw[0]["quote"],
            }],
        }
        result = score_ai_read.score(raw, truth, checked)
        self.assertEqual(result["covenant_recall"], 0.0)
        self.assertFalse(result["pass"])

    def test_two_quote_kept_counts(self):
        truth = [_cov_two_quote()]
        raw = copy.deepcopy(truth)
        checked = {"kept": [dict(raw[0], id="R1")], "set_aside": []}
        result = score_ai_read.score(raw, truth, checked)
        self.assertEqual(result["covenant_recall"], 1.0)
        self.assertEqual(result["value_match"], 1.0)
        self.assertTrue(result["pass"])

    def test_two_quote_dropped_not_counted(self):
        truth = [_cov_two_quote()]
        kept = [_cov("Leverage Ratio", reported=3.3)]
        result = score_ai_read.score(kept, truth)
        self.assertEqual(result["covenant_recall"], 0.0)

    def test_match_uses_facility_and_filing(self):
        truth = [_cov("Leverage Ratio", facility="Revolver", filing="latest")]
        kept = [_cov("Leverage Ratio", facility="Term Loan", filing="latest")]
        self.assertEqual(score_ai_read.score(kept, truth)["covenant_recall"], 0.0)
        kept = [_cov("Leverage Ratio", facility="Revolver", filing="prior")]
        self.assertEqual(score_ai_read.score(kept, truth)["covenant_recall"], 0.0)

    def test_missing_breach_event_fails(self):
        truth = _truth_rows()
        kept = [copy.deepcopy(r) for r in truth if r["kind"] != "event"]
        result = score_ai_read.score(kept, truth)
        self.assertEqual(result["missed_breach_waiver"], 1)
        self.assertFalse(result["pass"])

    def test_missing_waiver_event_counts(self):
        truth = [_event(event_type="waiver_or_amendment_for_relief")]
        result = score_ai_read.score([], truth)
        self.assertEqual(result["missed_breach_waiver"], 1)
        self.assertFalse(result["pass"])

    def test_cli_exit_codes(self):
        truth = _truth_rows()
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            good = d / "good.json"
            bad = d / "bad.json"
            src = d / "truth.json"
            _write_json(good, truth)
            _write_json(bad, [r for r in truth if r["kind"] != "event"])
            _write_json(src, truth)
            script = _HERE / "score_ai_read.py"
            ok = subprocess.run([sys.executable, str(script), str(good), str(src)],
                                capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            bad_run = subprocess.run([sys.executable, str(script), str(bad), str(src)],
                                     capture_output=True, text=True)
            self.assertEqual(bad_run.returncode, 1, bad_run.stdout + bad_run.stderr)


def _make_run(base, name, rows, verdict="approved"):
    run = base / name
    run.mkdir(parents=True, exist_ok=True)
    _write_json(run / "rows.json", {"rows": rows, "verdict": verdict})
    return run


class DiffTest(unittest.TestCase):
    def test_identical_runs_pass(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            rows = [_cov("Leverage Ratio"), _facility("Revolver", 100),
                    _event()]
            runs = [_make_run(d, "r%d" % i, copy.deepcopy(rows))
                    for i in range(3)]
            result = diff_runs.diff(runs)
            self.assertTrue(result["covenants"])
            self.assertTrue(result["ratings"])
            self.assertTrue(result["events"])
            self.assertTrue(result["verdict"])
            self.assertEqual(result["facility_overlap"], 1.0)
            self.assertTrue(result["pass"])

    def test_mutated_covenant_level_fails(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            rows = [_cov("Leverage Ratio"), _cov("Interest Cover", level=6.0)]
            runs = [_make_run(d, "r%d" % i, copy.deepcopy(rows))
                    for i in range(3)]
            runs[2] = _make_run(d, "r2", [_cov("Leverage Ratio"),
                                          _cov("Interest Cover", level=5.0)])
            result = diff_runs.diff(runs)
            self.assertFalse(result["covenants"])
            self.assertFalse(result["pass"])

    def test_mutated_verdict_fails(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            rows = [_cov("Leverage Ratio")]
            runs = [_make_run(d, "r0", copy.deepcopy(rows), "approved"),
                    _make_run(d, "r1", copy.deepcopy(rows), "declined")]
            result = diff_runs.diff(runs)
            self.assertFalse(result["verdict"])
            self.assertFalse(result["pass"])

    def _run_with_outcome(self, base, name, outcome=None, review=None, decision=True):
        run = base / name
        run.mkdir(parents=True, exist_ok=True)
        _write_json(run / "rows.json", {"rows": [_cov("Leverage Ratio")]})
        if decision:
            _write_json(run / "decision.json",
                        {"recommendation": {"outcome": outcome}})
        if review:
            (run / ("review_%s.md" % name)).write_text(
                "## 1. Recommendation\n\nOutcome by rule: %s\n" % review,
                encoding="utf-8")
        return run

    def test_verdict_from_decision_json_detected(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            runs = [self._run_with_outcome(d, "r0", "renew"),
                    self._run_with_outcome(d, "r1", "decline")]
            result = diff_runs.diff(runs)
            self.assertFalse(result["verdict"])
            self.assertFalse(result["pass"])

    def test_verdict_from_decision_json_same_passes(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            runs = [self._run_with_outcome(d, "r0", "renew"),
                    self._run_with_outcome(d, "r1", "renew")]
            result = diff_runs.diff(runs)
            self.assertTrue(result["verdict"])
            self.assertTrue(result["pass"])

    def test_verdict_from_review_md_detected(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            runs = [self._run_with_outcome(d, "r0", review="renew", decision=False),
                    self._run_with_outcome(d, "r1", review="decline", decision=False)]
            result = diff_runs.diff(runs)
            self.assertFalse(result["verdict"])
            self.assertFalse(result["pass"])

    def test_missing_verdict_raises(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            run = self._run_with_outcome(d, "r0", decision=False)
            with self.assertRaises(ValueError) as ctx:
                diff_runs.diff([run])
            self.assertIn("verdict", str(ctx.exception))

    def test_facility_overlap_at_threshold_passes(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            rows = [_facility("Facility %d" % i, 100 + i) for i in range(10)]
            runs = [_make_run(d, "r0", copy.deepcopy(rows)),
                    _make_run(d, "r1", copy.deepcopy(rows))]
            mutated = copy.deepcopy(rows)
            mutated[0]["commitment"] = 999
            runs.append(_make_run(d, "r2", mutated))
            result = diff_runs.diff(runs)
            self.assertAlmostEqual(result["facility_overlap"], 0.9)
            self.assertTrue(result["pass"])

    def test_facility_overlap_below_threshold_fails(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            rows = [_facility("Facility %d" % i, 100 + i) for i in range(5)]
            runs = [_make_run(d, "r0", copy.deepcopy(rows)),
                    _make_run(d, "r1", copy.deepcopy(rows))]
            mutated = copy.deepcopy(rows)
            mutated[0]["commitment"] = 999
            runs.append(_make_run(d, "r2", mutated))
            result = diff_runs.diff(runs)
            self.assertAlmostEqual(result["facility_overlap"], 0.8)
            self.assertFalse(result["pass"])

    def test_facility_dupes(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            a = [_facility("A", 100), _facility("A", 100), _facility("B", 200)]
            b = [_facility("A", 100), _facility("B", 200), _facility("B", 200)]
            runs = [_make_run(d, "r0", a), _make_run(d, "r1", b)]
            result = diff_runs.diff(runs)
            self.assertLess(result["facility_overlap"], 0.90)
            self.assertFalse(result["pass"])

    def test_checked_json_is_source(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            good = _make_run(d, "good", [_cov("Leverage Ratio")])
            bad = _make_run(d, "bad", [_cov("Leverage Ratio")])
            _write_json(good / "checked.json",
                        {"kept": [_cov("Leverage Ratio")], "set_aside": []})
            _write_json(bad / "checked.json",
                        {"kept": [_cov("Leverage Ratio", level=9.9)], "set_aside": []})
            result = diff_runs.diff([good, bad])
            self.assertFalse(result["covenants"])
            self.assertFalse(result["pass"])

    def test_checked_rows_ignore_synthetic_ids(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            rating = {
                "passage_id": "P5", "kind": "rating", "quote": "Rated BB+ by S&P",
                "agency": "S&P", "grade": "BB+", "what_is_rated": "credit rating",
                "date": None,
            }
            rows = [_cov("Leverage Ratio"), _cov("Interest Cover", level=6.0),
                    rating, _event()]
            runs = [_make_run(d, "r0", [], verdict="approved"),
                    _make_run(d, "r1", [], verdict="approved")]
            orders = [rows, [rows[1], rows[3], rows[2], rows[0]]]
            for run, order in zip(runs, orders):
                kept = [dict(row, id="R%d" % (i + 1)) for i, row in enumerate(order)]
                _write_json(run / "checked.json", {"kept": kept, "set_aside": []})
            result = diff_runs.diff(runs)
            self.assertTrue(result["covenants"])
            self.assertTrue(result["ratings"])
            self.assertTrue(result["events"])
            self.assertTrue(result["pass"])

    def test_verdict_colon_line_detected(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            runs = [self._run_with_outcome(d, "r0", review="renew", decision=False),
                    self._run_with_outcome(d, "r1", review="decline", decision=False)]
            for run in runs:
                review = run / ("review_%s.md" % run.name)
                review.write_text("verdict: %s\n" % (
                    "renew" if run.name == "r0" else "decline"), encoding="utf-8")
            result = diff_runs.diff(runs)
            self.assertFalse(result["verdict"])
            self.assertFalse(result["pass"])

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            rows = [_cov("Leverage Ratio"), _facility("Revolver", 100)]
            good = [_make_run(d, "good%d" % i, copy.deepcopy(rows))
                    for i in range(2)]
            bad = [_make_run(d, "bad0", copy.deepcopy(rows)),
                   _make_run(d, "bad1", [
                       _cov("Leverage Ratio", level=7.7),
                       _facility("Revolver", 100)])]
            script = _HERE / "diff_runs.py"
            ok = subprocess.run([sys.executable, str(script)] + [str(r) for r in good],
                                capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            bad_run = subprocess.run([sys.executable, str(script)] + [str(r) for r in bad],
                                     capture_output=True, text=True)
            self.assertEqual(bad_run.returncode, 1, bad_run.stdout + bad_run.stderr)


_AI04_MODELS = {
    "haiku": "claude-3-5-haiku-20241022",
    "sonnet": "claude-sonnet-4-20250514",
    "deepseek": "deepseek-chat",
}


def _write_ai04_agent(base, name, firms, drop_breach=False):
    agent = base / name
    agent.mkdir(parents=True)
    (agent / "model.txt").write_text(
        "%s 2026-11-20\n" % _AI04_MODELS[name], encoding="utf-8")
    for ticker, rows in firms.items():
        firm = agent / ticker
        firm.mkdir()
        _write_json(firm / "truth.json", rows)
        kept = copy.deepcopy(rows)
        if drop_breach:
            kept = [r for r in kept
                    if not (r.get("kind") == "event"
                            and r.get("event_type") == "covenant_breach")]
        _write_json(firm / "checked.json", {"kept": kept, "set_aside": []})
    return agent


class AI04Test(unittest.TestCase):
    def test_run_ai04(self):
        firms = {
            "F1": [_cov("Leverage Ratio"), _cov("Interest Cover"), _event()],
            "F2": [_cov("Leverage Ratio B"), _cov("Interest Cover B"),
                   _event(event_type="waiver_or_amendment_for_relief")],
            "F3": [_cov("Leverage Ratio C"), _cov("Interest Cover C"), _event()],
        }
        script = _HERE / "run_ai04.py"
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            base = root / "logs"
            for name in _AI04_MODELS:
                _write_ai04_agent(base, name, firms, drop_breach=(name == "sonnet"))
            bad_ev = root / "evidence_bad"
            bad = subprocess.run(
                [sys.executable, str(script), str(base)],
                capture_output=True, text=True,
                env=dict(os.environ, CR_EVIDENCE_DIR=str(bad_ev)))
            self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)

            shutil.rmtree(base)
            for name in _AI04_MODELS:
                _write_ai04_agent(base, name, firms)
            good_ev = root / "evidence_good"
            ok = subprocess.run(
                [sys.executable, str(script), str(base)],
                capture_output=True, text=True,
                env=dict(os.environ, CR_EVIDENCE_DIR=str(good_ev)))
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            data = json.loads((good_ev / "ai04_model_versions.json").read_text(
                encoding="utf-8"))
            agents = data["agents"]
            self.assertEqual(set(agents), set(_AI04_MODELS))
            for name, model in _AI04_MODELS.items():
                self.assertEqual(agents[name]["model"], model)
                self.assertEqual(agents[name]["date"], "2026-11-20")
                date.fromisoformat(agents[name]["date"])
            self.assertTrue(data["pass"])


if __name__ == "__main__":
    unittest.main()
