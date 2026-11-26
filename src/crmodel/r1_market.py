"""Streaming R1 market-index runner (private VM only)."""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import io
import json
import re
import sys
import zipfile
from decimal import Decimal
from pathlib import Path

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError:
    pa = None
    pq = None

from . import market_index

_NEEDED = (
    "PERMNO", "date", "SHRCD", "PRC", "RET", "SHROUT", "vwretd",
)
_FILE_RE = re.compile(r"^CRSP_DSF_(\d{4})_Q([1-4])\.parquet$")
_COMMON = {10, 11}


class InputError(Exception):
    """Bad or missing input; the CLI maps this to exit status 2."""


def _dec(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    text = str(value).strip()
    if not text or text.casefold() in ("nan", "none", "null"):
        return None
    try:
        return Decimal(text)
    except Exception:
        return None


def _day(value):
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value)[:10])


def _permno(value):
    if value is None:
        return ""
    try:
        return str(int(value))
    except (TypeError, ValueError):
        text = str(value).strip()
        try:
            return str(int(float(text)))
        except (TypeError, ValueError):
            return text


def _same(left, right):
    a, b = _dec(left), _dec(right)
    if a is not None and b is not None:
        return a == b
    if a is None and b is None:
        return str(left).strip() == str(right).strip()
    return False


def _code(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(str(value).strip()))
        except (TypeError, ValueError):
            return value


def _is_common(value):
    return _code(value) in _COMMON


def _row(source):
    permno = _permno(source.get("PERMNO"))
    return {
        "permno": permno,
        "_permno": permno,
        "date": _day(source.get("date")).isoformat(),
        "shrcd": _code(source.get("SHRCD")),
        "prc": source.get("PRC"),
        "ret": source.get("RET"),
        "shrout": source.get("SHROUT"),
        "vwretd": source.get("vwretd"),
    }


def _parquet_files(dsf_dir):
    if not dsf_dir.is_dir():
        raise InputError("dsf-dir is not a directory")
    found = []
    for path in dsf_dir.glob("CRSP_DSF_*_Q*.parquet"):
        match = _FILE_RE.match(path.name)
        if match:
            found.append((int(match.group(1)), int(match.group(2)), path))
    if not found:
        raise InputError("no DSF parquet files found")
    return [path for _, _, path in sorted(found)]


def _compound(returns):
    value = Decimal(1)
    for ret in returns:
        value *= Decimal(1) + ret
    return value - Decimal(1)


def _zip_member(archive):
    members = [name for name in archive.namelist() if not name.endswith("/")]
    if len(members) != 1:
        raise InputError("dsf-zip must hold exactly one CSV member")
    return members[0]


def _zip_date_range(path):
    if not path.is_file():
        raise InputError("dsf-zip is not a file")
    with zipfile.ZipFile(str(path)) as archive:
        with archive.open(_zip_member(archive)) as raw:
            reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
            header = next(reader, None)
            if not header or "date" not in header:
                raise InputError("dsf-zip CSV is missing needed columns")
            date_idx = header.index("date")
            lo = hi = None
            for row in reader:
                if date_idx >= len(row):
                    continue
                day = row[date_idx][:10]
                if not day:
                    continue
                if lo is None or day < lo:
                    lo = day
                if hi is None or day > hi:
                    hi = day
    return lo, hi


def _write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)


class Runner:
    def __init__(self, zip_range=(None, None)):
        self.zip_lo, self.zip_hi = zip_range
        self.carry = {}
        self.last_emitted = None
        self.daily = []
        self.parquet_index = {}
        self.vw_by_date = collections.defaultdict(set)
        self.vw_first = {}
        self.overlap_rows = 0
        self.overlap_differ = 0
        self.rows_read = 0
        self.rows_common = 0

    def _note_vw(self, row):
        value = _dec(row.get("vwretd"))
        if value is None:
            return
        day = _day(row["date"])
        self.vw_by_date[day].add(value)
        self.vw_first.setdefault(day, value)

    def _update_carry(self, rows):
        for row in rows:
            key = row["_permno"]
            prior = self.carry.get(key)
            if prior is None or _day(row["date"]) >= _day(prior["date"]):
                self.carry[key] = row

    def _chunk(self, rows):
        if not rows:
            return
        built = market_index.daily_vw(list(self.carry.values()) + rows)
        for day, value in built:
            if self.last_emitted is not None and day <= self.last_emitted:
                continue
            self.daily.append((day, value))
            self.last_emitted = day
        self._update_carry(rows)

    def parquet_chunk(self, path):
        if pq is None:
            raise InputError("pyarrow is required to read parquet")
        table = pq.read_table(str(path), columns=list(_NEEDED))
        rows = [_row(source) for source in table.to_pylist()]
        self.rows_read += len(rows)
        for row in rows:
            self._note_vw(row)
            if _is_common(row["shrcd"]):
                self.rows_common += 1
            if self.zip_lo is not None and not (
                    self.zip_lo <= row["date"] <= self.zip_hi):
                continue
            key = (row["_permno"], row["date"])
            self.parquet_index[key] = (row["ret"], row["prc"], row["shrout"])
        self._chunk(rows)

    def _differ(self, key, row):
        ret, prc, shrout = self.parquet_index[key]
        return not (
            _same(ret, row["ret"]) and _same(prc, row["prc"])
            and _same(shrout, row["shrout"])
        )

    def zip_chunks(self, path):
        if not path.is_file():
            raise InputError("dsf-zip is not a file")
        with zipfile.ZipFile(str(path)) as archive:
            with archive.open(_zip_member(archive)) as raw:
                reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
                header = next(reader, None)
                if not header or not set(_NEEDED) <= set(header):
                    raise InputError("dsf-zip CSV is missing needed columns")
                idx = {name: header.index(name) for name in _NEEDED}
                i_permno = idx["PERMNO"]
                i_date = idx["date"]
                i_shrcd = idx["SHRCD"]
                i_ret = idx["RET"]
                i_prc = idx["PRC"]
                i_shrout = idx["SHROUT"]
                i_vw = idx["vwretd"]

                carry = {}
                for permno, crow in self.carry.items():
                    if _is_common(crow.get("shrcd")):
                        carry[permno] = (crow["date"], _dec(crow.get("prc")), _dec(crow.get("shrout")))

                day_num = collections.defaultdict(Decimal)
                day_den = collections.defaultdict(Decimal)
                out_of_order = {}
                parquet_index = self.parquet_index
                vw_by_date = self.vw_by_date
                vw_first = self.vw_first
                day_cache = {}

                for raw_row in reader:
                    self.rows_read += 1
                    date_s = raw_row[i_date][:10]
                    vw_raw = raw_row[i_vw]
                    if vw_raw:
                        vw_val = _dec(vw_raw)
                        if vw_val is not None:
                            d_obj = day_cache.get(date_s)
                            if d_obj is None:
                                d_obj = dt.date.fromisoformat(date_s)
                                day_cache[date_s] = d_obj
                            vw_by_date[d_obj].add(vw_val)
                            if d_obj not in vw_first:
                                vw_first[d_obj] = vw_val

                    shrcd_raw = raw_row[i_shrcd]
                    is_comm = _is_common(shrcd_raw)
                    if is_comm:
                        self.rows_common += 1

                    permno = _permno(raw_row[i_permno])
                    if parquet_index:
                        key = (permno, date_s)
                        if key in parquet_index:
                            self.overlap_rows += 1
                            ret_r, prc_r, shr_r = raw_row[i_ret], raw_row[i_prc], raw_row[i_shrout]
                            if self._differ(key, {"ret": ret_r, "prc": prc_r, "shrout": shr_r}):
                                self.overlap_differ += 1
                            continue

                    if not is_comm:
                        continue

                    ret_d = _dec(raw_row[i_ret])
                    prc_d = _dec(raw_row[i_prc])
                    shr_d = _dec(raw_row[i_shrout])

                    if permno in out_of_order:
                        out_of_order[permno].append((date_s, ret_d, prc_d, shr_d))
                        continue

                    prior = carry.get(permno)
                    if prior is None:
                        carry[permno] = (date_s, prc_d, shr_d)
                    elif date_s >= prior[0]:
                        p_prc, p_shr = prior[1], prior[2]
                        if ret_d is not None and p_prc is not None and p_shr is not None:
                            mcap = abs(p_prc) * p_shr
                            if mcap > 0:
                                day_num[date_s] += ret_d * mcap
                                day_den[date_s] += mcap
                        carry[permno] = (date_s, prc_d, shr_d)
                    else:
                        seed = []
                        orig = self.carry.get(permno)
                        if orig is not None and _is_common(orig.get("shrcd")):
                            seed.append((orig["date"], _dec(orig.get("ret")), _dec(orig.get("prc")), _dec(orig.get("shrout"))))
                        seed.append((prior[0], None, prior[1], prior[2]))
                        seed.append((date_s, ret_d, prc_d, shr_d))
                        out_of_order[permno] = seed

                for permno, items in out_of_order.items():
                    items.sort(key=lambda it: it[0])
                    for j in range(1, len(items)):
                        c_date, c_ret, _, _ = items[j]
                        _, _, p_prc, p_shr = items[j - 1]
                        if c_ret is not None and p_prc is not None and p_shr is not None:
                            mcap = abs(p_prc) * p_shr
                            if mcap > 0:
                                day_num[c_date] += c_ret * mcap
                                day_den[c_date] += mcap
                    last = items[-1]
                    carry[permno] = (last[0], last[2], last[3])

                for permno, (d_s, prc_d, shr_d) in carry.items():
                    self.carry[permno] = {
                        "permno": permno, "_permno": permno, "date": d_s,
                        "shrcd": 10, "ret": None, "prc": prc_d, "shrout": shr_d, "vwretd": None,
                    }

                for date_s in sorted(day_den):
                    den = day_den[date_s]
                    if den <= 0:
                        continue
                    day = day_cache.get(date_s) or _day(date_s)
                    if self.last_emitted is not None and day <= self.last_emitted:
                        continue
                    self.daily.append((day, day_num[date_s] / den))
                    self.last_emitted = day

    def msi_rows(self, path):
        if pq is None:
            raise InputError("pyarrow is required to read parquet")
        if not path.is_file():
            raise InputError("msi parquet is not a file")
        table = pq.read_table(str(path), columns=["date", "vwretd"])
        rows = []
        for source in table.to_pylist():
            rows.append({
                "month": _day(source["date"]).strftime("%Y-%m"),
                "vwretd": source["vwretd"],
            })
        return rows


def _render(out, runner, msi_rows):
    built_by_day = dict(runner.daily)
    crsp_by_month = collections.defaultdict(dict)
    for day in sorted(runner.vw_first):
        crsp_by_month[day.strftime("%Y-%m")][day] = runner.vw_first[day]
    built_by_month = collections.defaultdict(dict)
    for day, value in runner.daily:
        built_by_month[day.strftime("%Y-%m")][day] = value

    covered, not_covered = [], []
    for month in sorted(crsp_by_month):
        dates = set(crsp_by_month[month])
        if dates <= set(built_by_month.get(month, {})):
            covered.append(month)
        else:
            not_covered.append(month)

    msi_by_month = {row["month"]: row for row in msi_rows}
    msi_restricted = [msi_by_month[m] for m in covered if m in msi_by_month]
    covered_set = set(covered)
    built_restricted = [(day, value) for day, value in runner.daily
                        if day.strftime("%Y-%m") in covered_set]
    crsp_restricted = [(day, runner.vw_first[day]) for month in covered
                       for day in sorted(crsp_by_month[month])]
    bad_built = market_index.monthly_check(built_restricted, msi_restricted)
    bad_crsp = market_index.monthly_check(crsp_restricted, msi_restricted)

    crsp_days = sorted(runner.vw_first)
    out.mkdir(parents=True, exist_ok=True)
    _write_csv(
        out / "daily.csv",
        ["date", "built_vw", "crsp_vwretd"],
        [[day.isoformat(), str(built_by_day[day]) if day in built_by_day else "",
          str(runner.vw_first[day])] for day in crsp_days],
    )

    month_rows = []
    max_built, max_crsp = Decimal(0), Decimal(0)
    for month in covered:
        built = _compound(built_by_month[month].values())
        crsp_daily = _compound(crsp_by_month[month].values())
        expected = _dec(msi_by_month.get(month, {}).get("vwretd"))
        diff_built = abs(built - expected) if expected is not None else None
        diff_crsp = abs(crsp_daily - expected) if expected is not None else None
        if diff_built is not None:
            max_built = max(max_built, diff_built)
        if diff_crsp is not None:
            max_crsp = max(max_crsp, diff_crsp)
        month_rows.append([
            month, str(built), str(crsp_daily),
            "" if expected is None else str(expected),
            "" if diff_built is None else str(diff_built),
            "" if diff_crsp is None else str(diff_crsp),
        ])
    _write_csv(
        out / "months.csv",
        ["month", "built", "crsp_daily", "msi", "diff_built", "diff_crsp"],
        month_rows,
    )

    summary = {
        "first_date": crsp_days[0].isoformat() if crsp_days else None,
        "last_date": crsp_days[-1].isoformat() if crsp_days else None,
        "n_days": len(crsp_days),
        "n_days_built": len(built_by_day),
        "n_months_covered": len(covered),
        "months_not_covered": not_covered,
        "bad_built": bad_built,
        "bad_crsp_daily": bad_crsp,
        "max_diff_built": str(max_built),
        "max_diff_crsp": str(max_crsp),
        "overlap_rows": runner.overlap_rows,
        "overlap_differ": runner.overlap_differ,
        "multi_vwretd_dates": sum(
            1 for values in runner.vw_by_date.values() if len(values) > 1),
        "rows_read": runner.rows_read,
        "rows_common": runner.rows_common,
    }
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if not_covered and sorted(crsp_by_month)[0] == not_covered[0]:
        print("note: first month " + not_covered[0] + " not covered (no prior day)",
              file=sys.stderr)
    return 3 if bad_crsp else 0


def _run(args):
    zip_path = Path(args.dsf_zip)
    zip_range = _zip_date_range(zip_path)
    runner = Runner(zip_range)
    for path in _parquet_files(Path(args.dsf_dir)):
        runner.parquet_chunk(path)
    runner.zip_chunks(zip_path)
    msi_rows = runner.msi_rows(Path(args.msi))
    return _render(Path(args.out), runner, msi_rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Streaming R1 market-index runner")
    parser.add_argument("--dsf-dir", required=True)
    parser.add_argument("--dsf-zip", required=True)
    parser.add_argument("--msi", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    errors = (InputError, OSError, ValueError, KeyError, zipfile.BadZipFile, csv.Error)
    if pa is not None:
        errors += (pa.ArrowException,)
    try:
        return _run(args)
    except errors as exc:
        print("error: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
