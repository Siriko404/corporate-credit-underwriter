"""G114 (Item 14 ZIP-SLOW): linear-time zip_chunks matches market_index.daily_vw in date-major and permno-major orders."""
import csv
import io
import sys
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src"))

from crmodel import market_index, r1_market  # noqa: E402


def _write_zip(path: Path, rows: list[list]):
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
        with zf.open("dsf.csv", "w") as raw:
            buf = io.TextIOWrapper(raw, encoding="utf-8", newline="")
            w = csv.writer(buf)
            w.writerow(["PERMNO", "date", "SHRCD", "RET", "PRC", "SHROUT", "vwretd"])
            w.writerows(rows)
            buf.flush()


class ZipLinearTest(unittest.TestCase):
    def test_date_major_and_permno_major_match_daily_vw(self):
        start = date(2024, 1, 2)
        days = [(start + timedelta(days=d)).isoformat() for d in range(8)]
        date_rows = []
        dict_rows = []
        for di, ds in enumerate(days):
            for pi in range(10):
                pno = 10000 + pi
                ret = f"{0.005 * (pi % 3 + 1):.4f}"
                prc = f"{10 + pi + di * 0.5:.2f}"
                shr = f"{100 * (pi + 1)}"
                date_rows.append([pno, ds, 10, ret, prc, shr, "0.01"])
                dict_rows.append({"permno": pno, "date": ds, "shrcd": 10, "ret": ret, "prc": prc, "shrout": shr})
        permno_rows = sorted(date_rows, key=lambda r: (r[0], r[1]))

        expected = market_index.daily_vw(dict_rows)
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            zd = td / "date.zip"
            zp = td / "permno.zip"
            _write_zip(zd, date_rows)
            _write_zip(zp, permno_rows)

            rd = r1_market.Runner(r1_market._zip_date_range(zd))
            rd.zip_chunks(zd)
            rp = r1_market.Runner(r1_market._zip_date_range(zp))
            rp.zip_chunks(zp)

            self.assertEqual(rd.daily, expected)
            self.assertEqual(rp.daily, expected)


if __name__ == "__main__":
    unittest.main()
