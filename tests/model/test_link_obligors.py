"""Tests for the lecture port of obligor-to-filer linking (exact/loose/ambiguous/US)."""
import sys
import unittest
from pathlib import Path

try:
    import numpy
except ImportError:
    raise unittest.SkipTest("model deps absent")

_ROOT = Path(__file__).resolve().parents[2]
for _part in ("src", "skills/credit-review/tools"):
    _path = str(_ROOT / _part)
    if _path not in sys.path:
        sys.path.insert(0, _path)

from crmodel import link_obligors


def _header(cik, name, **over):
    row = {
        "cik": cik, "name": name, "form": "10-K", "filing_date": "2020-03-01",
        "sic": "7370", "ba_state": "CA", "former_names": "",
    }
    row.update(over)
    return row


def _event(oid, name, **over):
    row = {
        "obligor_id": oid, "obligor_name": name, "lei": "",
        "sec_class": "Corporate", "rating_type": "Issuer Credit Rating",
        "rating_subtype": "Local Currency LT", "action_class": "NEW",
        "action_date": "2020-01-01", "agency": "S&P",
    }
    row.update(over)
    return row


class LinkObligorsTest(unittest.TestCase):
    def test_norm_exact_and_loose(self):
        self.assertEqual(link_obligors.norm("Alpha Holdings Inc"), "ALPHA HOLDINGS")
        self.assertEqual(link_obligors.norm("Alpha Holdings Inc", True), "ALPHA")
        self.assertEqual(link_obligors.norm("The Beta Group Ltd"), "BETA GROUP")
        self.assertEqual(link_obligors.norm("The Beta Group Ltd", True), "BETA")
        self.assertEqual(link_obligors.norm("Gamma/DE/"), "GAMMA")

    def test_exact_loose_ambiguous_and_us_flags(self):
        headers = [
            _header("0000000001", "ALPHA MFG INC", ba_state="CA"),
            _header("0000000002", "BETA GROUP INC", ba_state="ON"),
            _header("0000000003", "GAMMA INC", ba_state="CA"),
            _header("0000000004", "GAMMA INC", ba_state="CA"),
        ]
        events = [
            _event("A", "ALPHA MFG"), _event("B", "BETA"),
            _event("C", "GAMMA"), _event("D", "UNKNOWN CO"),
        ]
        rows, stats = link_obligors.link_full(events, headers)
        self.assertEqual(list(rows[0]), link_obligors.LINK_COLUMNS)
        by = {row["obligor_id"]: row for row in rows}
        self.assertEqual((by["A"]["cik"], by["A"]["match"]), ("0000000001", "exact"))
        self.assertEqual((by["B"]["cik"], by["B"]["match"]), ("0000000002", "loose"))
        self.assertEqual((by["C"]["cik"], by["C"]["match"]), ("", "ambiguous"))
        self.assertEqual((by["D"]["cik"], by["D"]["match"]), ("", "none"))
        self.assertEqual(stats["exact"], 1)
        self.assertEqual(stats["loose"], 1)
        self.assertEqual(stats["ambiguous"], 1)
        self.assertEqual(stats["us"], 1)
        self.assertEqual(stats["linked_non_us"], 1)
        self.assertEqual(stats["obligors"], 4)

    def test_former_names_and_dated_pass(self):
        headers = [
            _header("0000000001", "NEWCO INC", former_names="OLDCO INC|", ba_state="CA"),
            _header("0000000002", "OLDCO INC", ba_state="CA"),
        ]
        events = [
            _event("A", "OLDCO", action_date="2019-01-01"),
            _event("A", "OLDCO", action_date="2021-01-01"),
        ]
        rows, _ = link_obligors.link_full(events, headers)
        by = {row["obligor_id"]: row for row in rows}
        self.assertEqual(by["A"]["match"], "ambiguous")
        rows, stats = link_obligors.link_full(events, headers, by_dates=True)
        by = {row["obligor_id"]: row for row in rows}
        self.assertEqual(by["A"]["match"], "dated")
        self.assertEqual(by["A"]["cik"], "0000000002")
        self.assertEqual(stats["dated"], 1)

    def test_lei_key_and_non_sp_series_filter(self):
        headers = [_header("0000000001", "ACME CORP", ba_state="CA")]
        events = [_event("", "ACME CORP", obligor_id="", lei="LEI-1", agency="Fitch")]
        rows, stats = link_obligors.link_full(events, headers, agency="Fitch",
                                              series_filter=False)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["obligor_id"], "LEI:LEI-1")
        self.assertEqual(rows[0]["match"], "exact")
        self.assertEqual(stats["exact"], 1)


if __name__ == "__main__":
    unittest.main()
