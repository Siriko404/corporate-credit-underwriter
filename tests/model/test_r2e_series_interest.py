"""R2e: S&P state follows Local Currency LT only; interest proxy is flagged."""
import collections
import csv
import gzip
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[2]
for _part in ("src", "skills/credit-review/tools"):
    _path = str(_ROOT / _part)
    if _path not in sys.path:
        sys.path.insert(0, _path)

from crmodel import build_panel, features, r2_panel

CIK1 = "0000001001"
CIK2 = "0000001002"
CIK3 = "0000001003"
STOCK1, STOCK2 = 10001, 10002

_EVENT_FIELDS = [
    "agency", "sec_class", "obligor_name", "obligor_id", "lei", "rating",
    "action_date", "action_class", "rating_type", "rating_subtype", "rating_term",
]
_LINK_FIELDS = ["obligor_id", "sp_name", "lei", "cik", "us", "sic"]


def _event(oid, name, grade, when, subtype, lei=""):
    return {
        "agency": "S&P", "sec_class": "Corporate", "obligor_name": name,
        "obligor_id": oid, "lei": lei, "rating": grade, "action_date": when,
        "action_class": "UP", "rating_type": "Issuer Credit Rating",
        "rating_subtype": subtype, "rating_term": "Long Term",
    }


def _write_events(path, rows):
    with gzip.open(str(path), "wt", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=_EVENT_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in _EVENT_FIELDS})


def _write_csv(path, fields, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fields})


def _add(doc, accn, filed, tag, value, end, start=None):
    fact = {
        "val": value, "end": end.isoformat(), "accn": accn,
        "fy": end.year, "fp": "FY", "form": "10-K",
        "filed": filed.isoformat(),
    }
    if start is not None:
        fact["start"] = start.isoformat()
    units = doc["facts"].setdefault("us-gaap", {}).setdefault(
        tag, {}).setdefault("units", {})
    units.setdefault("USD", []).append(fact)


def _annual_doc(cik, interest_tag):
    doc = {"cik": int(cik), "entityName": "SYNTH " + cik, "facts": {}}
    accn = cik + "-2019"
    filed = date(2020, 2, 15)
    end = date(2019, 12, 31)
    start = date(2019, 1, 1)
    balances = {"Assets": 1000, "LongTermDebt": 300, "LongTermDebtCurrent": 50}
    flows = {
        "Revenues": 800, "OperatingIncomeLoss": 80,
        "DepreciationAndAmortization": 20, interest_tag: 10,
    }
    for tag, value in balances.items():
        _add(doc, accn, filed, tag, value, end)
    for tag, value in flows.items():
        _add(doc, accn, filed, tag, value, end, start)
    return doc


def _filings(cik, snapshots):
    return [{
        "cik": cik, "filed": snapshot["filed"],
        "period": date(snapshot["fy_end"].year, 12, 31),
        "fy": snapshot["fy"], "fy_end": snapshot["fy_end"],
        "accn": snapshot["accn"], "agency": "S&P", "sic": "3559",
    } for snapshot in snapshots]


class SeriesTest(unittest.TestCase):
    def test_sp_state_is_local_currency_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            events = Path(tmp) / "events.csv.gz"
            _write_events(events, [
                _event("OB1", "ALPHA CORP", "BBB", "2018-01-01",
                       "Local Currency LT"),
                _event("OB1", "ALPHA CORP", "AAA", "2019-01-01",
                       "Foreign Currency LT"),
            ])
            loaded = r2_panel.load_events(events, "sp")
        self.assertEqual([row["grade"] for row in loaded], ["BBB"])
        state = build_panel.rating_state(loaded, date(2020, 2, 16))
        self.assertEqual(state["notch"], 9)

    def test_foreign_only_sp_event_never_sets_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            events = Path(tmp) / "events.csv.gz"
            _write_events(events, [
                _event("OB1", "ALPHA CORP", "AAA", "2019-01-01",
                       "Foreign Currency LT"),
            ])
            loaded = r2_panel.load_events(events, "sp")
        self.assertEqual(loaded, [])
        self.assertIsNone(build_panel.rating_state(loaded, date(2020, 2, 16)))
        self.assertFalse(r2_panel._series_ok(
            {"sec_class": "Corporate", "rating_type": "Issuer Credit Rating",
             "rating_subtype": "Foreign Currency LT"}, "S&P"))
        self.assertTrue(r2_panel._series_ok(
            {"sec_class": "Corporate", "rating_type": "Issuer Credit Rating",
             "rating_subtype": "Local Currency LT"}, "S&P"))


class LinkKeyTest(unittest.TestCase):
    def test_events_without_obligor_id_link_by_lei_or_name(self):
        rules = r2_panel._tag_rules()
        docs = {cik: _annual_doc(cik, "InterestExpense")
                for cik in (CIK1, CIK2, CIK3)}
        snapshots = {cik: r2_panel.build_snapshots(doc, rules)
                     for cik, doc in docs.items()}
        with tempfile.TemporaryDirectory() as tmp:
            links_path = Path(tmp) / "links.csv"
            events_path = Path(tmp) / "events.csv.gz"
            _write_csv(links_path, _LINK_FIELDS, [
                {"obligor_id": "IDKEY", "sp_name": "ALPHA CORP",
                 "cik": CIK1, "us": "1", "sic": "3559"},
                {"obligor_id": "", "sp_name": "BETA CORP", "lei": "LEI123",
                 "cik": CIK2, "us": "1", "sic": "3559"},
                {"obligor_id": "", "sp_name": "Gamma Corp", "lei": "",
                 "cik": CIK3, "us": "1", "sic": "3559"},
            ])
            _write_events(events_path, [
                _event("IDKEY", "ALPHA CORP", "BBB", "2018-01-01",
                       "Local Currency LT"),
                _event("", "BETA CORP", "BBB+", "2018-01-01",
                       "Local Currency LT", lei="LEI123"),
                _event("", "Gamma Corp", "BB+", "2018-01-01",
                       "Local Currency LT"),
            ])
            links, _, _ = r2_panel.load_links(links_path)
            events = r2_panel.load_events(events_path, "sp")
        self.assertEqual(links, {
            "IDKEY": CIK1, "LEI:LEI123": CIK2, "NAME:GAMMA CORP": CIK3,
        })
        filings = [filing for cik in (CIK1, CIK2, CIK3)
                   for filing in _filings(cik, snapshots[cik])]
        drops = collections.Counter()
        rows = build_panel.build(
            filings, snapshots, events, links, drops=drops)
        self.assertEqual(len(rows), 3)
        self.assertEqual({row["cik"]: row["notch"] for row in rows}, {
            CIK1: 9, CIK2: 8, CIK3: 11,
        })
        self.assertEqual(drops["no_rating_state"], 0)


class InterestProxyTest(unittest.TestCase):
    def test_interest_paid_net_fallback_is_flagged(self):
        rules = r2_panel._tag_rules()
        paid = _annual_doc(CIK1, "InterestPaidNet")
        accrued = _annual_doc(CIK2, "InterestExpense")
        paid_snap = r2_panel.build_snapshots(paid, rules)[0]
        accrued_snap = r2_panel.build_snapshots(accrued, rules)[0]
        self.assertEqual(features.flat(paid_snap["rows"])["interest_expense"], 10)
        self.assertEqual(paid_snap["interest_proxy"], 1)
        self.assertEqual(features.flat(accrued_snap["rows"])["interest_expense"], 10)
        self.assertEqual(accrued_snap["interest_proxy"], 0)

    def test_panel_column_and_timing_count(self):
        rules = r2_panel._tag_rules()
        docs = {
            CIK1: _annual_doc(CIK1, "InterestExpense"),
            CIK2: _annual_doc(CIK2, "InterestPaidNet"),
        }
        snapshots = {cik: r2_panel.build_snapshots(doc, rules)
                     for cik, doc in docs.items()}
        filings = [filing for cik in (CIK1, CIK2)
                   for filing in _filings(cik, snapshots[cik])]
        events = [
            {"agency": "S&P", "obligor_id": "K1", "action_date": "2018-01-01",
             "grade": "BBB", "notch": 9, "seq": 0, "rating": "BBB"},
            {"agency": "S&P", "obligor_id": "K2", "action_date": "2018-01-01",
             "grade": "BBB", "notch": 9, "seq": 1, "rating": "BBB"},
        ]
        links = {"K1": CIK1, "K2": CIK2}
        info = {cik: {"us": True, "sic": "3559"} for cik in (CIK1, CIK2)}
        with tempfile.TemporaryDirectory() as tmp:
            args = mock.Mock()
            args.out = tmp
            args.links = "links"
            args.ciks = None
            args.slice_n = None
            args.seed = 0
            args.headers = "headers"
            args.ccm = "ccm"
            args.compustat = "compustat"
            args.companyfacts = "facts"
            args.cpi = "cpi"
            args.dsf_dir = "dsf"
            args.dsf_zip = "zip"
            args.events = "events"
            args.agency = "sp"
            with mock.patch.object(r2_panel, "load_links", return_value=(links, info, 3)), \
                    mock.patch.object(r2_panel, "_select_ciks", return_value=[CIK1, CIK2]), \
                    mock.patch.object(r2_panel, "_load_headers", return_value=filings), \
                    mock.patch.object(r2_panel, "_map_permnos",
                                      return_value=({CIK1: STOCK1, CIK2: STOCK2}, {})), \
                    mock.patch.object(r2_panel, "iter_companyfacts",
                                      side_effect=lambda path, ciks: iter(docs.items())), \
                    mock.patch.object(r2_panel, "load_cpi", return_value={}), \
                    mock.patch.object(r2_panel, "load_market", return_value=({}, [], 0)), \
                    mock.patch.object(r2_panel, "load_events", return_value=events):
                self.assertEqual(r2_panel._run(args), 0)
            with open(Path(tmp) / "panel.csv", newline="",
                      encoding="utf-8") as handle:
                panel = {row["cik"]: row for row in csv.DictReader(handle)}
            timing = json.loads((Path(tmp) / "timing.json").read_text(
                encoding="utf-8"))
        self.assertEqual(panel[CIK1]["interest_proxy"], "0")
        self.assertEqual(panel[CIK2]["interest_proxy"], "1")
        self.assertGreater(float(panel[CIK1]["coverage_1"]), 0.0)
        self.assertGreater(float(panel[CIK2]["coverage_1"]), 0.0)
        self.assertEqual(timing["interest_proxy"]["rows"], 1)


if __name__ == "__main__":
    unittest.main()
