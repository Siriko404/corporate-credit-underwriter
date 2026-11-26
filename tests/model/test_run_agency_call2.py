"""G209/G403: real oprobit fit, validation-only selection, required shared test lock, and vwretd report-only."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src"))

from crmodel import lock as shared_lock, run_agency  # noqa: E402

_NOTCHES = (2, 6, 9, 12, 15, 18, 20)


def _synth_panel(agency: str, years=(2017, 2018, 2019, 2020, 2021, 2022, 2023, 2024), per_year=110):
    rows = []
    for fy in years:
        for i in range(per_year):
            notch = _NOTCHES[i % len(_NOTCHES)]
            rows.append({
                "agency": agency,
                "cik": f"{1000000 + i:010d}",
                "fy": fy,
                "filed": f"{fy}-10-15",
                "notch": notch,
                "features": {
                    "f1": float(notch) * 0.5 + 0.05 * (i % 3),
                    "f2": float(22 - notch) * 0.25,
                    "market_ret": 0.01 * (i % 5),
                },
            })
    return rows


class RunAgencyCall2Test(unittest.TestCase):
    def test_item12_real_oprobit_no_fallback_scorer_and_val_selection(self):
        # _fit_simple_model fallback must be completely removed
        self.assertFalse(hasattr(run_agency, "_fit_simple_model"))
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            panel = td / "panel.json"
            panel.write_text(json.dumps({"rows": _synth_panel("S&P")}), encoding="utf-8")
            md = td / "RESULTS-A.md"
            lock_dir = td / "locks"
            res = run_agency.run_agency(
                "sp", panel_path=panel, out_dir=td / "sp",
                results_md=md, lock_dir=lock_dir,
            )
            self.assertEqual(res["status"], "ok")
            self.assertIn("oprobit", res["models_fitted"])
            self.assertIn("oprobit", res["val_scores"])
            self.assertTrue((td / "sp/split_plan.json").is_file())
            self.assertTrue(any(lock_dir.glob("test_read_sp_*.json")))
            # Shared lock module must block a second read
            panel_hash = run_agency._file_sha256(panel)
            with self.assertRaises(shared_lock.TestLockError):
                shared_lock.check_test_lock(lock_dir, agency="S&P", panel_sha256=panel_hash)

    def test_item19_vwretd_check_trip_reports_unavailable_and_continues(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            panel = td / "panel.json"
            panel.write_text(json.dumps({"rows": _synth_panel("Fitch")}), encoding="utf-8")
            md = td / "RESULTS-A.md"
            # Simulate r1_market returning exit 3 (vwretd vs msi threshold tripped)
            res = run_agency.run_agency(
                "fitch", panel_path=panel, out_dir=td / "fitch",
                results_md=md, lock_dir=td / "locks",
                market_check_fn=lambda: 3,
            )
            self.assertEqual(res["status"], "ok")
            self.assertFalse(res["market_covariate_available"])
            md_text = md.read_text(encoding="utf-8")
            self.assertIn(run_agency.MARKET_UNAVAILABLE_NOTE, md_text)


if __name__ == "__main__":
    unittest.main()
