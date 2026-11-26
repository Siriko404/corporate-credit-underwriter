"""G402 (Items 1 DEV-SPLIT, 2 ONE-SPLIT-RULE, 6 LOCK-REQUIRED)."""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src"))

from crmodel import lock as shared_lock, r2_fit, run_agency  # noqa: E402

COLS = [
    "cik", "stock_key", "filing_date", "fiscal_year", "agency", "notch",
    "missing_inputs",
    "coverage_1", "coverage_2", "coverage_3", "coverage_4",
    "op_margin", "ltd_ta", "td_ta", "size", "beta", "se",
]
NOTCHES = (2, 6, 9, 12, 15, 18, 20)


def _write_multi_year_panel_csv(
    path: Path,
    *,
    agency: str = "S&P",
    years=(2015, 2016, 2017, 2018, 2019, 2020, 2021, 2022, 2023),
    per_year: int = 110,
    poison_after_fy: int | None = None,
):
    rows = []
    for fy in years:
        for i in range(per_year):
            notch = NOTCHES[i % len(NOTCHES)]
            poison = poison_after_fy is not None and fy > poison_after_fy
            rows.append({
                "cik": f"{1000000 + i:010d}",
                "stock_key": str(20000 + i),
                "filing_date": f"{fy}-03-15",
                "fiscal_year": fy,
                "agency": agency,
                "notch": notch,
                "missing_inputs": "",
                "coverage_1": "POISON_FEATURE" if poison else float(notch) * 0.4,
                "coverage_2": float(i % 4),
                "coverage_3": 0.5,
                "coverage_4": 0.0,
                "op_margin": 0.05 + 0.02 * (i % 5),
                "ltd_ta": 0.10 + 0.03 * (i % 5),
                "td_ta": 0.15 + 0.03 * (i % 5),
                "size": 8.0 + 0.2 * (i % 10),
                "beta": 1.0 + 0.05 * (i % 3),
                "se": 0.02,
            })
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS)
        w.writeheader()
        w.writerows(rows)


class FitDevAndLockTest(unittest.TestCase):
    def test_dev_mode_uses_full_split_year_and_never_parses_test_years(self):
        """Item 1 (DEV-SPLIT): split_year=2019 is 4 years before last year (2023); no fy > 2019 is ever parsed."""
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            panel = td / "panel.csv"
            # 2015..2019 = 5 years x 110 firms = 550 train rows (>= 500), 2020..2023 = 440 test rows (>= 200)
            # So full split_year = 2019 (4 years before 2023!). Poison features on ALL years > 2019.
            _write_multi_year_panel_csv(panel, poison_after_fy=2019)
            out = td / "out_dev"
            lock_dir = td / "locks"

            parsed_fys = []
            orig_parse = r2_fit._parse_panel_row

            def spy_parse(source, agency, fy):
                parsed_fys.append(fy)
                return orig_parse(source, agency, fy)

            with mock.patch.object(r2_fit, "_parse_panel_row", side_effect=spy_parse):
                rc = r2_fit.main([
                    "--panel", str(panel),
                    "--agency", "sp",
                    "--out", str(out),
                    "--dev",
                ])

            self.assertEqual(rc, 0)
            self.assertTrue(parsed_fys, "expected dev mode to parse train rows")
            self.assertEqual(max(parsed_fys), 2019)
            self.assertTrue(all(fy <= 2019 for fy in parsed_fys))

            plan = json.loads((out / "split_plan.json").read_text(encoding="utf-8"))
            self.assertEqual(plan["split_year"], 2019)
            self.assertEqual(plan["test_years"], [2020, 2021, 2022, 2023])
            self.assertIn("2019", plan["per_year_counts"])

            md = (out / "RESULTS-A.md").read_text(encoding="utf-8")
            self.assertIn("validation, not a result", md)
            res = json.loads((out / "results_a.json").read_text(encoding="utf-8"))
            self.assertEqual(res.get("dev"), "validation, not a result")
            # Dev mode never writes or checks test-read lock
            self.assertFalse((out / "test_read.json").exists())
            self.assertFalse(lock_dir.exists())

    def test_one_split_rule_matches_between_r2_fit_and_run_agency(self):
        """Item 2 (ONE-SPLIT-RULE): r2_fit and run_agency produce the exact same split on the same panel."""
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            panel = td / "panel.csv"
            _write_multi_year_panel_csv(panel, poison_after_fy=None)
            meta = r2_fit._read_panel_meta(panel, "S&P")
            plan_fit = r2_fit.choose_split_plan(meta, "S&P")
            plan_ra = run_agency.plan_split(meta, "sp")
            self.assertEqual(plan_fit["split_year"], 2019)
            self.assertEqual(plan_ra["split_year"], plan_fit["split_year"])
            self.assertEqual(plan_ra["train_years"], plan_fit["train_years"])
            self.assertEqual(plan_ra["val_years"], plan_fit["val_years"])
            self.assertEqual(plan_ra["test_years"], plan_fit["test_years"])
            self.assertEqual(plan_ra["per_year_counts"], plan_fit["per_year_counts"])

    def test_full_run_refuses_without_lock_dir_and_blocks_second_read_across_outs(self):
        """Item 6 (LOCK-REQUIRED): full run refuses without --lock-dir; shared lock blocks second read for any --out."""
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            panel = td / "panel.csv"
            _write_multi_year_panel_csv(panel, poison_after_fy=None)
            out1 = td / "out1"
            out2 = td / "out2"
            lock_dir = td / "shared_locks"

            # Without --lock-dir: r2_fit full run refuses (exit 2)
            rc_no_lock = r2_fit.main(["--panel", str(panel), "--agency", "sp", "--out", str(out1)])
            self.assertEqual(rc_no_lock, 2)
            self.assertFalse((out1 / "test_read.json").exists())

            # Without --lock-dir: run_agency full run refuses (exit 2)
            rc_ra_no_lock = run_agency.main([
                "--agency", "sp", "--panel", str(panel),
                "--out", str(td / "ra1"), "--results-md", str(td / "RESULTS-A.md"),
            ])
            self.assertEqual(rc_ra_no_lock, 2)

            # _consume_test refuses without lock_dir
            with self.assertRaises(r2_fit.InputError):
                r2_fit._consume_test(out1, panel, "S&P", 2019, lock_dir=None)

            # First test read with shared lock_dir succeeds
            test_rows = r2_fit._consume_test(out1, panel, "S&P", 2019, lock_dir=lock_dir)
            self.assertEqual(len(test_rows), 440)
            self.assertTrue(any(lock_dir.glob("test_read_sp_*.json")))

            # Second test read with a DIFFERENT --out folder must be refused
            with self.assertRaises(r2_fit.TestAlreadyRead):
                r2_fit._consume_test(out2, panel, "S&P", 2019, lock_dir=lock_dir)

            rc_second = r2_fit.main([
                "--panel", str(panel), "--agency", "sp",
                "--out", str(out2), "--lock-dir", str(lock_dir),
            ])
            self.assertEqual(rc_second, 2)

            # Another agency on the same panel is still allowed its own one-time lock
            shared_lock.check_test_lock(lock_dir, agency="Fitch", panel_sha256=r2_fit._sha256(panel))


if __name__ == "__main__":
    unittest.main()
