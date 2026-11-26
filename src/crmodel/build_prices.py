"""Build the run-time prices.json consumed by crmodel.infer (run by the data user on the VM)."""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path


def _read_cpi(path: Path) -> dict[str, float]:
    out: dict[str, float] = {}
    with Path(path).open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            raw_yr = row.get("year") or row.get("Year") or str(row.get("DATE") or row.get("date") or "")[:4]
            raw_val = row.get("cpi") or row.get("CPI") or row.get("value") or row.get("CPIAUCSL")
            if raw_yr and raw_val:
                try:
                    yr = str(int(str(raw_yr).strip()))
                    val = float(raw_val)
                    out[yr] = val
                except ValueError:
                    continue
    return out


def _read_index(path: Path) -> list[list]:
    rows: list[list] = []
    with Path(path).open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            day = str(row.get("date") or row.get("DATE") or "")[:10]
            ret = row.get("vwretd") if "vwretd" in row else row.get("ret")
            if day and ret not in (None, ""):
                try:
                    rows.append([day, float(ret)])
                except ValueError:
                    continue
    rows.sort(key=lambda x: x[0])
    return rows


def _read_stocks(path: Path) -> dict[str, list[list]]:
    stocks: dict[str, list[list]] = {}
    with Path(path).open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            key = str(row.get("stock_key") or row.get("permno") or row.get("PERMNO") or "").strip()
            day = str(row.get("date") or row.get("DATE") or "")[:10]
            if not key or not day:
                continue
            try:
                ret = float(row["ret"]) if row.get("ret") not in (None, "") else None
                prc = float(row["prc"]) if row.get("prc") not in (None, "") else None
                shrout = float(row["shrout"]) if row.get("shrout") not in (None, "") else None
            except ValueError:
                continue
            stocks.setdefault(key, []).append([day, ret, prc, shrout])
    for key in stocks:
        stocks[key].sort(key=lambda x: x[0])
    return stocks


def _fy_means_from_panel(panel_path: Path, split_year: int | None = None) -> dict[str, float]:
    betas, ses = [], []
    with Path(panel_path).open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            if split_year is not None:
                raw_fy = row.get("fy") or row.get("fiscal_year")
                if raw_fy and int(raw_fy) > split_year:
                    continue
            for col, bucket in (("beta", betas), ("se", ses)):
                val = row.get(col)
                if val not in (None, ""):
                    try:
                        f = float(val)
                        if f == f:
                            bucket.append(f)
                    except ValueError:
                        pass
    return {
        "beta": (sum(betas) / len(betas)) if betas else 1.0,
        "se": (sum(ses) / len(ses)) if ses else 1.0,
    }


def build_prices(
    *,
    stocks_csv: Path,
    index_csv: Path,
    cpi_csv: Path,
    out_path: Path,
    panel_csv: Path | None = None,
    split_year: int | None = None,
) -> dict:
    payload = {
        "stocks": _read_stocks(Path(stocks_csv)),
        "index": _read_index(Path(index_csv)),
        "cpi": _read_cpi(Path(cpi_csv)),
        "fy_means": _fy_means_from_panel(Path(panel_csv), split_year) if panel_csv else {"beta": 1.0, "se": 1.0},
    }
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
    return payload


def links_from_licensed(compustat_rows, ccm_rows):
    """CIK -> [[stock_key, link_start, link_end], ...] with the Compustat+CCM rules of r1_labels.map_permnos."""
    from . import r1_labels as L
    gvkeys = {}
    for row in compustat_rows or []:
        cik = L._cik(L._pick(row, ("cik", "cd_central_index_key")))
        gvkey = L._numstr(L._pick(row, ("gvkey", "GVKEY")))
        if cik and gvkey:
            gvkeys.setdefault(cik, set()).add(gvkey)
    windows = {}
    for row in ccm_rows or []:
        if (str(L._pick(row, ("linkprim",))).strip().upper() not in L._LINKPRIM
                or str(L._pick(row, ("linktype",))).strip().upper() not in L._LINKTYPE):
            continue
        gvkey = L._numstr(L._pick(row, ("gvkey", "GVKEY")))
        permno = L._permno(L._pick(row, ("lpermno", "permno")))
        if gvkey and permno:
            lo, hi = L._window(L._pick(row, ("linkdt",)), L._pick(row, ("linkenddt",)))
            windows.setdefault(gvkey, set()).add((permno, lo.isoformat(), hi.isoformat()))
    out = {}
    for cik, keys in gvkeys.items():
        rows = sorted({w for g in keys for w in windows.get(g, ())})
        if rows:
            out[cik] = [list(w) for w in rows]
    return out


def build_licensed(*, dsf_dir, dsf_zip, compustat, ccm, cpi_csv, lo, hi, out_path):
    """Run-time price file from the licensed files with the training loaders (data user on the VM only).

    stocks: r2_panel.load_market rows (day, ret, prc, shrout) for every CIK-linked stock key, lo..hi;
    index: the licensed daily value-weighted return (vwretd) from the same rows; cpi_monthly: r2_panel.load_cpi;
    links: links_from_licensed. No fy_means here: infer reads the training divisors from the model dir.
    """
    import datetime as dt
    from . import r1_labels, r2_panel
    links = links_from_licensed(
        r1_labels.load_compustat(compustat),
        r1_labels._read_parquet(ccm, ("gvkey", "linkprim", "linktype", "lpermno", "linkdt", "linkenddt")))
    keys = sorted({w[0] for rows in links.values() for w in rows}, key=int)
    lo_d, hi_d = dt.date.fromisoformat(str(lo)), dt.date.fromisoformat(str(hi))
    stock_lists, index, _kept = r2_panel.load_market(dsf_dir, dsf_zip, keys, lo_d, hi_d)
    day = lambda d: d.isoformat() if hasattr(d, "isoformat") else str(d)[:10]
    payload = {
        "stocks": {str(k): [[day(r[0]), r[1], r[2], r[3]] for r in rows] for k, rows in stock_lists.items()},
        "index": [[day(d), v] for d, v in index],
        "cpi_monthly": {str(k): v for k, v in r2_panel.load_cpi(cpi_csv).items()},
        "links": links,
        "window": [str(lo), str(hi)],
    }
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
    return {"stocks": len(payload["stocks"]), "index_days": len(payload["index"]),
            "links": len(links), "data_end": payload["index"][-1][0] if payload["index"] else None}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Build run-time prices.json for crmodel.infer (data user only).")
    p.add_argument("--stocks-csv", type=Path, required=True)
    p.add_argument("--index-csv", type=Path, required=True)
    p.add_argument("--cpi-csv", type=Path, required=True)
    p.add_argument("--panel-csv", type=Path, default=None)
    p.add_argument("--split-year", type=int, default=None)
    p.add_argument("--out", type=Path, required=True)
    return p


def build_licensed_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Build run-time prices.json from the licensed files (data user only).")
    p.add_argument("--licensed", action="store_true", required=True)
    for name in ("--dsf-dir", "--dsf-zip", "--compustat", "--ccm", "--cpi", "--out"):
        p.add_argument(name, type=Path, required=True)
    p.add_argument("--lo", required=True)
    p.add_argument("--hi", required=True)
    return p


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--licensed" in argv:
        a = build_licensed_parser().parse_args(argv)
        summary = build_licensed(dsf_dir=a.dsf_dir, dsf_zip=a.dsf_zip, compustat=a.compustat, ccm=a.ccm,
                                 cpi_csv=a.cpi, lo=a.lo, hi=a.hi, out_path=a.out)
        print(json.dumps(summary, sort_keys=True))
        return 0
    args = build_parser().parse_args(argv)
    build_prices(
        stocks_csv=args.stocks_csv,
        index_csv=args.index_csv,
        cpi_csv=args.cpi_csv,
        out_path=args.out,
        panel_csv=args.panel_csv,
        split_year=args.split_year,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
