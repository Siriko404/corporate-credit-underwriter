"""Panel and Set 1 input runner tests on synthetic companyfacts and CRSP data."""
import csv
import gzip
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError:
    raise unittest.SkipTest("pyarrow absent")

_ROOT = Path(__file__).resolve().parents[2]
for _part in ("src", "skills/credit-review/tools"):
    _path = str(_ROOT / _part)
    if _path not in sys.path:
        sys.path.insert(0, _path)

from crmodel import features, r2_panel

CIK1 = "0000001001"
CIK2 = "0000001002"
CIK3 = "0000001003"
CIK4 = "0000001004"
PERMNO1, PERMNO2, PERMNO3 = 10001, 10002, 10003

_HDR_FIELDS = ["cik", "filing_date", "form", "period", "name", "sic", "ba_state", "fye"]
_LINK_FIELDS = ["obligor_id", "sp_name", "cik", "us", "sic", "match"]
_EVENT_FIELDS = [
    "agency", "sec_class", "obligor_name", "obligor_id", "lei", "rating",
    "action_date", "action_class", "rating_type", "rating_subtype", "rating_term",
]
_DSF_TYPES = {
    "PERMNO": pa.int64(),
    "date": pa.string(),
    "SHRCD": pa.float64(),
    "PRC": pa.float64(),
    "RET": pa.string(),
    "SHROUT": pa.float64(),
    "vwretd": pa.float64(),
}


def _values(cik, fy, interest=None):
    base = {
        CIK1: {"revenue": 800, "operating_income": 80, "dep_amort": 20,
               "interest_expense": 10, "total_assets": 1000,
               "debt_noncurrent": 200, "debt_current": 50, "short_term_borrowings": 50},
        CIK2: {"revenue": 600, "operating_income": 60, "dep_amort": 15,
               "interest_expense": 12, "total_assets": 900,
               "debt_noncurrent": 180, "debt_current": 40, "short_term_borrowings": 30},
        CIK3: {"revenue": 500, "operating_income": 50, "dep_amort": 10,
               "interest_expense": 11, "total_assets": 800,
               "debt_noncurrent": 160, "debt_current": 35, "short_term_borrowings": 25},
    }
    base = base.get(cik, base[CIK3])
    offset = fy - 2017
    out = dict(base)
    out["revenue"] = base["revenue"] + 200 * offset
    out["operating_income"] = base["operating_income"] + 20 * offset
    out["interest_expense"] = base["interest_expense"] + (5 if cik == CIK1 else 2) * offset
    if cik == CIK1 and fy == 2019:
        out["interest_expense"] = 30
    out["total_assets"] = base["total_assets"] + 100 * offset
    if interest is not None:
        out["interest_expense"] = interest
    return out


def _add_fact(doc, accn, filed, tag, unit, value, end, start=None):
    entry = {
        "val": value, "end": end, "accn": accn, "fy": int(end[:4]),
        "fp": "FY", "form": "10-K", "filed": filed,
    }
    if start:
        entry["start"] = start
    units = doc["facts"].setdefault("us-gaap", {}).setdefault(tag, {}).setdefault("units", {})
    units.setdefault(unit, []).append(entry)


def _companyfacts_doc(cik, years):
    doc = {"cik": int(cik), "entityName": "SYNTH " + cik, "facts": {}}
    for fy in years:
        accn = "%s-%d" % (cik, fy)
        filed = date(fy + 1, 2, 15).isoformat()
        end = date(fy, 12, 31).isoformat()
        values = _values(cik, fy)
        balanced = {
            "Assets": values["total_assets"],
            "LongTermDebtNoncurrent": values["debt_noncurrent"],
            "LongTermDebtCurrent": values["debt_current"],
            "ShortTermBorrowings": values["short_term_borrowings"],
        }
        flows = {
            "Revenues": values["revenue"],
            "OperatingIncomeLoss": values["operating_income"],
            "DepreciationAndAmortization": values["dep_amort"],
            "InterestExpense": values["interest_expense"],
        }
        for tag, value in balanced.items():
            _add_fact(doc, accn, filed, tag, "USD", value, end)
        for tag, value in flows.items():
            _add_fact(doc, accn, filed, tag, "USD", value, end, end[:4] + "-01-01")
        for prior in (fy - 1, fy - 2):
            pvalues = _values(cik, prior)
            for tag, key in (
                ("Revenues", "revenue"),
                ("OperatingIncomeLoss", "operating_income"),
                ("DepreciationAndAmortization", "dep_amort"),
                ("InterestExpense", "interest_expense"),
            ):
                value = pvalues[key]
                if cik == CIK1 and fy == 2019 and prior == 2018 and tag == "InterestExpense":
                    value = 999
                _add_fact(doc, accn, filed, tag, "USD", value,
                          date(prior, 12, 31).isoformat(), date(prior, 1, 1).isoformat())
        if fy > min(years):
            pvalues = _values(cik, fy - 1)
            for tag, key in (
                ("Assets", "total_assets"),
                ("LongTermDebtNoncurrent", "debt_noncurrent"),
                ("LongTermDebtCurrent", "debt_current"),
                ("ShortTermBorrowings", "short_term_borrowings"),
            ):
                _add_fact(doc, accn, filed, tag, "USD", pvalues[key],
                          date(fy - 1, 12, 31).isoformat())
    return doc


def _write_csv(path, fields, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fields})


def _write_parquet(path, fields, rows):
    arrays = {key: [row.get(key) for row in rows] for key in fields}
    pq.write_table(pa.table(arrays), str(path))


def _market_rows(specs):
    rows = []
    for permno, start, end, prc, shrout in specs:
        day = start
        while day <= end:
            market = 0.001 + (day.toordinal() % 9) * 0.0005
            rows.append({
                "PERMNO": int(permno), "date": day.isoformat(), "SHRCD": 10.0,
                "PRC": float(prc), "RET": repr(2 * market + 0.0005),
                "SHROUT": float(shrout), "vwretd": float(market),
            })
            day += timedelta(days=1)
    return rows


class Fixture:
    def __init__(self, root):
        self.root = Path(root)
        self.out = self.root / "out"
        self.companyfacts = self.root / "companyfacts.zip"
        self.cpi = self.root / "cpi.csv"
        self.links = self.root / "links.csv"
        self.events = self.root / "events.csv.gz"
        self.headers = self.root / "headers.csv"
        self.ccm = self.root / "ccm.parquet"
        self.compustat = self.root / "compustat.csv"
        self.dsf_dir = self.root / "dsf"
        self.dsf_dir.mkdir(parents=True)
        self.dsf_zip = self.root / "dsf.zip"
        self._build_companyfacts()
        self._build_headers()
        self._build_links()
        self._build_events()
        self._build_ccm()
        self._build_cpi()
        self._build_market()

    def _build_companyfacts(self):
        docs = {
            CIK1: _companyfacts_doc(CIK1, [2015, 2016, 2017, 2018, 2019]),
            CIK2: _companyfacts_doc(CIK2, [2013, 2014, 2015, 2016]),
            CIK3: _companyfacts_doc(CIK3, [2012, 2013, 2014, 2015]),
            CIK4: _companyfacts_doc(CIK4, [2018]),
        }
        with zipfile.ZipFile(str(self.companyfacts), "w") as archive:
            for cik, doc in docs.items():
                archive.writestr("CIK%s.json" % cik, json.dumps(doc))

    def _build_headers(self):
        rows = [
            {"cik": CIK1, "filing_date": "2019-02-15", "form": "10-K",
             "period": "2018-12-31", "name": "ALPHA CORP", "sic": "3559",
             "ba_state": "DE", "fye": "1231"},
            {"cik": CIK1, "filing_date": "2020-02-15", "form": "10-K",
             "period": "2019-12-31", "name": "ALPHA CORP", "sic": "3559",
             "ba_state": "DE", "fye": "1231"},
            {"cik": CIK1, "filing_date": "2019-03-01", "form": "10-K/A",
             "period": "2018-12-31", "name": "ALPHA CORP", "sic": "3559",
             "ba_state": "DE", "fye": "1231"},
            {"cik": CIK2, "filing_date": "2017-02-15", "form": "10-K",
             "period": "2016-12-31", "name": "BETA CORP", "sic": "3711",
             "ba_state": "CA", "fye": "1231"},
            {"cik": CIK3, "filing_date": "2016-02-15", "form": "10-K",
             "period": "2015-12-31", "name": "GAMMA CORP", "sic": "7370",
             "ba_state": "NY", "fye": "1231"},
        ]
        _write_csv(self.headers, _HDR_FIELDS, rows)

    def _build_links(self):
        rows = [
            {"obligor_id": "OB1", "sp_name": "ALPHA CORP", "cik": CIK1,
             "us": "1", "sic": "3559", "match": "exact"},
            {"obligor_id": "OB2", "sp_name": "BETA CORP", "cik": CIK2,
             "us": "1", "sic": "3711", "match": "exact"},
            {"obligor_id": "OB3", "sp_name": "GAMMA CORP", "cik": CIK3,
             "us": "1", "sic": "7370", "match": "exact"},
        ]
        _write_csv(self.links, _LINK_FIELDS, rows)

    def _build_events(self):
        def event(oid, name, grade, when, subtype="Local Currency LT"):
            return {
                "agency": "S&P", "sec_class": "Corporate", "obligor_name": name,
                "obligor_id": oid, "lei": "", "rating": grade,
                "action_date": when, "action_class": "UP",
                "rating_type": "Issuer Credit Rating", "rating_subtype": subtype,
                "rating_term": "Long Term",
            }
        rows = [
            event("OB1", "ALPHA CORP", "BBB", "2017-01-01"),
            event("OB1", "ALPHA CORP", "BBB+", "2018-06-01"),
            event("OB1", "ALPHA CORP", "AA", "2020-02-14", "Local Currency LT"),
            event("OB1", "ALPHA CORP", "A-", "2020-02-15"),
            event("OB1", "ALPHA CORP", "AAA", "2020-02-16"),
            event("OB2", "BETA CORP", "BBB", "2016-12-01"),
            event("OB3", "GAMMA CORP", "BB+", "2015-12-01"),
        ]
        with gzip.open(str(self.events), "wt", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=_EVENT_FIELDS)
            writer.writeheader()
            writer.writerows(rows)

    def _build_ccm(self):
        ccm = []
        comp = []
        for cik, gvkey, permno in (
            (CIK1, 1001, PERMNO1), (CIK2, 1002, PERMNO2), (CIK3, 1003, PERMNO3)
        ):
            ccm.append({"gvkey": gvkey, "linkprim": "P", "linktype": "LU",
                        "lpermno": permno, "linkdt": "2010-01-01",
                        "linkenddt": ""})
            comp.append({"cik": cik, "gvkey": gvkey})
        _write_parquet(self.ccm, ["gvkey", "linkprim", "linktype", "lpermno",
                                  "linkdt", "linkenddt"], ccm)
        _write_csv(self.compustat, ["cik", "gvkey"], comp)

    def _build_cpi(self):
        rows = [
            {"month": "2015-12", "cpi": "100"},
            {"month": "2016-12", "cpi": "200"},
            {"month": "2017-12", "cpi": "220"},
            {"month": "2018-12", "cpi": "240"},
            {"month": "2019-12", "cpi": "250"},
        ]
        _write_csv(self.cpi, ["month", "cpi"], rows)

    def _build_market(self):
        specs = [
            (PERMNO1, date(2018, 1, 1), date(2019, 12, 31), 10, 100),
            (PERMNO2, date(2016, 1, 1), date(2016, 12, 31), 20, 50),
            (PERMNO3, date(2015, 9, 23), date(2015, 12, 31), 30, 10),
            (99999, date(2018, 1, 1), date(2019, 12, 31), 5, 10),
        ]
        rows = _market_rows(specs)
        self.market_total = len(rows)
        self.market_needed = sum(1 for row in rows if row["PERMNO"] in
                                 (PERMNO1, PERMNO2, PERMNO3))
        parquet = {
            "CRSP_DSF_2018_Q1.parquet": [r for r in rows if r["date"][:4] == "2018"],
            "CRSP_DSF_2016_Q1.parquet": [r for r in rows if r["date"][:4] == "2016"],
            "CRSP_DSF_2015_Q1.parquet": [r for r in rows if r["date"][:4] == "2015"],
        }
        for name, part in parquet.items():
            _write_parquet(self.dsf_dir / name, list(_DSF_TYPES), part)
        with zipfile.ZipFile(str(self.dsf_zip), "w") as archive:
            import io
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(list(_DSF_TYPES))
            for row in rows:
                if row["date"][:4] == "2019":
                    writer.writerow([row[key] for key in _DSF_TYPES])
            archive.writestr("dsf.csv", buf.getvalue())

    def args(self, extra=()):
        return [
            "--companyfacts", str(self.companyfacts), "--dsf-dir", str(self.dsf_dir),
            "--dsf-zip", str(self.dsf_zip), "--cpi", str(self.cpi),
            "--links", str(self.links), "--events", str(self.events),
            "--headers", str(self.headers), "--ccm", str(self.ccm),
            "--compustat", str(self.compustat), "--agency", "sp",
            "--out", str(self.out), *extra,
        ]

    def run(self, extra=()):
        return r2_panel.main(self.args(extra))

    def panel(self, out=None):
        path = Path(out or self.out) / "panel.csv"
        with open(path, newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    def timing(self, out=None):
        return json.loads((Path(out or self.out) / "timing.json").read_text(encoding="utf-8"))


class R2PanelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fx = Fixture(self.tmp.name)

    def _rows(self):
        return {(row["cik"], row["filing_date"]): row for row in self.fx.panel()}

    def test_panel_rows_notch_and_first_filed(self):
        self.assertEqual(self.fx.run(), 0)
        rows = self._rows()
        self.assertEqual(set(rows), {
            (CIK1, "2019-02-15"), (CIK1, "2020-02-15"),
            (CIK2, "2017-02-15"), (CIK3, "2016-02-15"),
        })
        expected = {
            (CIK1, "2019-02-15"): ("2018", PERMNO1, "8"),
            (CIK1, "2020-02-15"): ("2019", PERMNO1, "7"),
            (CIK2, "2017-02-15"): ("2016", PERMNO2, "9"),
            (CIK3, "2016-02-15"): ("2015", PERMNO3, "11"),
        }
        for key, (fy, permno, notch) in expected.items():
            row = rows[key]
            self.assertEqual((row["fiscal_year"], row["stock_key"], row["agency"], row["notch"]),
                             (fy, str(permno), "S&P", notch))
        first = rows[(CIK1, "2019-02-15")]
        self.assertAlmostEqual(float(first["coverage_1"]), 5.0, places=9)
        self.assertAlmostEqual(float(first["coverage_2"]), 4.888888888888889, places=9)
        self.assertEqual(first["n_years"], "3")
        latest = rows[(CIK1, "2020-02-15")]
        self.assertEqual(latest["n_years"], "3")
        self.assertAlmostEqual(float(latest["coverage_2"]), 2.2222222222222223, places=9)

        rules = r2_panel._tag_rules()
        doc = r2_panel.read_companyfacts(self.fx.companyfacts, [CIK1])[CIK1]
        snaps = r2_panel.build_snapshots(doc, rules, PERMNO1)
        original = {snap["fy"]: snap for snap in snaps}[2018]
        self.assertEqual(features.flat(original["rows"])["interest_expense"], 15)
        self.assertEqual(original["filed"].isoformat(), "2019-02-15")

    def test_market_inputs_hand_checked(self):
        self.assertEqual(self.fx.run(), 0)
        rows = self._rows()
        latest = rows[(CIK1, "2020-02-15")]
        self.assertAlmostEqual(float(latest["size"]), math.log(4.0), places=12)
        self.assertAlmostEqual(float(latest["beta"]), 1.0, places=9)
        self.assertEqual((latest["missing_size"], latest["missing_beta"],
                          latest["missing_se"]), ("0", "0", "0"))
        beta = rows[(CIK2, "2017-02-15")]
        self.assertAlmostEqual(float(beta["size"]), math.log(5.0), places=12)
        self.assertAlmostEqual(float(beta["beta"]), 1.0, places=9)
        short = rows[(CIK3, "2016-02-15")]
        self.assertAlmostEqual(float(short["size"]), math.log(3.0), places=12)
        self.assertEqual(short["beta"], "")
        self.assertEqual(short["se"], "")
        self.assertEqual((short["missing_size"], short["missing_beta"],
                          short["missing_se"]), ("0", "1", "1"))
        self.assertIn("beta", short["missing_inputs"].split(";"))

        rules = r2_panel._tag_rules()
        doc = r2_panel.read_companyfacts(self.fx.companyfacts, [CIK1])[CIK1]
        snaps = r2_panel.build_snapshots(doc, rules, PERMNO1)
        history = [
            dict(features.flat(snap["rows"]), fy=snap["fy"], fy_end=snap["fy_end"])
            for snap in snaps if snap["fy"] <= 2019
        ][-3:]
        stocks, index, _ = r2_panel.load_market(
            self.fx.dsf_dir, self.fx.dsf_zip, [PERMNO1],
            date(2018, 1, 1), date(2019, 12, 31))
        raw = features.set1(history, {
            "stocks": stocks, "index": index, "cpi": {2019: 250.0}})
        self.assertAlmostEqual(raw["size"], math.log(4.0), places=12)
        self.assertAlmostEqual(raw["beta"], 2.0, places=9)
        self.assertAlmostEqual(raw["se"], 0.0, places=12)

    def test_slice_reproducible_and_ciks_file(self):
        one = Path(self.tmp.name) / "slice-one"
        two = Path(self.tmp.name) / "slice-two"
        extra = ["--slice", "2", "--seed", "17"]
        self.assertEqual(self.fx.run(extra + ["--out", str(one)]), 0)
        self.assertEqual(self.fx.run(extra + ["--out", str(two)]), 0)
        first = self.fx.panel(one)
        second = self.fx.panel(two)
        self.assertEqual(first, second)
        self.assertEqual(len({row["cik"] for row in first}), 2)
        picked = Path(self.tmp.name) / "picked.txt"
        picked.write_text(CIK2 + "\n", encoding="utf-8")
        chosen = Path(self.tmp.name) / "chosen"
        self.assertEqual(self.fx.run(["--ciks", str(picked), "--out", str(chosen)]), 0)
        self.assertEqual({row["cik"] for row in self.fx.panel(chosen)}, {CIK2})
        self.assertEqual(self.fx.timing(chosen)["companyfacts_read"]["rows"], 1)

    def test_timing_keys_and_streaming_scope(self):
        self.assertEqual(self.fx.run(), 0)
        timing = self.fx.timing()
        self.assertEqual(set(timing), {
            "links", "filings", "companyfacts_read", "market_inputs",
            "features", "write",
        })
        for stage in timing.values():
            self.assertEqual(set(stage), {"rows", "seconds"})
            self.assertIsInstance(stage["rows"], int)
            self.assertGreaterEqual(stage["rows"], 0)
            self.assertGreaterEqual(stage["seconds"], 0.0)
        self.assertEqual(timing["companyfacts_read"]["rows"], 3)
        self.assertEqual(timing["filings"]["rows"], 4)
        self.assertEqual(timing["market_inputs"]["rows"], self.fx.market_needed)
        self.assertLess(timing["market_inputs"]["rows"], self.fx.market_total)
        self.assertEqual(timing["features"]["rows"], len(self.fx.panel()))
        self.assertEqual(timing["write"]["rows"], len(self.fx.panel()))

    def test_module_cli(self):
        env = dict(os.environ)
        pp = [str(_ROOT / "src")]
        if env.get("PYTHONPATH"):
            pp.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(pp)
        proc = subprocess.run(
            [sys.executable, "-m", "crmodel.r2_panel"] + self.fx.args(("--slice", "1")),
            env=env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len({row["cik"] for row in self.fx.panel()}), 1)


if __name__ == "__main__":
    unittest.main()
