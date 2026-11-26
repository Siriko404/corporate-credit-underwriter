"""Real SEC companyfacts shape: Set 1 inputs survive fiscal-year and tag gaps.

The JSON keys, units and fy/fp/form/filed/accn fields mirror data.sec.gov
companyfacts; every number here is invented.
"""
import collections
import csv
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
CIK4 = "0000001004"
PERMNO = {CIK1: 10001, CIK2: 10002, CIK3: 10003, CIK4: 10004}


def _fact(accn, filed, tag, value, end, start=None, fy=None):
    fact = {
        "end": end.isoformat(), "val": value, "accn": accn,
        "fy": fy if fy is not None else int(end.isoformat()[:4]),
        "fp": "FY", "form": "10-K", "filed": filed.isoformat(),
    }
    if start is not None:
        fact["start"] = start.isoformat()
    return tag, fact


def _add(doc, tag, fact, unit="USD"):
    units = doc["facts"].setdefault("us-gaap", {}).setdefault(
        tag, {}).setdefault("units", {})
    units.setdefault(unit, []).append(fact)


def _fiscal_values(year, base_year=2018):
    step = year - base_year
    return {
        "Assets": 1000 + 100 * step,
        "LongTermDebtNoncurrent": 200,
        "LongTermDebtCurrent": 50,
        "ShortTermBorrowings": 25,
        "Revenues": 800 + 100 * step,
        "OperatingIncomeLoss": 80 + 10 * step,
        "DepreciationAndAmortization": 20,
        "InterestExpense": 10,
    }


_BALANCE = ("Assets", "LongTermDebtNoncurrent", "LongTermDebtCurrent",
            "ShortTermBorrowings")
_FLOW = ("Revenues", "OperatingIncomeLoss", "DepreciationAndAmortization",
         "InterestExpense")


def _accn(cik, year):
    return "%s-%02d-000001" % (cik, (year + 1) % 100)


def _annual_doc(cik, years, non_december=False, restate=False):
    """Real-shape companyfacts: three 10-Ks, balance and duration facts."""
    doc = {"cik": int(cik), "entityName": "SYNTH " + cik, "facts": {}}
    for year in years:
        accn = _accn(cik, year)
        filed = date(year + 1, 3, 15)
        if non_december:
            end = date(year + 1, 1, 31)
            start = date(year, 2, 1)
        else:
            end = date(year, 12, 31)
            start = date(year, 1, 1)
        values = _fiscal_values(year)
        for tag in _BALANCE:
            tag, fact = _fact(accn, filed, tag, values[tag], end, fy=year)
            _add(doc, tag, fact)
        for tag in _FLOW:
            tag, fact = _fact(accn, filed, tag, values[tag], end, start, fy=year)
            _add(doc, tag, fact)
        prior_end = (date(year - 1, 1, 31) if non_december
                     else date(year - 1, 12, 31))
        prior_start = (date(year - 1, 2, 1) if non_december
                       else date(year - 1, 1, 1))
        prior = _fiscal_values(year - 1)
        for tag in _BALANCE:
            tag, fact = _fact(accn, filed, tag, prior[tag], prior_end, fy=year)
            _add(doc, tag, fact)
        for tag in _FLOW:
            tag, fact = _fact(accn, filed, tag, prior[tag], prior_end,
                              prior_start, fy=year)
            _add(doc, tag, fact)
    if restate:
        year = years[-2]
        later = _accn(cik, years[-1])
        filed = date(years[-1] + 1, 3, 15)
        end = (date(year + 1, 1, 31) if non_december
               else date(year, 12, 31))
        start = (date(year, 2, 1) if non_december else date(year, 1, 1))
        tag, fact = _fact(later, filed, "Revenues", 99999, end, start, fy=year)
        _add(doc, tag, fact)
    return doc


def _fallback_doc(cik):
    """LongTermDebt + InterestPaidNet only; no noncurrent debt or interest tag."""
    doc = {"cik": int(cik), "entityName": "SYNTH " + cik, "facts": {}}
    accn = _accn(cik, 2019)
    filed = date(2020, 2, 15)
    end = date(2019, 12, 31)
    start = date(2019, 1, 1)
    balances = {
        "Assets": 1000, "LongTermDebt": 300,
        "LongTermDebtCurrent": 50,
    }
    flows = {
        "Revenues": 800, "OperatingIncomeLoss": 80,
        "DepreciationAndAmortization": 20, "InterestPaidNet": 10,
    }
    for tag, value in balances.items():
        tag, fact = _fact(accn, filed, tag, value, end, fy=2019)
        _add(doc, tag, fact)
    for tag, value in flows.items():
        tag, fact = _fact(accn, filed, tag, value, end, start, fy=2019)
        _add(doc, tag, fact)
    return doc


def _filings(cik, snapshots, agency="S&P"):
    """Headers exactly as the LM reducer produces them: period may lag fy_end."""
    result = []
    for snapshot in snapshots:
        result.append({
            "cik": cik, "filed": snapshot["filed"],
            "period": date(snapshot["fy_end"].year - 1, 12, 31),
            "fy": snapshot["fy"],
            "fy_end": snapshot["fy_end"],
            "accn": snapshot["accn"], "agency": agency, "sic": "3559",
        })
    return result


def _rating(oid, when, grade="BBB", notch=9):
    return {
        "agency": "S&P", "obligor_id": oid, "action_date": when,
        "grade": grade, "notch": notch, "seq": 0, "rating": grade,
    }


class RealShapeFeatureTest(unittest.TestCase):
    def setUp(self):
        self.rules = r2_panel._tag_rules()

    def test_non_december_period_keeps_each_tenk(self):
        doc = _annual_doc(CIK1, [2018, 2019, 2020], non_december=True)
        snapshots = r2_panel.build_snapshots(doc, self.rules, PERMNO[CIK1])
        self.assertEqual([s["fy"] for s in snapshots], [2019, 2020, 2021])
        self.assertEqual({s["interest_proxy"] for s in snapshots}, {0})
        filings = _filings(CIK1, snapshots)
        picked = [
            r2_panel._pick_snapshot(snapshots, filing["filed"], filing["period"])
            for filing in filings
        ]
        self.assertTrue(all(snapshot is not None for snapshot in picked))
        self.assertEqual([s["fy"] for s in picked], [2019, 2020, 2021])

        ratings = [_rating("OB1", date(2018, 1, 1))]
        rows = build_panel.build(
            filings, {CIK1: snapshots}, ratings, {"OB1": CIK1})
        self.assertEqual(len(rows), 3)
        latest = rows[-1]
        self.assertEqual(latest["fy"], 2021)
        for name in ("op_margin", "ltd_ta", "td_ta"):
            self.assertIsNotNone(latest["set1"][name], name)
        self.assertGreater(latest["set1"]["coverage_pieces"][0], 0.0)

    def test_first_filed_beats_later_restatement(self):
        doc = _annual_doc(CIK1, [2018, 2019, 2020], restate=True)
        snapshots = r2_panel.build_snapshots(doc, self.rules, PERMNO[CIK1])
        by_year = {snapshot["fy"]: features.flat(snapshot["rows"])
                   for snapshot in snapshots}
        self.assertEqual(by_year[2019]["revenue"], 900)
        self.assertEqual(by_year[2020]["revenue"], 1000)

    def test_alternate_debt_and_interest_tags_fill_set1(self):
        doc = _fallback_doc(CIK1)
        snapshots = r2_panel.build_snapshots(doc, self.rules, PERMNO[CIK1])
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0]["interest_proxy"], 1)
        values = features.flat(snapshots[0]["rows"])
        self.assertEqual(values["long_term_debt"], 300)
        self.assertEqual(values["interest_expense"], 10)
        out = features.set1([dict(values, fy=2019, fy_end=snapshots[0]["fy_end"])],
                            None)
        self.assertAlmostEqual(out["ltd_ta"], 0.3, places=12)
        self.assertAlmostEqual(out["td_ta"], 0.35, places=12)
        self.assertAlmostEqual(out["op_margin"], 0.125, places=12)
        self.assertAlmostEqual(out["coverage_pieces"][0], 5.0, places=12)

    def test_drop_counts_by_reason_in_timing(self):
        doc1 = _annual_doc(CIK1, [2018, 2019, 2020], non_december=True)
        doc4 = _annual_doc(CIK4, [2019])
        docs = {CIK1: doc1, CIK3: {"facts": {}}, CIK4: doc4}
        headers = []
        for cik, years in ((CIK1, [2018, 2019, 2020]), (CIK2, [2019]),
                           (CIK3, [2019]), (CIK4, [2019])):
            for year in years:
                headers.append({
                    "cik": cik, "filed": date(year + 1, 3, 15),
                    "period": date(year, 12, 31), "fy": year,
                    "sic": "3559",
                })
        ratings = [_rating("OB1", date(2017, 1, 1))]
        links = {"OB1": CIK1}
        info = {cik: {"us": True, "sic": "3559"} for cik in PERMNO}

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
            with mock.patch.object(r2_panel, "load_links", return_value=(links, info, 0)), \
                    mock.patch.object(r2_panel, "_select_ciks", return_value=list(PERMNO)), \
                    mock.patch.object(r2_panel, "_load_headers", return_value=headers), \
                    mock.patch.object(r2_panel, "_map_permnos", return_value=(dict(PERMNO), {})), \
                    mock.patch.object(r2_panel, "iter_companyfacts",
                                      side_effect=lambda path, ciks: iter(docs.items())), \
                    mock.patch.object(r2_panel, "load_cpi", return_value={}), \
                    mock.patch.object(r2_panel, "load_market", return_value=({}, [], 0)), \
                    mock.patch.object(r2_panel, "load_events", return_value=ratings):
                self.assertEqual(r2_panel._run(args), 0)
            timing = json.loads((Path(tmp) / "timing.json").read_text(encoding="utf-8"))
            with open(Path(tmp) / "panel.csv", newline="",
                      encoding="utf-8") as handle:
                panel = list(csv.DictReader(handle))
        self.assertEqual(len(panel), 3)
        self.assertEqual({row["cik"] for row in panel}, {CIK1})
        drops = timing["drops"]
        self.assertEqual(drops["no_companyfacts"], 1)
        self.assertEqual(drops["no_first_filed_facts"], 1)
        self.assertEqual(drops["no_rating_state"], 1)


if __name__ == "__main__":
    unittest.main()
