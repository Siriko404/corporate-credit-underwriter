import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TOOLS = str(_ROOT / "skills" / "credit-review" / "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import audit
from ledger import Ledger, cited_text
import render_review


class G710S5S6S9Test(unittest.TestCase):
    def test_s5_level_slot_prints_not_stated_not_reason(self):
        row = {
            "id": "R1",
            "kind": "covenant",
            "name": "maximum leverage ratio",
            "level": None,
            "reported": None,
            "not_reported_reason": "The Credit Agreement does not disclose the maximum ratio.",
            "quote": "The Credit Agreement does not disclose the maximum ratio.",
        }
        led = Ledger()
        self.assertEqual(render_review._covenant_value(row, "level", led), "not stated in filing")
        self.assertIn("does not disclose", render_review._covenant_value(row, "reported", led))

    def test_s6_planted_negative_after_marker_against_positive_source_fails(self):
        row = {"id": "R1", "kind": "covenant", "quote": "EBITDA was 100 and profit was 50."}
        led = Ledger()
        led.fig(100, 0, "[R1]", "num")
        led.fig(50, 0, "[R1]", "num")
        tampered = "- metrics: 100 [R1]-50 [R1]"
        sources = {"kept": {"R1": row}, "ledger": led.entries}
        self.assertTrue(audit.check(tampered, sources))

        row_rng = {"id": "R2", "kind": "facility", "quote": "Interest rate: 4.70-5.75%"}
        led2 = Ledger()
        line_ok = f"| Revolver | {cited_text(led2, '4.70-5.75%', '[R2]')} |"
        self.assertEqual(audit.check(line_ok, {"kept": {"R2": row_rng}, "ledger": led2.entries}), [])

    def test_s9_all_junk_kinds_and_pre_revenue_exit_2_zero_reviews_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cache = t / "cache"
            cache.mkdir()

            def _write_case(ticker, cik, name, sic, forms, rev=None):
                d = cache / ticker
                d.mkdir()
                sub = {
                    "cik": str(cik).zfill(10), "name": name, "sic": sic,
                    "filings": {"recent": {
                        "form": forms,
                        "filingDate": ["2026-02-20"] * len(forms),
                        "reportDate": ["2025-12-31"] * len(forms),
                        "accessionNumber": ["0000000001-26-000001"] * len(forms),
                        "primaryDocument": ["doc.htm"] * len(forms),
                    }},
                }
                (d / "submissions.json").write_text(json.dumps(sub), encoding="utf-8")
                cf_facts = {}
                if rev is not None:
                    cf_facts["Revenues"] = {"units": {"USD": [
                        {"start": "2025-01-01", "end": "2025-12-31", "val": rev,
                         "form": "10-K", "filed": "2026-02-20", "accn": "0000000001-26-000001"}
                    ]}}
                (d / "companyfacts.json").write_text(json.dumps({"facts": {"us-gaap": cf_facts}}), encoding="utf-8")
                (d / "0000000001-26-000001.htm").write_text("<html><body>10-K text</body></html>", encoding="utf-8")
                (cache / f"{ticker}.json").write_text(json.dumps({
                    "ticker": ticker, "cik": cik, "name": name, "as_of": "2026-11-26",
                    "tickers_entry": [cik, name, ticker, "NYSE"],
                    "submissions_file": f"{ticker}/submissions.json",
                    "companyfacts_file": f"{ticker}/companyfacts.json",
                    "latest_doc": f"{ticker}/0000000001-26-000001.htm",
                    "prior_doc": None,
                }), encoding="utf-8")

            _write_case("BNKX", 100001, "First Bank Corp", "6021", ["10-K"], rev=1000000)
            _write_case("UTLX", 100002, "Metro Electric Utility", "4911", ["10-K"], rev=1000000)
            _write_case("FGNX", 100003, "Foreign 20F Ltd", "3571", ["20-F"], rev=1000000)
            _write_case("AMBA", 100004, "Alpha Widget Inc", "3571", ["10-K"], rev=1000000)
            _write_case("AMBB", 100005, "Alpha Widget Holdings", "3571", ["10-K"], rev=1000000)
            _write_case("PREV", 100006, "PreRev Bio Inc", "2834", ["10-K"], rev=None)

            sums = []
            for p in sorted(cache.rglob("*")):
                if p.is_file() and p.name != "SHA256SUMS":
                    rel = p.relative_to(cache).as_posix()
                    h = hashlib.sha256(p.read_bytes()).hexdigest()
                    sums.append(f"{h}  {rel}")
            (cache / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")

            fetch_py = _ROOT / "skills" / "credit-review" / "tools" / "fetch.py"
            env = dict(os.environ, CREDIT_REVIEW_CACHE=str(cache))

            for label, arg in [
                ("bad_ticker", "ZZZZQX"),
                ("bank", "BNKX"),
                ("utility", "UTLX"),
                ("20f_only", "FGNX"),
                ("ambiguous_name", "Alpha Widget"),
                ("pre_revenue", "PREV"),
            ]:
                with self.subTest(kind=label):
                    proj = t / f"proj_{label}"
                    proj.mkdir()
                    proc = subprocess.run(
                        [sys.executable, str(fetch_py), arg, "--offline", "--as-of", "2026-11-26"],
                        cwd=proj, env=env, capture_output=True, text=True,
                    )
                    self.assertEqual(proc.returncode, 2, (label, proc.stdout, proc.stderr))
                    reviews = list(proj.rglob("review_*.md"))
                    self.assertEqual(reviews, [], f"unexpected review files for {label}: {reviews}")


if __name__ == "__main__":
    unittest.main()
