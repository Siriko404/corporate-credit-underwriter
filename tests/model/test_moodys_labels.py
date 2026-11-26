"""G404 (Items 4 MOODYS-LINKS, 5 MOODYS-SERIES, 7 MOODYS-LABELS & MOODYS-WINDOW)."""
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

from crmodel import moodys_csv, r1_labels, r2_panel  # noqa: E402
from tests.model.test_moodys_17g7_headers import HEADER  # noqa: E402
from tests.model.test_r2_panel import (  # noqa: E402
    CIK1, CIK2, PERMNO1, PERMNO2, _DSF_TYPES, _companyfacts_doc,
)


def _write_17g7_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=HEADER)
        w.writeheader()
        for row in rows:
            w.writerow({k: row.get(k, "") for k in HEADER})


def _make_panel_inputs(td: Path):
    """Build minimal synthetic companyfacts, CRSP dsf, cpi, headers, ccm, compustat for CIK1 & CIK2."""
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
                "PERMNO": permno,
                "date": day,
                "SHRCD": 11.0,
                "PRC": 50.0 + (i % 5),
                "RET": "0.001" if i % 2 == 0 else "-0.0005",
                "SHROUT": 1000.0,
                "vwretd": 0.0004 if i % 2 == 0 else -0.0002,
            })
    pq.write_table(pa.Table.from_pylist(dsf_rows, schema=pa.schema(_DSF_TYPES)), dsf_dir / "CRSP_DSF_2018_Q1.parquet")

    dsf_zip = td / "dsf.zip"
    with zipfile.ZipFile(dsf_zip, "w") as zf:
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=list(_DSF_TYPES))
        w.writeheader()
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

    stock = td / "stock.parquet"
    pq.write_table(pa.Table.from_pylist([
        {"permno": PERMNO1, "namedt": "2010-01-01", "nameenddt": "", "comnam": "ALPHA MFG CORP"},
        {"permno": PERMNO2, "namedt": "2010-01-01", "nameenddt": "", "comnam": "BETA TOOLS INC"},
    ]), stock)

    return {
        "companyfacts": cf_zip, "dsf_dir": dsf_dir, "dsf_zip": dsf_zip,
        "cpi": cpi, "headers": headers, "ccm": ccm, "compustat": compustat, "stock": stock,
    }


class MoodysLabelsTest(unittest.TestCase):
    def test_organization_lt_filter_drops_instrument_program_and_short_term(self):
        rows = [
            {"rating": "Baa2", "rating_action_date": "2020-03-01", "obligor_identifier": "8001",
             "central_index_key": "1000001", "obligor_name": "Alpha Corp",
             "object_type_rated": "Organization", "rating_type": "Long Term Rating",
             "rating_sub_type": "Issuer", "rating_type_term": "Long Term", "sec_category": "Corporate"},
            {"rating": "Baa1", "rating_action_date": "2020-04-01", "obligor_identifier": "8001",
             "central_index_key": "1000001", "obligor_name": "Alpha Corp",
             "object_type_rated": "Instrument", "rating_type": "Long Term Rating",
             "rating_sub_type": "Senior Unsecured", "rating_type_term": "Long Term", "sec_category": "Corporate"},
            {"rating": "Baa2", "rating_action_date": "2020-05-01", "obligor_identifier": "8001",
             "central_index_key": "1000001", "obligor_name": "Alpha Corp",
             "object_type_rated": "Program", "rating_type": "Long Term Rating",
             "rating_sub_type": "MTN", "rating_type_term": "Long Term", "sec_category": "Corporate"},
            {"rating": "P-2", "rating_action_date": "2020-06-01", "obligor_identifier": "8001",
             "central_index_key": "1000001", "obligor_name": "Alpha Corp",
             "object_type_rated": "Organization", "rating_type": "Short Term Rating",
             "rating_sub_type": "Issuer", "rating_type_term": "Short Term", "sec_category": "Corporate"},
        ]
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "moodys.csv"
            _write_17g7_csv(p, rows)
            events = moodys_csv.parse_csvs(p)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["grade"], "Baa2")
        self.assertEqual(events[0]["action_date"], "2020-03-01")
        # Shared series rule: emitted rating_type is accepted by r2_panel._series_ok
        self.assertTrue(r2_panel._series_ok(events[0], "Moody's"))

    def test_17g7_csv_end_to_end_builds_moodys_panel_rows_and_sp_links_fail_with_reason(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            inp = _make_panel_inputs(td)
            archives = td / "archives"
            archives.mkdir()
            mcsv = td / "moodys.csv"
            _write_17g7_csv(mcsv, [
                {"rating": "Baa2", "rating_action_date": "2019-06-01", "obligor_identifier": "MDY-1001",
                 "central_index_key": CIK1, "obligor_name": "ALPHA MFG CORP",
                 "object_type_rated": "Organization", "rating_type": "Long Term Rating",
                 "rating_sub_type": "Issuer", "rating_type_term": "Long Term", "sec_category": "Corporate"},
                {"rating": "Ba1", "rating_action_date": "2019-07-01", "obligor_identifier": "MDY-1002",
                 "central_index_key": "", "obligor_name": "BETA TOOLS INC",
                 "object_type_rated": "Organization", "rating_type": "Long Term Rating",
                 "rating_sub_type": "Corporate Family", "rating_type_term": "Long Term", "sec_category": "Corporate"},
            ])
            lbl_out = td / "labels"
            rc = r1_labels.main([
                "--archives", str(archives),
                "--moodys-csv", str(mcsv),
                "--lm-header", str(inp["headers"]),
                "--ccm", str(inp["ccm"]),
                "--stocknames", str(inp["stock"]),
                "--out", str(lbl_out),
            ])
            self.assertIn(rc, (0, 3))
            self.assertTrue((lbl_out / "moodys_links.csv").is_file())
            self.assertTrue((lbl_out / "fitch_links.csv").is_file())

            # With Moody's links -> builds panel rows end to end
            panel_ok = td / "panel_ok"
            rc_p = r2_panel.main([
                "--companyfacts", str(inp["companyfacts"]),
                "--dsf-dir", str(inp["dsf_dir"]),
                "--dsf-zip", str(inp["dsf_zip"]),
                "--cpi", str(inp["cpi"]),
                "--links", str(lbl_out / "moodys_links.csv"),
                "--events", str(lbl_out / "events.csv.gz"),
                "--headers", str(inp["headers"]),
                "--ccm", str(inp["ccm"]),
                "--compustat", str(inp["compustat"]),
                "--agency", "moodys",
                "--out", str(panel_ok),
            ])
            self.assertEqual(rc_p, 0)
            with (panel_ok / "panel.csv").open(encoding="utf-8", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertGreaterEqual(len(rows), 2)
            self.assertTrue(all(r["agency"] == "Moody's" for r in rows))

            # Same Moody's events with S&P-only links -> 0 rows and explicit diagnostic reason
            sp_only = td / "sp_only_links.csv"
            with sp_only.open("w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=["obligor_id", "sp_name", "cik", "us", "sic", "match"])
                w.writeheader()
                w.writerow({"obligor_id": "SP-9999", "sp_name": "OTHER SP ENTITY", "cik": CIK1, "us": "1", "sic": "3500", "match": "exact"})
            panel_bad = td / "panel_bad"
            rc_b = r2_panel.main([
                "--companyfacts", str(inp["companyfacts"]),
                "--dsf-dir", str(inp["dsf_dir"]),
                "--dsf-zip", str(inp["dsf_zip"]),
                "--cpi", str(inp["cpi"]),
                "--links", str(sp_only),
                "--events", str(lbl_out / "events.csv.gz"),
                "--headers", str(inp["headers"]),
                "--ccm", str(inp["ccm"]),
                "--compustat", str(inp["compustat"]),
                "--agency", "moodys",
                "--out", str(panel_bad),
            ])
            self.assertEqual(rc_b, 0)
            with (panel_bad / "panel.csv").open(encoding="utf-8", newline="") as fh:
                bad_rows = list(csv.DictReader(fh))
            self.assertEqual(len(bad_rows), 0)
            timing = json.loads((panel_bad / "timing.json").read_text(encoding="utf-8"))
            self.assertIn("no_matching_agency_links", timing.get("drops", {}))
            self.assertIn("0 of", timing.get("link_diagnostic", ""))

    def test_link_fallback_order_id_then_lei_then_name(self):
        links = {
            "ID-1": "0000000001",
            "LEI:LEI2": "0000000002",
            "NAME:GAMMA CORP": "0000000003",
        }
        # id beats LEI and name
        ev1 = {"obligor_id": "ID-1", "lei": "LEI2", "obligor_name": "Gamma Corp"}
        self.assertEqual(r2_panel._resolve_event_link_key(ev1, links), "ID-1")
        # unknown id falls back to LEI before name
        ev2 = {"obligor_id": "UNKNOWN", "lei": "LEI2", "obligor_name": "Gamma Corp"}
        self.assertEqual(r2_panel._resolve_event_link_key(ev2, links), "LEI:LEI2")
        # unknown id + unknown LEI falls back to name
        ev3 = {"obligor_id": "UNKNOWN", "lei": "LEI_NONE", "obligor_name": "Gamma Corp"}
        self.assertEqual(r2_panel._resolve_event_link_key(ev3, links), "NAME:GAMMA CORP")


if __name__ == "__main__":
    unittest.main()
