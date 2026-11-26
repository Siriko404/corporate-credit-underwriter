"""L404: the Moody's column map reads the standard SEC Rule 17g-7 field names of the rating-history CSVs."""
import csv
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src"))

from crmodel import moodys_csv  # noqa: E402

HEADER = ("rating_agency_name,file_creating_date,sec_category,issuer_name,legal_entity_identifier,object_type_rated,"
          "instrument_name,CUSIP_number,coupon_date,maturity_date,par_value,issued_paid,rating,rating_action_date,"
          "rating_action_class,rating_type,rating_sub_type,rating_type_term,other_announcement_type,watch_status,"
          "rating_outlook,issuer_identifier,issuer_identifier_schema,instrument_identifier,instrument_identifier_schema,"
          "central_index_key,obligor_identifier,obligor_identifier_schema,obligor_identifier_other,obligor_sec_category,"
          "obligor_industry_group,obligor_name").split(",")


class Moodys17g7HeadersTest(unittest.TestCase):
    def test_standard_field_names_parse(self):
        rows = [
            {"rating": "Baa2", "rating_action_date": "2019-03-04", "obligor_identifier": "800001",
             "central_index_key": "1000001", "obligor_name": "Example Corp", "issuer_name": "Example Corp",
             "rating_type": "Long Term Rating", "rating_sub_type": "Issuer", "sec_category": "Corporate"},
            {"rating": "Ba1", "rating_action_date": "2021-06-30", "obligor_identifier": "800001",
             "central_index_key": "1000001", "obligor_name": "Example Corp", "issuer_name": "Example Corp",
             "rating_type": "Long Term Rating", "rating_sub_type": "Issuer", "sec_category": "Corporate"},
        ]
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "ratings.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=HEADER)
                writer.writeheader()
                for row in rows:
                    writer.writerow({key: row.get(key, "") for key in HEADER})
            events = moodys_csv.parse_csvs(path)
        self.assertEqual(len(events), 2)
        self.assertEqual([e["obligor_id"] for e in events], ["800001", "800001"])
        self.assertEqual([e["action_date"] for e in events], ["2019-03-04", "2021-06-30"])
        self.assertEqual(events[0]["cik"], "1000001")
        self.assertEqual(events[0]["name"], "Example Corp")
        self.assertEqual(events[0]["rating_subtype"], "Issuer")
        self.assertEqual(events[0]["sec_class"], "Corporate")


if __name__ == "__main__":
    unittest.main()
