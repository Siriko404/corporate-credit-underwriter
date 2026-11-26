"""G113 (Item 13 MOODYS-CSV): JSON column-map driven Moody's CSV parser and 2024-11 window note."""
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src"))

from crmodel import moodys_csv  # noqa: E402


class MoodysCsvTest(unittest.TestCase):
    def test_parses_three_synthetic_csvs_using_json_map(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            cmap = {
                "agency": "Moody's",
                "end_date": "2024-11-15",
                "test_window_end": "2024-11",
                "columns": {
                    "obligor_id": ["MDY_ID"],
                    "name": ["ORG_NAME"],
                    "lei": ["LEI_CODE"],
                    "cik": ["SEC_CIK"],
                    "action_date": ["EFF_DATE"],
                    "grade": ["RTG"],
                    "rating_type": ["RTG_TYPE"],
                    "rating_subtype": ["RTG_SUB"],
                    "sec_class": ["SECTOR"],
                },
            }
            cmap_path = td / "map.json"
            cmap_path.write_text(json.dumps(cmap), encoding="utf-8")

            headers = ["MDY_ID", "ORG_NAME", "LEI_CODE", "SEC_CIK", "EFF_DATE", "RTG", "RTG_TYPE", "RTG_SUB", "SECTOR"]
            batches = [
                [["1", "ALPHA CORP", "LEI1", "1000000001", "2023-05-01", "Baa2", "LT Corporate Family Ratings", "", "Corporate"]],
                [["2", "BETA INC", "LEI2", "1000000002", "2024-11-15", "Ba1", "LT Corporate Family Ratings", "", "Corporate"]],
                [
                    ["3", "LATE CO", "LEI3", "1000000003", "2024-12-01", "A3", "LT Corporate Family Ratings", "", "Corporate"],
                    ["4", "WITHDRAWN CO", "LEI4", "1000000004", "2024-06-01", "WR", "LT Corporate Family Ratings", "", "Corporate"],
                ],
            ]
            for i, rows in enumerate(batches, 1):
                with (td / f"part{i}.csv").open("w", encoding="utf-8", newline="") as fh:
                    w = csv.writer(fh)
                    w.writerow(headers)
                    w.writerows(rows)

            events = moodys_csv.parse_csvs(td, column_map=cmap_path)
            self.assertEqual(len(events), 2)
            self.assertEqual([e["grade"] for e in events], ["Baa2", "Ba1"])
            self.assertEqual([e["agency"] for e in events], ["Moody's", "Moody's"])
            self.assertEqual([e["notch"] for e in events], [9, 11])
            self.assertEqual(moodys_csv.test_window_note(cmap_path), "Moody's test window ends 2024-11")


if __name__ == "__main__":
    unittest.main()
