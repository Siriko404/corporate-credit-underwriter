"""Streaming R1 market-index runner tests (synthetic data only)."""
import csv
import datetime as dt
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from decimal import Decimal
from pathlib import Path

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError:
    raise unittest.SkipTest("pyarrow absent")

_ROOT = Path(__file__).resolve().parents[2]
for _part in ("src",):
    _path = str(_ROOT / _part)
    if _path not in sys.path:
        sys.path.insert(0, _path)

from crmodel import r1_market

_DSF_TYPES = {
    "PERMNO": pa.int64(),
    "date": pa.string(),
    "SHRCD": pa.float64(),
    "PRC": pa.float64(),
    "RET": pa.string(),
    "SHROUT": pa.float64(),
    "vwretd": pa.float64(),
}


def _ds(day, permno, ret, prc, shrout, shrcd=10.0, vw=0.0):
    return {
        "PERMNO": int(permno), "date": day, "SHRCD": float(shrcd),
        "PRC": float(prc), "RET": ret, "SHROUT": float(shrout),
        "vwretd": float(vw),
    }


def _base_spec():
    return {
        "CRSP_DSF_2020_Q4.parquet": [
            _ds("2020-12-31", 1, None, 10, 100),
            _ds("2020-12-31", 2, None, 20, 50),
        ],
        "CRSP_DSF_2021_Q1.parquet": [
            _ds("2021-01-04", 1, "0.01", 10, 100, vw=0.015),
            _ds("2021-01-04", 2, "0.02", 20, 50, vw=0.015),
            _ds("2021-01-05", 1, "-0.01", 10, 100),
            _ds("2021-01-05", 2, "0.01", 20, 50),
        ],
    }


def _write_dsf(path, rows):
    arrays = {name: pa.array([r.get(name) for r in rows], type=typ)
              for name, typ in _DSF_TYPES.items()}
    pq.write_table(pa.table(arrays), str(path))


def _csv_val(value):
    if value is None:
        return ""
    if isinstance(value, float):
        return repr(value)
    return str(value)


def _write_zip(path, rows, member="dsf.csv"):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(list(_DSF_TYPES))
    for row in rows:
        writer.writerow([_csv_val(row.get(name)) for name in _DSF_TYPES])
    with zipfile.ZipFile(str(path), "w") as archive:
        archive.writestr(member, buf.getvalue())


def _write_msi(path, rows):
    dates = pa.array([dt.date.fromisoformat(day) for day, _ in rows], type=pa.date32())
    values = pa.array([float(value) for _, value in rows], type=pa.float64())
    pq.write_table(pa.table({"date": dates, "vwretd": values}), str(path))


class Fixture:
    def __init__(self, root):
        self.root = Path(root)
        self.dsf_dir = self.root / "dsf"
        self.dsf_dir.mkdir(parents=True, exist_ok=True)
        self.zip_path = self.root / "dsf.zip"
        self.msi_path = self.root / "msi.parquet"
        self.out = self.root / "out"

    def build(self, spec, msi_rows, zip_rows=()):
        for name, rows in spec.items():
            _write_dsf(self.dsf_dir / name, rows)
        _write_zip(self.zip_path, zip_rows)
        _write_msi(self.msi_path, msi_rows)
        return self

    def args(self):
        return [
            "--dsf-dir", str(self.dsf_dir), "--dsf-zip", str(self.zip_path),
            "--msi", str(self.msi_path), "--out", str(self.out),
        ]

    def run(self):
        return r1_market.main(self.args())

    def daily(self):
        with open(self.out / "daily.csv", newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    def months(self):
        with open(self.out / "months.csv", newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    def summary(self):
        return json.loads((self.out / "summary.json").read_text(encoding="utf-8"))


class R1MarketTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fx = Fixture(self.tmp.name)

    def test_carry_across_file_boundary(self):
        self.fx.build(_base_spec(), msi_rows=[("2021-01-31", "0.015")])
        self.assertEqual(self.fx.run(), 0)
        by_day = {r["date"]: r["built_vw"] for r in self.fx.daily()}
        self.assertEqual(Decimal(by_day["2021-01-04"]), Decimal("0.015"))
        self.assertEqual(by_day["2020-12-31"], "")
        summary = self.fx.summary()
        self.assertEqual(summary["first_date"], "2020-12-31")
        self.assertEqual(summary["last_date"], "2021-01-05")
        self.assertEqual(summary["n_days"], 3)
        self.assertEqual(summary["n_days_built"], 2)

    def test_shrcd_12_excluded(self):
        spec = _base_spec()
        spec["CRSP_DSF_2021_Q1.parquet"][1]["SHRCD"] = 12.0
        self.fx.build(spec, msi_rows=[("2021-01-31", "0.015")])
        self.assertEqual(self.fx.run(), 0)
        by_day = {r["date"]: Decimal(r["built_vw"]) for r in self.fx.daily()
                  if r["built_vw"]}
        self.assertEqual(by_day["2021-01-04"], Decimal("0.01"))
        self.assertEqual(self.fx.summary()["rows_common"], 5)

    def test_non_numeric_ret_skipped(self):
        spec = _base_spec()
        spec["CRSP_DSF_2021_Q1.parquet"][1]["RET"] = "C"
        self.fx.build(spec, msi_rows=[("2021-01-31", "0.015")])
        self.assertEqual(self.fx.run(), 0)
        by_day = {r["date"]: Decimal(r["built_vw"]) for r in self.fx.daily()
                  if r["built_vw"]}
        self.assertEqual(by_day["2021-01-04"], Decimal("0.01"))

    def test_overlap_deduped_and_counted(self):
        spec = _base_spec()
        spec["CRSP_DSF_2022_Q1.parquet"] = [
            _ds("2022-01-03", 1, "0.005", 10, 100, vw=0.005),
            _ds("2022-01-04", 1, "0.01", 10, 100, vw=0.01),
        ]
        zip_rows = [
            _ds("2022-01-03", 1, "0.005", 10, 100, vw=0.005),
            _ds("2022-01-04", 1, "0.09", 10, 100, vw=0.01),
            _ds("2023-01-03", 1, "0.02", 10, 100, vw=0.02),
        ]
        msi = [("2021-01-31", "0.015"), ("2022-01-31", "0.01505"),
               ("2023-01-31", "0.02")]
        self.fx.build(spec, msi_rows=msi, zip_rows=zip_rows)
        self.assertEqual(self.fx.run(), 0)
        summary = self.fx.summary()
        self.assertEqual(summary["overlap_rows"], 2)
        self.assertEqual(summary["overlap_differ"], 1)
        self.assertEqual(summary["rows_read"], 11)
        by_day = {r["date"]: Decimal(r["built_vw"]) for r in self.fx.daily()
                  if r["built_vw"]}
        self.assertEqual(by_day["2022-01-04"], Decimal("0.01"))
        self.assertEqual(by_day["2023-01-03"], Decimal("0.02"))

    def test_months_outside_coverage_not_flagged(self):
        msi = [("1990-01-31", "0.5"), ("2020-12-31", "0.5"),
               ("2021-01-31", "0.015")]
        self.fx.build(_base_spec(), msi_rows=msi)
        self.assertEqual(self.fx.run(), 0)
        self.assertEqual(self.fx.summary()["bad_built"], [])
        self.assertEqual([r["month"] for r in self.fx.months()], ["2021-01"])

    def test_first_month_not_covered(self):
        self.fx.build(_base_spec(), msi_rows=[("2021-01-31", "0.015")])
        self.assertEqual(self.fx.run(), 0)
        self.assertIn("2020-12", self.fx.summary()["months_not_covered"])

    def test_exit_codes_on_deviation(self):
        clean = Fixture(str(Path(self.tmp.name) / "clean"))
        clean.build(_base_spec(), msi_rows=[("2021-01-31", "0.015")])
        self.assertEqual(clean.run(), 0)
        self.assertEqual(clean.summary()["bad_built"], [])
        self.assertEqual(clean.summary()["bad_crsp_daily"], [])

        built_only = Fixture(str(Path(self.tmp.name) / "built_only"))
        spec = _base_spec()
        spec["CRSP_DSF_2021_Q1.parquet"][0]["RET"] = "0.09"
        built_only.build(spec, msi_rows=[("2021-01-31", "0.015")])
        self.assertEqual(built_only.run(), 0)
        self.assertEqual(built_only.summary()["bad_built"], ["2021-01"])
        self.assertEqual(built_only.summary()["bad_crsp_daily"], [])
        self.assertEqual(Decimal(built_only.summary()["max_diff_built"]), Decimal("0.04"))

        crsp_only = Fixture(str(Path(self.tmp.name) / "crsp_only"))
        spec = _base_spec()
        for row in spec["CRSP_DSF_2021_Q1.parquet"][:2]:
            row["vwretd"] = 0.05
        crsp_only.build(spec, msi_rows=[("2021-01-31", "0.015")])
        self.assertEqual(crsp_only.run(), 3)
        self.assertEqual(crsp_only.summary()["bad_built"], [])
        self.assertEqual(crsp_only.summary()["bad_crsp_daily"], ["2021-01"])
        self.assertEqual(Decimal(crsp_only.summary()["max_diff_crsp"]), Decimal("0.035"))

        both = Fixture(str(Path(self.tmp.name) / "both"))
        both.build(_base_spec(), msi_rows=[("2021-01-31", "0.05")])
        self.assertEqual(both.run(), 3)
        self.assertEqual(both.summary()["bad_built"], ["2021-01"])
        self.assertEqual(both.summary()["bad_crsp_daily"], ["2021-01"])

    def test_parquet_index_bounded_to_zip_window(self):
        spec = _base_spec()
        spec["CRSP_DSF_2022_Q1.parquet"] = [
            _ds("2022-01-03", 1, "0.005", 10, 100, vw=0.005),
            _ds("2022-01-04", 1, "0.01", 10, 100, vw=0.01),
        ]
        zip_rows = [
            _ds("2022-01-03", 1, "0.005", 10, 100, vw=0.005),
            _ds("2022-01-04", 1, "0.09", 10, 100, vw=0.01),
            _ds("2023-01-03", 1, "0.02", 10, 100, vw=0.02),
        ]
        msi = [("2021-01-31", "0.015"), ("2022-01-31", "0.01505"),
               ("2023-01-31", "0.02")]
        self.fx.build(spec, msi_rows=msi, zip_rows=zip_rows)
        window = r1_market._zip_date_range(self.fx.zip_path)
        self.assertEqual(window, ("2022-01-03", "2023-01-03"))
        runner = r1_market.Runner(window)
        for path in r1_market._parquet_files(self.fx.dsf_dir):
            runner.parquet_chunk(path)
        self.assertEqual(len(runner.parquet_index), 2)
        self.assertEqual(self.fx.run(), 0)
        summary = self.fx.summary()
        self.assertEqual(summary["overlap_rows"], 2)
        self.assertEqual(summary["overlap_differ"], 1)
        self.assertEqual(summary["rows_read"], 11)

    def test_crsp_daily_compounding(self):
        spec = _base_spec()
        spec["CRSP_DSF_2021_Q2.parquet"] = [
            _ds("2021-04-06", 1, "0.01", 10, 100, vw=0.01),
            _ds("2021-04-06", 2, "0.01", 20, 50, vw=0.01),
            _ds("2021-04-07", 1, "0.02", 10, 100, vw=0.02),
            _ds("2021-04-07", 2, "0.02", 20, 50, vw=0.02),
        ]
        msi = [("2021-01-31", "0.015"), ("2021-04-30", "0.0302")]
        self.fx.build(spec, msi_rows=msi)
        self.assertEqual(self.fx.run(), 0)
        months = {r["month"]: r for r in self.fx.months()}
        self.assertEqual(Decimal(months["2021-04"]["crsp_daily"]), Decimal("0.0302"))
        self.assertEqual(Decimal(months["2021-04"]["built"]), Decimal("0.0302"))

    def test_multi_vwretd_dates_counted(self):
        spec = _base_spec()
        spec["CRSP_DSF_2021_Q1.parquet"].append(
            _ds("2021-01-04", 3, "0.5", 10, 100, shrcd=20.0, vw=0.99))
        self.fx.build(spec, msi_rows=[("2021-01-31", "0.015")])
        self.assertEqual(self.fx.run(), 0)
        self.assertEqual(self.fx.summary()["multi_vwretd_dates"], 1)

    def test_bad_input_exit(self):
        code = r1_market.main([
            "--dsf-dir", str(Path(self.tmp.name) / "missing"),
            "--dsf-zip", str(self.fx.zip_path), "--msi", str(self.fx.msi_path),
            "--out", str(self.fx.out),
        ])
        self.assertEqual(code, 2)

    def test_module_cli(self):
        self.fx.build(_base_spec(), msi_rows=[("2021-01-31", "0.015")])
        env = dict(os.environ)
        pp = [str(_ROOT / "src")]
        if env.get("PYTHONPATH"):
            pp.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(pp)
        proc = subprocess.run(
            [sys.executable, "-m", "crmodel.r1_market"] + self.fx.args(),
            env=env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.fx.summary()["n_days"], 3)
        self.assertEqual(self.fx.summary()["n_days_built"], 2)


if __name__ == "__main__":
    unittest.main()
