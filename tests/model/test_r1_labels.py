"""Tests for the R1 rating-labels runner: synthetic archives, headers and CRSP links."""
import csv
import gzip
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

try:
    import numpy
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError:
    raise unittest.SkipTest("model deps absent")

_ROOT = Path(__file__).resolve().parents[2]
for _part in ("src", "skills/credit-review/tools"):
    _path = str(_ROOT / _part)
    if _path not in sys.path:
        sys.path.insert(0, _path)

from crmodel import ratings_parser, r1_labels, split
from tests.model.synth import ratings_xml

_HDR = [
    "cd_central_index_key", "cd_company_conformed_name", "filing_date",
    "form", "fiscal_year", "cd_standard_industrial_classification",
]
_CCM = ["gvkey", "linkprim", "linktype", "lpermno", "linkdt", "linkenddt"]
_STOCK = ["permno", "namedt", "nameenddt", "comnam", "ticker", "ncusip",
          "siccd", "shrcd"]


def _rating(oid, name, grade, when, agency, cik="", **over):
    if agency == "Moody's":
        base = {"rating_type": "LT Corporate Family Ratings", "rating_subtype": "",
                "sec_class": "Corporate", "rating_term": "Long Term"}
    elif agency == "Fitch":
        base = {"rating_type": "Long Term Issuer Default Rating", "rating_subtype": "",
                "sec_class": "Corporate", "rating_term": "Long Term"}
    else:
        base = {"rating_type": "Issuer Credit Rating", "rating_subtype": "Local Currency LT",
                "sec_class": "Corporate", "rating_term": "Long Term"}
    base.update(obligor_id=oid, name=name, cik=cik, grade=grade, action_date=when)
    base.update(over)
    return base


def _header(cik, name, filed, fy=None, form="10-K", sic="7370"):
    return {
        "cd_central_index_key": cik,
        "cd_company_conformed_name": name,
        "filing_date": filed,
        "form": form,
        "fiscal_year": "" if fy is None else str(fy),
        "cd_standard_industrial_classification": sic,
    }


def _write_csv(path, fields, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fields})


def _write_parquet(path, fields, rows):
    table = pa.table({key: [row.get(key) for row in rows] for key in fields})
    pq.write_table(table, str(path))


def _archive(root, subdir, rows, as_zip=False, extra=None):
    folder = root / subdir
    folder.mkdir(parents=True, exist_ok=True)
    agency = "Moody's" if "mood" in subdir.lower() else (
        "Fitch" if "fitch" in subdir.lower() else "S&P")
    payload = ratings_xml(agency, rows)
    if not as_zip:
        (folder / "ratings.xml").write_bytes(payload)
        return folder / "ratings.xml"
    path = folder / "history.zip"
    with zipfile.ZipFile(str(path), "w") as zf:
        zf.writestr("part1.xml", payload)
        zf.writestr("notes.txt", b"not xml")
        zf.writestr("part2.xml", ratings_xml(agency, extra or []))
    return path


class R1LabelsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.archives = self.root / "archives"
        self.archives.mkdir()
        self.header = self.root / "headers.csv"
        self.ccm = self.root / "ccm.parquet"
        self.stock = self.root / "stocknames.parquet"
        self.out = self.root / "out"

    def _write(self, headers=None, ccm=None, stock=None, compustat=None):
        _write_csv(self.header, _HDR, headers or [])
        _write_parquet(self.ccm, _CCM, ccm or [])
        _write_parquet(self.stock, _STOCK, stock or [])
        comp = None
        if compustat is not None:
            comp = self.root / "compustat.csv"
            _write_csv(comp, ["cik", "gvkey"], compustat)
        return comp

    def _run(self, compustat=None):
        argv = [
            "--archives", str(self.archives), "--lm-header", str(self.header),
            "--ccm", str(self.ccm), "--stocknames", str(self.stock),
            "--out", str(self.out),
        ]
        if compustat is not None:
            argv += ["--compustat", str(compustat)]
        return r1_labels.main(argv)

    def _labels(self):
        with open(self.out / "labels.csv", newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    def _counts(self):
        import json
        return json.loads((self.out / "counts.json").read_text(encoding="utf-8"))

    def _split(self):
        import json
        return json.loads((self.out / "split.json").read_text(encoding="utf-8"))

    def _permnos(self):
        import json
        return json.loads((self.out / "cik_permno.json").read_text(encoding="utf-8"))

    def test_parse_archives_zip_and_xml_all_agencies(self):
        _archive(self.archives, "spglobal", [
            _rating("A", "ALPHA MFG CORP", "BBB+", "2020-01-15", "S&P", cik="1000000001"),
        ], as_zip=True, extra=[
            _rating("B", "BETA INDUSTRIES INC", "A-", "2020-02-15", "S&P",
                    cik="1000000002"),
        ])
        _archive(self.archives, "moodys", [
            _rating("C", "GAMMA CO", "Baa1", "2020-03-15", "Moody's", cik="1000000003"),
        ])
        _archive(self.archives, "fitch corp", [
            _rating("D", "DELTA LTD", "BB-", "2020-04-15", "Fitch", cik="1000000004"),
        ])
        rows = r1_labels.parse_archives(self.archives)
        by_agency = {}
        for row in rows:
            by_agency.setdefault(row["agency"], []).append(row)
        self.assertEqual(sorted(by_agency), ["Fitch", "Moody's", "S&P"])
        self.assertEqual([r["obligor_id"] for r in by_agency["S&P"]], ["A", "B"])
        self.assertEqual([r["obligor_id"] for r in by_agency["Moody's"]], ["C"])
        self.assertEqual([r["obligor_id"] for r in by_agency["Fitch"]], ["D"])
        self.assertEqual(by_agency["Moody's"][0]["notch"], 8)
        self.assertEqual(by_agency["S&P"][0]["series"], "Issuer Credit Rating")
        self.assertEqual([r["seq"] for r in rows], list(range(len(rows))))

    def test_detect_agency_from_filename_prefix(self):
        self.assertEqual(r1_labels._detect_agency("SP-Corporate-2020.zip"), "S&P")
        self.assertEqual(r1_labels._detect_agency("Fitch_Ratings-2020.zip"), "Fitch")
        self.assertEqual(r1_labels._detect_agency("xbrl100-obligor-2020.zip"), "Moody's")
        self.assertEqual(r1_labels._detect_agency("notes.txt"), "")

    def test_row_cik_then_name_link_methods(self):
        _archive(self.archives, "sp", [
            _rating("A", "ALPHA MFG CORP", "BBB+", "2020-01-15", "S&P", cik="1000000001"),
            _rating("B", "BETA INDUSTRIES INC", "A-", "2020-01-15", "S&P"),
            _rating("C", "UNKNOWN FIRM", "A-", "2020-01-15", "S&P"),
        ])
        headers = [
            _header("1000000001", "ALPHA MFG CORP", "2020-03-01", 2020),
            _header("1000000002", "BETA INDUSTRIES INC", "2020-03-01", 2020),
        ]
        self._write(headers)
        ratings = r1_labels.parse_archives(self.archives)
        parsed_headers = r1_labels.load_headers(self.header)
        linked, methods = r1_labels.link_ciks(ratings, parsed_headers)
        self.assertEqual(linked, {"A": "1000000001", "B": "1000000002"})
        self.assertEqual(methods, {"A": "row", "B": "name"})

    def test_permno_compustat_path_and_ambiguity(self):
        _archive(self.archives, "sp", [
            _rating("A", "ALPHA MFG CORP", "BBB+", "2020-01-15", "S&P", cik="1000000001"),
            _rating("B", "BETA INDUSTRIES INC", "A-", "2020-01-15", "S&P", cik="1000000002"),
        ])
        headers = [
            _header("1000000001", "ALPHA MFG CORP", "2020-03-01", 2020),
            _header("1000000002", "BETA INDUSTRIES INC", "2020-03-01", 2020),
        ]
        ccm = [
            {"gvkey": 1001, "linkprim": "P", "linktype": "LU", "lpermno": 20001,
             "linkdt": "2019-01-01", "linkenddt": ""},
            {"gvkey": 1002, "linkprim": "C", "linktype": "LC", "lpermno": 20002,
             "linkdt": "2019-01-01", "linkenddt": "2021-01-01"},
            {"gvkey": 1002, "linkprim": "P", "linktype": "LU", "lpermno": 20003,
             "linkdt": "2019-01-01", "linkenddt": ""},
            {"gvkey": 1002, "linkprim": "P", "linktype": "LU", "lpermno": 20004,
             "linkdt": "2022-01-01", "linkenddt": ""},
            {"gvkey": 1003, "linkprim": "N", "linktype": "LU", "lpermno": 20005,
             "linkdt": "2019-01-01", "linkenddt": ""},
        ]
        comp = self._write(headers, ccm, [{"permno": 20001}],
                           [{"cik": "1000000001", "gvkey": 1001},
                            {"cik": "1000000002", "gvkey": 1002}])
        self._run(comp)
        self.assertEqual(self._permnos(), {"1000000001": "20001"})
        methods = self._counts()["methods"]
        self.assertEqual(methods["permno"]["compustat"], 1)
        self.assertEqual(methods["permno"]["ambiguous"], 1)
        self.assertEqual(methods["permno"]["name"], 0)

    def test_permno_name_path_and_ambiguity(self):
        _archive(self.archives, "sp", [
            _rating("A", "ALPHA MFG CORP", "BBB+", "2020-01-15", "S&P", cik="1000000001"),
            _rating("B", "BETA INDUSTRIES INC", "A-", "2020-01-15", "S&P", cik="1000000002"),
        ])
        headers = [
            _header("1000000001", "ALPHA MFG CORP", "2020-03-01", 2020),
            _header("1000000002", "BETA INDUSTRIES INC", "2020-03-01", 2020),
        ]
        stock = [
            {"permno": 30001, "namedt": "2019-01-01", "nameenddt": "",
             "comnam": "ALPHA MFG CORP"},
            {"permno": 30002, "namedt": "2019-01-01", "nameenddt": "2021-01-01",
             "comnam": "BETA INDUSTRIES INC"},
            {"permno": 30003, "namedt": "2019-01-01", "nameenddt": "",
             "comnam": "BETA INDUSTRIES INC"},
            {"permno": 30004, "namedt": "2022-01-01", "nameenddt": "",
             "comnam": "ALPHA MFG CORP"},
        ]
        self._write(headers, [], stock)
        self._run()
        self.assertEqual(self._permnos(), {"1000000001": "30001"})
        methods = self._counts()["methods"]
        self.assertEqual(methods["permno"]["name"], 1)
        self.assertEqual(methods["permno"]["ambiguous"], 1)
        self.assertEqual(methods["permno"]["compustat"], 0)

    def test_filing_date_plus_one_rule(self):
        _archive(self.archives, "sp", [
            _rating("A", "ALPHA MFG CORP", "BBB-", "2019-06-01", "S&P", cik="1000000001"),
            _rating("A", "ALPHA MFG CORP", "BBB+", "2020-03-01", "S&P", cik="1000000001"),
            _rating("A", "ALPHA MFG CORP", "AAA", "2020-03-02", "S&P", cik="1000000001"),
        ])
        headers = [
            _header("1000000001", "ALPHA MFG CORP", "2020-03-01", 2020),
            _header("1000000001", "ALPHA MFG CORP", "2021-03-01", 2021),
        ]
        self._write(headers, [], [{"permno": 30001, "namedt": "2019-01-01",
                                    "nameenddt": "", "comnam": "ALPHA MFG CORP"}])
        self._run()
        labels = self._labels()
        self.assertEqual([(r["filing_date"], r["grade"], r["notch"]) for r in labels], [
            ("2020-03-01", "BBB+", "8"),
            ("2021-03-01", "AAA", "1"),
        ])
        self.assertEqual([r["fiscal_year"] for r in labels], ["2020", "2021"])
        self.assertEqual([r["cik"] for r in labels], ["1000000001", "1000000001"])

    def test_exclusions_sic_and_grade(self):
        _archive(self.archives, "sp", [
            _rating("A", "ALPHA MFG CORP", "BBB+", "2020-01-15", "S&P", cik="1000000001"),
            _rating("B", "BANK CO", "BBB+", "2020-01-15", "S&P", cik="1000000002"),
            _rating("C", "UTILITY CO", "BBB+", "2020-01-15", "S&P", cik="1000000003"),
            _rating("D", "DEFAULT CO", "D", "2020-01-15", "S&P", cik="1000000004"),
            _rating("E", "SHORT CO", "A-1", "2020-01-15", "S&P", cik="1000000005",
                    rating_term="Short Term", rating_type="Issuer Credit Rating",
                    rating_subtype="Local Currency LT"),
        ])
        headers = [
            _header("1000000001", "ALPHA MFG CORP", "2020-03-01", 2020, sic="7370"),
            _header("1000000002", "BANK CO", "2020-03-01", 2020, sic="6020"),
            _header("1000000003", "UTILITY CO", "2020-03-01", 2020, sic="4911"),
            _header("1000000004", "DEFAULT CO", "2020-03-01", 2020, sic="7370"),
            _header("1000000005", "SHORT CO", "2020-03-01", 2020, sic="7370"),
            _header("1000000001", "ALPHA MFG CORP", "2020-06-01", 2020, form="10-Q"),
        ]
        stock = [
            {"permno": 40000 + n, "namedt": "2019-01-01", "nameenddt": "",
             "comnam": name}
            for n, name in enumerate(["ALPHA MFG CORP", "BANK CO", "UTILITY CO",
                                      "DEFAULT CO", "SHORT CO"])
        ]
        self._write(headers, [], stock)
        self._run()
        labels = self._labels()
        self.assertEqual([r["cik"] for r in labels], ["1000000001"])
        self.assertEqual(self._counts()["agencies"]["S&P"]["obligors_parsed"], 3)
        self.assertEqual(self._counts()["agencies"]["S&P"]["company_years_labelled"], 1)

    def test_counts_per_agency(self):
        _archive(self.archives, "sp", [
            _rating("A", "ALPHA MFG CORP", "BBB+", "2020-01-15", "S&P", cik="1000000001"),
        ])
        _archive(self.archives, "moodys", [
            _rating("B", "BETA INDUSTRIES INC", "Baa1", "2020-01-15", "Moody's"),
        ])
        headers = [
            _header("1000000001", "ALPHA MFG CORP", "2020-03-01", 2020),
            _header("1000000002", "BETA INDUSTRIES INC", "2020-03-01", 2020),
        ]
        self._write(headers, [],
                    [{"permno": 50001, "namedt": "2019-01-01", "nameenddt": "",
                      "comnam": "ALPHA MFG CORP"},
                     {"permno": 50002, "namedt": "2019-01-01", "nameenddt": "",
                      "comnam": "BETA INDUSTRIES INC"}])
        self._run()
        counts = self._counts()
        sp = counts["agencies"]["S&P"]
        self.assertEqual(sp["obligors_parsed"], 1)
        self.assertEqual(sp["obligors_linked_cik"], 1)
        self.assertEqual(sp["obligors_linked_permno"], 1)
        self.assertEqual(sp["company_years_labelled"], 1)
        self.assertEqual(sp["by_year"], {"2020": 1})
        self.assertEqual(counts["agencies"]["Moody's"]["obligors_linked_cik"], 1)
        self.assertEqual(counts["methods"]["cik"], {"row": 1, "name": 1})
        self.assertEqual(counts["below_minimums"], ["Moody's", "S&P"])

    def test_choose_split_lock_and_exit0(self):
        panel = []
        for firm in range(120):
            cik = "%010d" % (1000000000 + firm)
            for year in range(2015, 2022):
                panel.append({
                    "agency": "S&P", "cik": cik, "fy": year,
                    "filed": "%d-03-01" % year, "notch": 1 + firm % 20,
                })
        result = r1_labels.choose_split(panel)
        self.assertEqual(result["status"], "locked")
        self.assertEqual(result["split_year"], 2019)
        self.assertTrue(result["embargo"]["S&P"])
        self.assertTrue(result["per_agency"]["S&P"]["ok"])

    def test_choose_split_embargo_blocks_early_year(self):
        panel = []
        for firm in range(120):
            cik = "%010d" % (1000000000 + firm)
            for year in range(2015, 2023):
                filed = "%d-03-01" % year if year <= 2019 else (
                    "2020-01-01" if year == 2020 else "%d-06-01" % year)
                panel.append({
                    "agency": "S&P", "cik": cik, "fy": year,
                    "filed": filed, "notch": 1 + firm % 20,
                })
        result = r1_labels.choose_split(panel)
        self.assertEqual(result["split_year"], 2020)
        self.assertEqual(result["status"], "locked")

    def test_cli_exit3_still_writes_counts_and_split(self):
        _archive(self.archives, "sp", [
            _rating("A", "ALPHA MFG CORP", "BBB+", "2020-01-15", "S&P", cik="1000000001"),
        ])
        headers = [_header("1000000001", "ALPHA MFG CORP", "2020-03-01", 2020)]
        self._write(headers, [], [{"permno": 60001, "namedt": "2019-01-01",
                                    "nameenddt": "", "comnam": "ALPHA MFG CORP"}])
        code = self._run()
        self.assertEqual(code, 3)
        self.assertTrue((self.out / "labels.csv").is_file())
        self.assertTrue((self.out / "counts.json").is_file())
        self.assertEqual(self._split()["status"], "unmet")
        self.assertEqual(self._split()["split_year"], None)
        self.assertIn("S&P", self._counts()["below_minimums"])
        self.assertFalse(self._counts()["agencies"]["S&P"]["coverage"]["ok"])

    def test_cli_exit0_large_panel(self):
        for subdir, agency, grades in (
            ("sp", "S&P", ["AAA", "AA+", "A+", "BBB+", "BBB-", "BB+", "B", "CCC"]),
            ("moodys", "Moody's", ["Aaa", "Aa1", "A1", "Baa1", "Baa3", "Ba1", "B2", "Caa1"]),
            ("fitch", "Fitch", ["AAA", "AA+", "A+", "BBB+", "BBB-", "BB+", "B", "CCC"]),
        ):
            rows = []
            for firm in range(120):
                cik = "%010d" % (1000000000 + firm)
                for year in range(2015, 2022):
                    rows.append(_rating("OB%03d" % firm, "FIRM%03d CORP" % firm,
                                        grades[firm % len(grades)],
                                        "%d-02-01" % year, agency, cik=cik))
            _archive(self.archives, subdir, rows)
        headers = []
        stock = []
        for firm in range(120):
            cik = "%010d" % (1000000000 + firm)
            name = "FIRM%03d CORP" % firm
            stock.append({"permno": 70000 + firm, "namedt": "2014-01-01",
                          "nameenddt": "", "comnam": name})
            for year in range(2015, 2022):
                headers.append(_header(cik, name, "%d-03-01" % year, year))
        self._write(headers, [], stock)
        code = self._run()
        self.assertEqual(code, 0)
        labels = self._labels()
        self.assertEqual(len(labels), 120 * 7 * 3)
        self.assertEqual(self._split()["split_year"], 2019)
        self.assertTrue(all(v["ok"] for v in self._split()["per_agency"].values()))
        self.assertEqual(self._counts()["below_minimums"], [])
        self.assertEqual(self._counts()["agencies"]["S&P"]["by_year"],
                         {str(y): 120 for y in range(2015, 2022)})

    def test_module_cli(self):
        _archive(self.archives, "sp", [
            _rating("A", "ALPHA MFG CORP", "BBB+", "2020-01-15", "S&P", cik="1000000001"),
        ])
        self._write([_header("1000000001", "ALPHA MFG CORP", "2020-03-01", 2020)], [],
                    [{"permno": 80001, "namedt": "2019-01-01", "nameenddt": "",
                      "comnam": "ALPHA MFG CORP"}])
        env = dict(os.environ)
        pp = [str(_ROOT / "src"), str(_ROOT / "skills" / "credit-review" / "tools")]
        if env.get("PYTHONPATH"):
            pp.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(pp)
        proc = subprocess.run(
            [sys.executable, "-m", "crmodel.r1_labels",
             "--archives", str(self.archives), "--lm-header", str(self.header),
             "--ccm", str(self.ccm), "--stocknames", str(self.stock),
             "--out", str(self.out)],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertEqual(proc.returncode, 3, proc.stderr)
        self.assertEqual([r["grade"] for r in self._labels()], ["BBB+"])


class R1LecturePortTest(unittest.TestCase):
    """Lecture-shaped archives: member selection, COLUMNS, stage counts, LEI reporting."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.archives = self.root / "archives"
        self.archives.mkdir()
        self.header = self.root / "headers.csv"
        self.out = self.root / "out"

    def _zip(self, filename, members):
        path = self.archives / filename
        with zipfile.ZipFile(str(path), "w") as zf:
            for name, payload in members:
                zf.writestr(name, payload)
        return path

    def _counts(self):
        import json
        return json.loads((self.out / "counts.json").read_text(encoding="utf-8"))

    def _stage(self, stage, *extra):
        argv = ["--archives", str(self.archives), "--lm-header", str(self.header),
                "--out", str(self.out), "--stage", stage, *extra]
        return r1_labels.main(argv)

    def _lm_header(self, rows):
        fields = [
            "cd_central_index_key", "cd_company_conformed_name", "filing_date",
            "fv_form_type", "g_conformed_period_of_report",
            "fc_former_conformed_name_1", "cd_standard_industrial_classification",
            "cd_state_of_incorporation", "ba_state", "cd_fiscal_year_end",
        ]
        _write_csv(self.header, fields, rows)

    def _lm_row(self, cik, name, **over):
        row = {
            "cd_central_index_key": cik, "cd_company_conformed_name": name,
            "filing_date": "2020-03-01", "fv_form_type": "10-K",
            "g_conformed_period_of_report": "2020-12-31",
            "fc_former_conformed_name_1": "",
            "cd_standard_industrial_classification": "7370",
            "cd_state_of_incorporation": "DE", "ba_state": "CA",
            "cd_fiscal_year_end": "1231",
        }
        row.update(over)
        return row

    def test_fv_form_type_header_produces_labels(self):
        self._zip("SP-Corporate-2026-11-01.zip", [
            ("SP-NAME-X--OBLIGOR.xml", ratings_xml("S&P", [
                _rating("A", "ALPHA MFG CORP", "BBB+", "2020-01-15", "S&P",
                        cik="1000000001")])),
        ])
        self._lm_header([self._lm_row("1000000001", "ALPHA MFG CORP")])
        header_cols = self.header.read_text(encoding="utf-8").splitlines()[0].split(",")
        self.assertNotIn("form", header_cols)
        parsed = r1_labels.load_headers(self.header)
        self.assertEqual([row["form"] for row in parsed], ["10-K"])
        ccm = self.root / "ccm.parquet"
        stock = self.root / "stocknames.parquet"
        _write_parquet(ccm, _CCM, [])
        _write_parquet(stock, _STOCK, [{"permno": 90001, "namedt": "2019-01-01",
                                        "nameenddt": "", "comnam": "ALPHA MFG CORP"}])
        self.assertEqual(self._stage("all", "--ccm", str(ccm), "--stocknames", str(stock)), 3)
        with (self.out / "labels.csv").open(newline="", encoding="utf-8") as fh:
            labels = list(csv.DictReader(fh))
        self.assertEqual(len(labels), 1)
        self.assertEqual(labels[0]["agency"], "S&P")

    def test_parse_stage_events_csv_and_counts(self):
        one = lambda oid, agency, rt="": ratings_xml(agency, [
            _rating(oid, "FIRM " + oid, "BBB+", "2020-01-15", agency, rating_type=rt)
            if rt else _rating(oid, "FIRM " + oid, "BBB+", "2020-01-15", agency)])
        self._zip("SP-Corporate-2026-11-01.zip", [
            ("SP-NAME-X--OBLIGOR.xml", one("SP1", "S&P")),
            ("SP-NAME-X--ISSUER.xml", one("SP2", "S&P")),
        ])
        self._zip("SP-Financial-2026-11-01.zip", [
            ("SP-NAME-Y--OBLIGOR.xml", one("SP3", "S&P")),
        ])
        self._zip("Fitch_Ratings-2026-11-01.zip", [
            ("Fitch_Ratings-Corporate-No_Issuer_Group-NRSRO-1.xml",
             one("FT1", "Fitch")),
            ("Fitch_Ratings-RMBS-No_Issuer_Group-NRSRO-1.xml", one("FT2", "Fitch")),
        ])
        self._zip("xbrl100-obligor-2026-10-13.zip", [
            ("Moodys-NRSRO-1-Obligor-1.xml", one("MD1", "Moody's")),
        ])
        self.assertEqual(self._stage("parse"), 0)
        with gzip.open(self.out / "events.csv.gz", "rt", newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(list(rows[0]), ratings_parser.COLUMNS)
        self.assertEqual([row["obligor_id"] for row in rows], ["SP1", "SP3", "FT1", "MD1"])
        counts = self._counts()
        self.assertEqual(counts["events"], {"S&P": 2, "Fitch": 1, "Moody's": 1})
        self.assertIn("seconds", counts)
        self.assertIn("parse", counts["seconds"])

    def test_link_stage_counts_and_no_lei_source(self):
        self._zip("SP-Corporate-2026-11-01.zip", [
            ("SP-NAME-X--OBLIGOR.xml", ratings_xml("S&P", [
                _rating("A", "ALPHA MFG CORP", "BBB+", "2020-01-15", "S&P")])),
        ])
        self._zip("Fitch_Ratings-2026-11-01.zip", [
            ("Fitch_Ratings-Corporate-1.xml", ratings_xml("Fitch", [
                _rating("F1", "ALPHA MFG CORP", "BBB+", "2020-01-15", "Fitch")])),
        ])
        self._zip("xbrl100-obligor-2026-10-13.zip", [
            ("Moodys-NRSRO-1.xml", ratings_xml("Moody's", [
                _rating("MD1", "ALPHA MFG CORP", "Baa1", "2020-01-15", "Moody's")])),
        ])
        self._lm_header([
            self._lm_row("1000000001", "ALPHA MFG CORP"),
            self._lm_row("1000000002", "BETA GROUP INC", ba_state="ON", fv_form_type="10-K/A"),
        ])
        self.assertEqual(self._stage("parse"), 0)
        self.assertEqual(self._stage("link"), 0)
        self.assertTrue((self.out / "sp_links.csv").is_file())
        counts = self._counts()
        self.assertEqual(counts["lm_headers_rows"], 2)
        links = counts["links"]
        self.assertEqual(links["S&P"]["obligors"], 1)
        self.assertEqual(links["S&P"]["exact"], 1)
        for agency in ("Moody's", "Fitch"):
            self.assertEqual(links[agency]["lei_source"], "no LEI source")
            self.assertIn("match_rate", links[agency])
            self.assertEqual(links[agency]["obligors"], 1)


if __name__ == "__main__":
    unittest.main()
