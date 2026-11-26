"""G115/G403: single-command per-agency driver, canonical split plan, required shared lock, dynamic Moody's window, not-linked reporting."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src"))

from crmodel import run_agency  # noqa: E402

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
                    "f1": float(notch) * 0.5 + 0.1 * (i % 2),
                    "f2": float(22 - notch) * 0.25,
                },
            })
    return rows


class RunAgencyTest(unittest.TestCase):
    def test_sp_and_moodys_write_split_plan_lock_and_results_md(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            panel = td / "panel.json"
            panel.write_text(json.dumps({
                "rows": _synth_panel("S&P") + _synth_panel("Moody's"),
            }), encoding="utf-8")
            results_md = td / "RESULTS-A.md"
            lock_dir = td / "locks"

            res_sp = run_agency.run_agency(
                "sp", panel_path=panel, out_dir=td / "sp",
                results_md=results_md, lock_dir=lock_dir,
            )
            self.assertEqual(res_sp["status"], "ok")
            self.assertTrue((td / "sp/split_plan.json").is_file())
            self.assertTrue(any(lock_dir.glob("test_read_sp_*.json")))

            # Second run must fail closed on shared lock even with different --out
            with self.assertRaises(run_agency.TestLockError):
                run_agency.run_agency(
                    "sp", panel_path=panel, out_dir=td / "sp_again",
                    results_md=results_md, lock_dir=lock_dir,
                )

            # Moody's writes dynamically computed last action date window note
            res_m = run_agency.run_agency(
                "moodys", panel_path=panel, out_dir=td / "moodys",
                results_md=results_md, lock_dir=lock_dir,
            )
            self.assertEqual(res_m["status"], "ok")
            md_text = results_md.read_text(encoding="utf-8")
            self.assertIn("## S&P", md_text)
            self.assertIn("## Moody's", md_text)
            self.assertIn("Moody's test window ends 2024-10-15", md_text)

    def test_unlinked_agency_reports_reason_never_silent(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            panel = td / "panel.json"
            panel.write_text(json.dumps({"rows": _synth_panel("Fitch", years=(2024,), per_year=2)}), encoding="utf-8")
            results_md = td / "RESULTS-A.md"
            res = run_agency.run_agency(
                "fitch", panel_path=panel, out_dir=td / "fitch",
                results_md=results_md, lock_dir=td / "locks",
            )
            self.assertEqual(res["status"], "not_linked")
            md_text = results_md.read_text(encoding="utf-8")
            self.assertIn("fitch: not linked:", md_text)


if __name__ == "__main__":
    unittest.main()
