"""Tests for the R1 rating-labels runner: synthetic archives, headers and CRSP links."""
import csv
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

from crmodel import r1_labels, split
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
        env["PYTHONPATH"] = os.pathsep.join(
            [str(_ROOT / "src"), str(_ROOT / "skills" / "credit-review" / "tools")])
        proc = subprocess.run(
            [sys.executable, "-m", "crmodel.r1_labels",
             "--archives", str(self.archives), "--lm-header", str(self.header),
             "--ccm", str(self.ccm), "--stocknames", str(self.stock),
             "--out", str(self.out)],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertEqual(proc.returncode, 3, proc.stderr)
        self.assertEqual([r["grade"] for r in self._labels()], ["BBB+"])


if __name__ == "__main__":
    unittest.main()
