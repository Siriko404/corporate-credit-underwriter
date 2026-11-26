"""G208 (Item 14 MOODYS-WIRING): custom column map, required-field error, date_formats, CIK/LEI/name linking, and 2024-11 window."""
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src"))

from crmodel import moodys_csv, run_agency  # noqa: E402


class MoodysWiringTest(unittest.TestCase):
    def test_missing_required_logical_field_raises_not_silent_zero(self):
        with tempfile.TemporaryDirectory() as td:
            csv_path = Path(td) / "bad.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["ORG_NM", "LEI", "RTG_TXT", "RTG_CLASS_DESC"])
                w.writeheader()
                w.writerow({"ORG_NM": "Acme Corp", "LEI": "123", "RTG_TXT": "Ba2", "RTG_CLASS_DESC": "CFR"})
            with self.assertRaises(ValueError) as ctx:
                moodys_csv.parse_csvs(csv_path)
            self.assertIn("obligor_id", str(ctx.exception))

    def test_custom_map_date_format_and_three_tier_linking(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            cmap = td / "custom_map.json"
            cmap.write_text(json.dumps({
                "agency": "Moody's",
                "end_date": "2024-11-15",
                "test_window_end": "2024-11",
                "date_formats": {"action_date": "%d.%m.%Y"},
                "columns": {
                    "obligor_id": ["MY_ID"],
                    "name": ["MY_NAME"],
                    "lei": ["MY_LEI"],
                    "cik": ["MY_CIK"],
                    "action_date": ["MY_DATE"],
                    "grade": ["MY_GRADE"],
                    "rating_type": ["MY_TYPE"],
                },
            }), encoding="utf-8")
            csv_path = td / "m.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["MY_ID", "MY_NAME", "MY_LEI", "MY_CIK", "MY_DATE", "MY_GRADE", "MY_TYPE"])
                w.writeheader()
                # 1. Direct CIK link
                w.writerow({"MY_ID": "O1", "MY_NAME": "Alpha Inc", "MY_LEI": "", "MY_CIK": "1001", "MY_DATE": "10.05.2022", "MY_GRADE": "Ba1", "MY_TYPE": "CFR"})
                # 2. LEI link
                w.writerow({"MY_ID": "O2", "MY_NAME": "Beta LLC", "MY_LEI": "LEI222", "MY_CIK": "", "MY_DATE": "12.06.2023", "MY_GRADE": "Baa2", "MY_TYPE": "CFR"})
                # 3. Name matcher link
                w.writerow({"MY_ID": "O3", "MY_NAME": "Gamma Holdings, Inc.", "MY_LEI": "", "MY_CIK": "", "MY_DATE": "01.11.2024", "MY_GRADE": "B2", "MY_TYPE": "CFR"})
                # 4. After 2024-11-15 cutoff -> excluded
                w.writerow({"MY_ID": "O4", "MY_NAME": "Delta Corp", "MY_LEI": "", "MY_CIK": "1004", "MY_DATE": "20.11.2024", "MY_GRADE": "B1", "MY_TYPE": "CFR"})

            events = moodys_csv.parse_csvs(csv_path, column_map=cmap)
            self.assertEqual(len(events), 3)
            self.assertEqual([e["action_date"] for e in events], ["2022-05-10", "2023-06-12", "2024-11-01"])

            issuers = [
                {"cik": "0000001001", "name": "Alpha Inc", "lei": ""},
                {"cik": "0000001002", "name": "Beta Different Name", "lei": "LEI222"},
                {"cik": "0000001003", "name": "GAMMA HOLDINGS INC", "lei": ""},
            ]
            res = moodys_csv.link_events(events, issuers)
            self.assertEqual(res["linked_obligors"], 3)
            self.assertAlmostEqual(res["link_rate"], 1.0)
            self.assertEqual(res["by_method"], {"cik": 1, "lei": 1, "name": 1})

            # End-to-end below-minimum Moody's reports moodys: not linked: <reason>
            feats = {("0000001001", 2022): {"f1": 1.0}, ("0000001002", 2023): {"f1": 2.0}, ("0000001003", 2024): {"f1": 3.0}}
            md = td / "RESULTS-A.md"
            out = run_agency.run_agency(
                "moodys", out_dir=td / "m_out", results_md=md, lock_dir=td / "locks", min_labels=10,
                moodys_csv_path=csv_path, moodys_map=cmap, issuers=issuers, features_by_cik_fy=feats,
            )
            self.assertEqual(out["status"], "not_linked")
            md_text = md.read_text(encoding="utf-8")
            self.assertIn("moodys: not linked:", md_text)
            self.assertIn("Moody's test window ends 2024-11", md_text)
            self.assertIn("Moody's obligor link rate: 3/3 (100.0%)", md_text)


if __name__ == "__main__":
    unittest.main()
