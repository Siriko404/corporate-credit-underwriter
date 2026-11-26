"""A final AF4 (Overseer Amendment 4): grade from the bulk SEC companyfacts with the training snapshot code.

Synthetic data only. Covers: the covered fiscal year's own first-filed 10-K (non-calendar style: latest filing
outside the licensed window), the true no-licensed-data reason, the different reason for a linked and priced
filer with no covered filing, and median fill with a stated line for a filer that reports no debt.
"""
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for p in (str(_ROOT / "src"), str(_ROOT / "skills" / "credit-review" / "tools"), str(_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from crmodel import grade_cli, infer, r2_fit  # noqa: E402
from tests.model import test_af_set1_bar_runtime as af1  # noqa: E402
import model_gate  # noqa: E402
from tests.acceptance import skill_test  # noqa: E402

LINKED = "0009000001"      # linked to stock 80001 in af1._prices
UNLINKED = "0009000777"


def _fact(val, end, start, accn, filed, fy):
    out = {"val": val, "end": end, "accn": accn, "filed": filed, "form": "10-K", "fy": fy, "fp": "FY"}
    if start:
        out["start"] = start
    return out


def _doc(cik, years, debt=True):
    """10-K per fiscal year (end Sept 30), each filed by its own accession, with one prior-year comparative."""
    tags = {}
    def add(tag, fact):
        tags.setdefault(tag, {"units": {"USD": []}})["units"]["USD"].append(fact)
    for fy in years:
        accn, filed = f"0000000000-{fy % 100:02d}-000001", f"{fy}-11-15"
        for k, y in enumerate((fy, fy - 1)):
            end, start = f"{y}-09-30", f"{y - 1}-10-01"
            scale = 1.0 + 0.05 * (y - 2020)
            add("Assets", _fact(1500e6 * scale, end, None, accn, filed, fy))
            add("Revenues", _fact(900e6 * scale, end, start, accn, filed, fy))
            add("OperatingIncomeLoss", _fact(120e6 * scale, end, start, accn, filed, fy))
            add("InterestExpense", _fact(20e6, end, start, accn, filed, fy))
            add("DepreciationDepletionAndAmortization", _fact(30e6, end, start, accn, filed, fy))
            add("Liabilities", _fact(800e6 * scale, end, None, accn, filed, fy))
            add("StockholdersEquity", _fact(700e6 * scale, end, None, accn, filed, fy))
            if debt:
                add("LongTermDebtNoncurrent", _fact(400e6, end, None, accn, filed, fy))
                add("LongTermDebtCurrent", _fact(50e6, end, None, accn, filed, fy))
    return {"cik": int(cik), "entityName": "Synthetic", "facts": {"us-gaap": tags}}


class GradeBulkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        af1._panel(t / "panel.csv")
        af1._prices(t / "prices")
        cls.prices = t / "prices"
        cls.out = t / "fit"
        assert r2_fit.main(["--panel", str(t / "panel.csv"), "--agency", "sp", "--out", str(cls.out),
                            "--input-set", "set1", "--lock-dir", str(t / "lock")]) == 0
        means = json.loads((cls.out / "fy_means.json").read_text())
        means["2024"] = {"beta": 1.1, "se": 0.019}
        (cls.out / "fy_means.json").write_text(json.dumps(means))
        cls.zips = {}
        for name, docs in {"full": {LINKED: _doc(LINKED, (2023, 2024, 2025))},
                           "late": {LINKED: _doc(LINKED, (2025,))},
                           "nodebt": {LINKED: _doc(LINKED, (2023, 2024, 2025), debt=False)},
                           "unlinked": {UNLINKED: _doc(UNLINKED, (2023, 2024, 2025))}}.items():
            path = t / f"{name}.zip"
            with zipfile.ZipFile(path, "w") as z:
                for cik, doc in docs.items():
                    z.writestr(f"CIK{cik}.json", json.dumps(doc))
            cls.zips[name] = path

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _grade(self, zip_name, cik):
        env = {"CREDIT_REVIEW_PRICE_DIR": str(self.prices)}
        meta = {"cik": int(cik), "latest_fy_end": "2025-09-30"}
        return infer.grade_bulk(meta, self.out, env, self.zips[zip_name])

    def test_latest_filing_outside_window_graded_from_covered_year(self):
        out = self._grade("full", LINKED)
        self.assertEqual(out["state"], "graded", out)
        self.assertIn("as of FY2024 (licensed market data ends 2024-12-30)", out["lines"][0])

    def test_unlinked_gets_true_no_licensed_reason(self):
        out = self._grade("unlinked", UNLINKED)
        self.assertEqual(out["state"], "no price")
        self.assertEqual(out["reason"], "no licensed market data for any fiscal year to 2024")

    def test_linked_priced_without_covered_filing_gets_other_reason_and_fails_check(self):
        out = self._grade("late", LINKED)
        self.assertEqual(out["state"], "no price")
        self.assertTrue(out["reason"].startswith("no first-filed 10-K for a fiscal year the licensed"), out)
        line = model_gate._dispatch(grade_cli.sanitize_response(out), {"latest_fy_end": "2025-09-30"})["lines"][0]
        self.assertNotIn(skill_test._NO_LICENSED_PREFIX, line)

    def test_no_debt_filer_graded_with_stated_median_fill(self):
        out = self._grade("nodebt", LINKED)
        self.assertEqual(out["state"], "graded", out)
        text = "\n".join(out["lines"])
        self.assertIn("imputed td_ta with training median", text)
        self.assertIn("imputed ltd_ta with training median", text)

    def test_cli_uses_bulk_file_not_facts(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp, mp = Path(tmp) / "facts.json", Path(tmp) / "meta.json"
            fp.write_text(json.dumps({"fy_end": "2025-09-30", "rows": []}))   # empty fetched facts
            mp.write_text(json.dumps({"cik": int(LINKED), "latest_fy_end": "2025-09-30"}))
            out = grade_cli.run_grade(fp, mp, self.out, self.prices, self.zips["full"])
            self.assertEqual(out["state"], "graded", out)


if __name__ == "__main__":
    unittest.main()
