"""G403 (Items 3 PIPELINE-ARGS & 8 RESULTS-A on dev): real stage parser argv validation, unmocked r1_labels -> r2_panel -> r2_fit pipeline, and dev RESULTS-A.md for all 3 agencies."""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src"))

from crmodel import r1_labels, r2_fit, r2_panel, run_agency  # noqa: E402
from tests.model.test_moodys_17g7_headers import HEADER  # noqa: E402
from tests.model.test_r2_panel import (  # noqa: E402
    CIK1, CIK2, PERMNO1, PERMNO2, _DSF_TYPES, _companyfacts_doc,
)

COLS = [
    "cik", "stock_key", "filing_date", "fiscal_year", "agency", "notch",
    "missing_inputs",
    "coverage_1", "coverage_2", "coverage_3", "coverage_4",
    "op_margin", "ltd_ta", "td_ta", "size", "beta", "se",
]
NOTCHES = (2, 6, 9, 12, 15, 18, 20)


def _write_multi_agency_panel_csv(path: Path, *, poison_after_fy: int | None = None):
    rows = []
    # S&P and Fitch: 8 years x 110 firms (split_year = 2020; test years 2021..2023)
    for agency in ("S&P", "Fitch"):
        for fy in (2016, 2017, 2018, 2019, 2020, 2021, 2022, 2023):
            for i in range(110):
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
                    "coverage_1": "POISON_TEST" if poison else float(notch) * 0.4,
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
    # Moody's: only 3 rows (below coverage minimums), last action date 2024-03-10
    for idx, day in enumerate(("2022-05-01", "2023-06-15", "2024-03-10")):
        rows.append({
            "cik": f"{2000000 + idx:010d}",
            "stock_key": str(30000 + idx),
            "filing_date": day,
            "fiscal_year": int(day[:4]),
            "agency": "Moody's",
            "notch": 9 + idx,
            "missing_inputs": "",
            "coverage_1": 3.0, "coverage_2": 1.0, "coverage_3": 0.0, "coverage_4": 0.0,
            "op_margin": 0.10, "ltd_ta": 0.25, "td_ta": 0.30, "size": 9.0, "beta": 1.0, "se": 0.02,
        })
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS)
        w.writeheader()
        w.writerows(rows)


def _make_raw_pipeline_inputs(td: Path):
    archives = td / "archives"
    archives.mkdir()
    mcsv = td / "moodys.csv"
    with mcsv.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=HEADER)
        w.writeheader()
        for cik, oid, name, grade in (
            (CIK1, "MDY-1001", "ALPHA MFG CORP", "Baa2"),
            (CIK2, "MDY-1002", "BETA TOOLS INC", "Ba1"),
        ):
            row = {k: "" for k in HEADER}
            row.update({
                "rating": grade, "rating_action_date": "2019-06-01",
                "obligor_identifier": oid, "central_index_key": cik,
                "obligor_name": name, "object_type_rated": "Organization",
                "rating_type": "Long Term Rating", "rating_sub_type": "Issuer",
                "rating_type_term": "Long Term", "sec_category": "Corporate",
            })
            w.writerow(row)

    cf_zip = td / "companyfacts.zip"
    with zipfile.ZipFile(cf_zip, "w") as zf:
        for cik in (CIK1, CIK2):
            zf.writestr(f"CIK{cik}.json", json.dumps(_companyfacts_doc(cik, [2019, 2020])))

    dsf_dir = td / "dsf_dir"
    dsf_dir.mkdir()
    days = []
    cur = dt.date(2018, 1, 2)
    while cur <= dt.date(2021, 3, 1):
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        cur += dt.timedelta(days=1)
    dsf_rows = []
    for permno in (PERMNO1, PERMNO2):
        for i, day in enumerate(days):
            dsf_rows.append({
                "PERMNO": permno, "date": day, "SHRCD": 11.0,
                "PRC": 50.0 + (i % 5), "RET": "0.001" if i % 2 == 0 else "-0.0005",
                "SHROUT": 1000.0, "vwretd": 0.0004 if i % 2 == 0 else -0.0002,
            })
    pq.write_table(
        pa.Table.from_pylist(dsf_rows, schema=pa.schema(_DSF_TYPES)),
        dsf_dir / "CRSP_DSF_2018_Q1.parquet",
    )

    dsf_zip = td / "dsf.zip"
    with zipfile.ZipFile(dsf_zip, "w") as zf:
        buf = io.StringIO()
        csv.DictWriter(buf, fieldnames=list(_DSF_TYPES)).writeheader()
        zf.writestr("empty.csv", buf.getvalue())

    cpi = td / "cpi.csv"
    with cpi.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["month", "cpi"])
        w.writerow(["2018-12", "251.2"])
        w.writerow(["2019-12", "256.9"])
        w.writerow(["2020-12", "260.5"])

    headers = td / "lm_headers.csv"
    with headers.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=[
            "cik", "filing_date", "form", "period", "name", "sic", "ba_state", "fye",
        ])
        w.writeheader()
        for cik, name in ((CIK1, "ALPHA MFG CORP"), (CIK2, "BETA TOOLS INC")):
            for fy in (2019, 2020):
                w.writerow({
                    "cik": cik, "filing_date": f"{fy + 1}-02-15", "form": "10-K",
                    "period": f"{fy}-12-31", "name": name, "sic": "3500",
                    "ba_state": "NY", "fye": "1231",
                })

    ccm = td / "ccm.parquet"
    pq.write_table(pa.Table.from_pylist([
        {"gvkey": "1", "linkprim": "P", "linktype": "LU", "lpermno": PERMNO1, "linkdt": "2010-01-01", "linkenddt": ""},
        {"gvkey": "2", "linkprim": "P", "linktype": "LU", "lpermno": PERMNO2, "linkdt": "2010-01-01", "linkenddt": ""},
    ]), ccm)

    compustat = td / "compustat.parquet"
    pq.write_table(pa.Table.from_pylist([
        {"gvkey": "1", "cik": CIK1, "datadate": "2019-12-31"},
        {"gvkey": "2", "cik": CIK2, "datadate": "2019-12-31"},
    ]), compustat)

    return {
        "archives": archives, "moodys_csv": mcsv, "companyfacts": cf_zip,
        "dsf_dir": dsf_dir, "dsf_zip": dsf_zip, "cpi": cpi,
        "lm_header": headers, "ccm": ccm, "compustat": compustat,
    }


class OnePipelineTest(unittest.TestCase):
    def test_stage_argvs_accepted_by_real_stage_parsers(self):
        """Item 3: fails if any stage argv built by run_agency is rejected by that stage's real parser."""
        l_argv = run_agency.build_labels_argv(
            out_dir="/tmp/lbl", lm_header="/tmp/h.csv", archives="/tmp/arch",
            moodys_csv_path="/tmp/m.csv", stage="link",
        )
        parsed_l = r1_labels.build_parser().parse_args(l_argv)
        self.assertEqual(parsed_l.lm_header, "/tmp/h.csv")

        p_argv = run_agency.build_panel_argv(
            agency="moodys", companyfacts="/tmp/cf.zip", dsf_dir="/tmp/dsf",
            dsf_zip="/tmp/dsf.zip", cpi="/tmp/cpi.csv", links="/tmp/lbl/moodys_links.csv",
            events="/tmp/lbl/events.csv.gz", headers="/tmp/h.csv",
            ccm="/tmp/ccm.parquet", compustat="/tmp/comp.parquet", out_dir="/tmp/pan",
        )
        parsed_p = r2_panel.build_parser().parse_args(p_argv)
        self.assertEqual(parsed_p.agency, "moodys")
        self.assertEqual(parsed_p.links, "/tmp/lbl/moodys_links.csv")

        f_argv = run_agency.build_fit_argv(
            agency="moodys", panel_path="/tmp/pan/panel.csv", out_dir="/tmp/fit",
            dev=False, lock_dir="/tmp/locks",
        )
        parsed_f = r2_fit.build_parser().parse_args(f_argv)
        self.assertEqual(parsed_f.lock_dir, "/tmp/locks")

    def test_real_end_to_end_pipeline_without_mocks(self):
        """Item 3: runs real r1_labels.main -> r2_panel.main -> r2_fit.main through run_agency.main on synthetic inputs."""
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            inp = _make_raw_pipeline_inputs(td)
            out = td / "moodys_run"
            md = td / "RESULTS-A.md"
            rc = run_agency.main([
                "--agency", "moodys",
                "--archives", str(inp["archives"]),
                "--moodys-csv", str(inp["moodys_csv"]),
                "--lm-header", str(inp["lm_header"]),
                "--companyfacts", str(inp["companyfacts"]),
                "--dsf-dir", str(inp["dsf_dir"]),
                "--dsf-zip", str(inp["dsf_zip"]),
                "--cpi", str(inp["cpi"]),
                "--ccm", str(inp["ccm"]),
                "--compustat", str(inp["compustat"]),
                "--out", str(out),
                "--results-md", str(md),
                "--dev",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue((out / "labels" / "moodys_links.csv").is_file())
            self.assertTrue((out / "labels" / "events.csv.gz").is_file())
            self.assertTrue((out / "panel" / "panel.csv").is_file())
            with (out / "panel" / "panel.csv").open(encoding="utf-8", newline="") as fh:
                panel_rows = list(csv.DictReader(fh))
            self.assertGreaterEqual(len(panel_rows), 2)
            self.assertTrue((out / "split_plan.json").is_file())
            md_text = md.read_text(encoding="utf-8")
            self.assertIn("validation, not a result", md_text)
            self.assertIn("moodys: not linked:", md_text)
            self.assertIn("Moody's test window ends 2019-06-01", md_text)

    def test_dev_mode_all_three_agencies_writes_results_a_md(self):
        """Item 8: dev mode through one command for sp, moodys, fitch on synthetic panel."""
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            panel = td / "panel.csv"
            # Poison ALL test years > 2020 (split_year=2020); dev mode must never parse them
            _write_multi_agency_panel_csv(panel, poison_after_fy=2020)
            results_md = td / "RESULTS-A.md"
            lock_dir = td / "locks"

            for ag in ("sp", "moodys", "fitch"):
                rc = run_agency.main([
                    "--agency", ag,
                    "--panel", str(panel),
                    "--out", str(td / ag),
                    "--results-md", str(results_md),
                    "--dev",
                ])
                self.assertEqual(rc, 0, f"{ag} dev run failed")

            md = results_md.read_text(encoding="utf-8")
            self.assertIn("validation, not a result", md)
            self.assertIn("## S&P", md)
            self.assertIn("## Moody's", md)
            self.assertIn("## Fitch", md)
            self.assertIn("moodys: not linked:", md)
            self.assertIn("Moody's test window ends 2024-03-10", md)
            self.assertFalse(lock_dir.exists())


if __name__ == "__main__":
    unittest.main()
