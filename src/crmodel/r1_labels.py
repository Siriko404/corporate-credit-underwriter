"""Rating labels runner: 17g-7 archives -> 10-K company-year agency labels."""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import gzip
import json
import re
import sys
import time
import zipfile
from pathlib import Path

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError:
    pa = None
    pq = None

from . import build_panel, link_obligors, lm_headers, ratings_parser, split

_LABEL = {"sp": "S&P", "moody": "Moody's", "fitch": "Fitch"}
_FORM_10K = "10-K"
_LINKPRIM = {"P", "C"}
_LINKTYPE = {"LU", "LC"}
_OUT_SIC = ((6000, 6999), (4900, 4999))
_MAX = dt.date.max
_MIN = dt.date.min

_HEADER_COLS = {
    "cik": ("cd_central_index_key", "cik", "CIK"),
    "name": ("cd_company_conformed_name", "conformed_name", "name"),
    "filed": ("filing_date", "filed", "filingdate"),
    "fy": ("fiscal_year", "fy"),
    "sic": ("cd_standard_industrial_classification", "sic", "siccd"),
    "form": ("fv_form_type", "form", "form_type", "FORM"),
}


class InputError(Exception):
    """Bad or missing input; the CLI maps this to exit status 2."""


def _pick(row, names):
    for name in names:
        value = row.get(name)
        if value is not None and str(value).strip():
            return value
    return ""


def _numstr(value):
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else str(value)
    text = str(value).strip().strip('"')
    if re.fullmatch(r"[+-]?\d+\.0+", text):
        return text.split(".")[0]
    return text


def _cik(value):
    text = _numstr(value)
    return text.zfill(10) if text.isdigit() else ""


def _permno(value):
    return _numstr(value)


def _int(value):
    text = _numstr(value)
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def _day(value):
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if value in (None, ""):
        return None
    return dt.date.fromisoformat(str(value)[:10])


def _window(start, end):
    lo = _day(start)
    hi = _day(end)
    return (lo or _MIN, hi or _MAX)


def _namekey(value):
    return " ".join(str(value or "").upper().split())


def _detect_agency(relative):
    for part in Path(relative).parts:
        if part.lower().startswith("xbrl"):
            return "Moody's"
        label = _LABEL.get(ratings_parser._agency(part))
        if label:
            return label
    return ""


def _parse_doc(raw, agency):
    rows = []
    for row in ratings_parser.parse(raw, agency):
        rows.append(dict(row, agency=agency, series=row["rating_type"]))
    return rows


def parse_archives(root):
    """Stream every zip member / plain XML under root; return labelled rating rows."""
    root = Path(root)
    if not root.is_dir():
        raise InputError("archives is not a directory")
    rows = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        agency = _detect_agency(path.relative_to(root))
        if not agency:
            continue
        if path.suffix.lower() == ".zip":
            with zipfile.ZipFile(str(path)) as archive:
                for name in sorted(archive.namelist()):
                    if name.lower().endswith(".xml"):
                        rows.extend(_parse_doc(archive.read(name), agency))
        elif path.suffix.lower() == ".xml":
            rows.extend(_parse_doc(path.read_bytes(), agency))
    for position, row in enumerate(rows):
        row["seq"] = position
    return rows


def load_headers(path):
    """Read LM 10-K header CSV into normalized, typed row dicts."""
    path = Path(path)
    if not path.is_file():
        raise InputError("lm-header is not a file")
    headers = []
    with open(path, newline="", encoding="utf-8") as fh:
        for source in csv.DictReader(fh):
            cik = _cik(_pick(source, _HEADER_COLS["cik"]))
            if not cik:
                continue
            headers.append({
                "cik": cik,
                "name": str(_pick(source, _HEADER_COLS["name"])),
                "filed": _day(_pick(source, _HEADER_COLS["filed"])),
                "fy": _int(_pick(source, _HEADER_COLS["fy"])),
                "sic": _int(_pick(source, _HEADER_COLS["sic"])),
                "form": str(_pick(source, _HEADER_COLS["form"])).strip().upper(),
            })
    return headers


def link_ciks(ratings, headers):
    """Return {obligor_key: cik} plus {obligor_key: method} (row or name)."""
    name_links = link_obligors.link(ratings, headers)
    linked, methods = {}, {}
    for row in ratings or []:
        key = link_obligors._key(row)
        if not key or key in linked:
            continue
        cik = _cik(row.get("cik"))
        if cik:
            linked[key], methods[key] = cik, "row"
        elif key in name_links:
            linked[key], methods[key] = name_links[key], "name"
    return linked, methods


def _read_parquet(path, columns):
    if pq is None:
        raise InputError("pyarrow is required to read parquet")
    path = Path(path)
    if not path.is_file():
        raise InputError("parquet file is not a file: %s" % path.name)
    table = pq.read_table(str(path), columns=list(columns))
    return table.to_pylist()


def load_compustat(path):
    """Read optional Compustat cik -> gvkey file (CSV or parquet)."""
    path = Path(path)
    if not path.is_file():
        raise InputError("compustat file is not a file")
    if path.suffix.lower() == ".parquet":
        source = _read_parquet(path, ("cik", "gvkey"))
    else:
        with open(path, newline="", encoding="utf-8") as fh:
            source = list(csv.DictReader(fh))
    return source


def map_permnos(ciks, dates_by_cik, headers, ccm_rows, stocknames_rows,
                compustat_rows=None):
    """Map cik -> permno via Compustat+CCM, else date-valid unique name match."""
    info = {"compustat": 0, "name": 0, "ambiguous": 0, "unmapped": 0}
    mapped = {}
    if compustat_rows is not None:
        gvkeys = collections.defaultdict(set)
        for row in compustat_rows or []:
            cik = _cik(_pick(row, ("cik", "cd_central_index_key")))
            gvkey = _numstr(_pick(row, ("gvkey", "GVKEY")))
            if cik and gvkey:
                gvkeys[cik].add(gvkey)
        links = collections.defaultdict(set)
        for row in ccm_rows or []:
            if (str(_pick(row, ("linkprim",))).strip().upper() not in _LINKPRIM
                    or str(_pick(row, ("linktype",))).strip().upper() not in _LINKTYPE):
                continue
            gvkey = _numstr(_pick(row, ("gvkey", "GVKEY")))
            permno = _permno(_pick(row, ("lpermno", "permno")))
            if gvkey and permno:
                links[gvkey].add((permno,) + _window(
                    _pick(row, ("linkdt",)), _pick(row, ("linkenddt",))))
        for cik in ciks:
            candidates = set()
            for gvkey in gvkeys.get(cik, ()):
                for permno, lo, hi in links.get(gvkey, ()):
                    if any(lo <= day <= hi for day in dates_by_cik.get(cik, ())):
                        candidates.add(permno)
            if len(candidates) == 1:
                mapped[cik] = candidates.pop()
                info["compustat"] += 1
            elif candidates:
                info["ambiguous"] += 1
            else:
                info["unmapped"] += 1
        return mapped, info

    names = collections.defaultdict(set)
    for header in headers or []:
        if header["cik"] and header["name"]:
            names[header["cik"]].add(_namekey(header["name"]))
    stocks = collections.defaultdict(set)
    for row in stocknames_rows or []:
        permno = _permno(_pick(row, ("permno", "PERMNO")))
        key = _namekey(_pick(row, ("comnam",)))
        if permno and key:
            stocks[key].add((permno,) + _window(
                _pick(row, ("namedt",)), _pick(row, ("nameenddt",))))
    for cik in ciks:
        candidates = set()
        for key in names.get(cik, ()):
            for permno, lo, hi in stocks.get(key, ()):
                if any(lo <= day <= hi for day in dates_by_cik.get(cik, ())):
                    candidates.add(permno)
        if len(candidates) == 1:
            mapped[cik] = candidates.pop()
            info["name"] += 1
        elif candidates:
            info["ambiguous"] += 1
        else:
            info["unmapped"] += 1
    return mapped, info


def _in_scope(sic):
    return sic is None or not any(lo <= sic <= hi for lo, hi in _OUT_SIC)


def build_labels(ratings, linked, permnos, headers):
    """Label each in-scope 10-K with rating state on filing_date + 1 day."""
    actions = collections.defaultdict(lambda: collections.defaultdict(list))
    for row in ratings or []:
        key = link_obligors._key(row)
        cik = linked.get(key)
        if not cik or cik not in permnos:
            continue
        actions[cik][row["agency"]].append(row)
    labels = []
    for header in headers or []:
        if header["form"] != _FORM_10K or not _in_scope(header["sic"]):
            continue
        cik = header["cik"]
        if cik not in permnos:
            continue
        filed = header["filed"]
        if filed is None:
            continue
        for agency in sorted(actions.get(cik, {})):
            state = build_panel.rating_state(
                actions[cik][agency], filed + dt.timedelta(days=1))
            if state is None:
                continue
            labels.append({
                "cik": cik,
                "filing_date": filed.isoformat(),
                "fiscal_year": header["fy"] if header["fy"] is not None else filed.year,
                "agency": agency,
                "notch": state["notch"],
                "grade": state["grade"],
            })
    labels.sort(key=lambda row: (row["cik"], row["filing_date"], row["agency"]))
    return labels


def _minimums():
    return {
        "min_train_years": split.MIN_TRAIN_YEARS,
        "min_train_n": split.MIN_TRAIN_N,
        "min_train_firms": split.MIN_TRAIN_FIRMS,
        "min_test_n": split.MIN_TEST_N,
        "min_categories": split.MIN_CATEGORIES,
        "embargo_days": split.EMBARGO_DAYS,
    }


def _coverage_and_embargo(panel, year):
    coverage = split.coverage(panel, year)
    embargo = {}
    for agency in coverage:
        fit = [split._filed(r) for r in panel
               if r["fy"] <= year and r["agency"] == agency]
        val = [split._filed(r) for r in panel
               if r["fy"] > year and r["agency"] == agency]
        embargo[agency] = bool(fit and val and (
            max(fit) + dt.timedelta(days=split.EMBARGO_DAYS) < min(val)))
    return coverage, embargo


def choose_split(panel):
    """Lock earliest fiscal-year split meeting coverage and embargo rules."""
    years = sorted({row["fy"] for row in panel})
    result = {"split_year": None, "status": "unmet", "per_agency": {},
              "embargo": {}, "minimums": _minimums()}
    if not years:
        return result
    candidates = []
    for year in years:
        train_years = len({row["fy"] for row in panel if row["fy"] <= year})
        eligible = train_years >= split.MIN_TRAIN_YEARS and any(
            row["fy"] > year for row in panel)
        coverage, embargo = _coverage_and_embargo(panel, year)
        ok = all(value["ok"] for value in coverage.values()) and all(embargo.values())
        candidates.append((year, coverage, embargo, ok, eligible))
    fallback = candidates[0]
    if not any(item[4] for item in candidates):
        _, coverage, embargo, _, _ = fallback
        result.update(per_agency=coverage, embargo=embargo)
        return result
    eligible = [item for item in candidates if item[4]]
    year, coverage, embargo, ok, _ = next(
        (item for item in eligible if item[3]), eligible[0])
    result.update(split_year=year, per_agency=coverage, embargo=embargo,
                  status="locked" if ok else "unmet")
    return result


def _counts(ratings, linked, methods, permnos, permno_methods, labels, lock):
    agencies = {}
    for agency in sorted({row["agency"] for row in ratings}):
        keys = {link_obligors._key(row) for row in ratings
                if row["agency"] == agency and link_obligors._key(row)}
        linked_keys = {key for key in keys if key in linked}
        rows = [row for row in labels if row["agency"] == agency]
        by_year = collections.Counter(str(row["fiscal_year"]) for row in rows)
        coverage = lock["per_agency"].get(agency, {})
        agencies[agency] = {
            "obligors_parsed": len(keys),
            "obligors_linked_cik": len(linked_keys),
            "obligors_linked_permno": sum(1 for key in linked_keys
                                          if linked[key] in permnos),
            "company_years_labelled": len(rows),
            "by_year": dict(sorted(by_year.items())),
            "coverage": coverage,
            "below_minimums": not coverage.get("ok", False),
        }
    cik_methods = collections.Counter(methods.values())
    return {
        "agencies": agencies,
        "methods": {
            "cik": {name: cik_methods.get(name, 0) for name in ("row", "name")},
            "permno": permno_methods,
        },
        "below_minimums": sorted(agency for agency in agencies
                                 if agencies[agency]["below_minimums"]),
    }


def _write_json(path, payload):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, indent=2, sort_keys=True, ensure_ascii=False)
        fh.write("\n")


def _write_labels(path, labels):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["cik", "filing_date", "fiscal_year", "agency", "notch", "grade"])
        for row in labels:
            writer.writerow([row[key] for key in (
                "cik", "filing_date", "fiscal_year", "agency", "notch", "grade")])


def _link_agencies(events, headers, out):
    """Link every agency: LEI first (no LM source -> report), then exact/loose names."""
    report = {}
    sp_rows = []
    for agency in ("S&P", "Moody's", "Fitch"):
        subset = [row for row in events if row.get("agency") == agency]
        rows, stats = link_obligors.link_full(
            subset, headers, agency=agency, series_filter=(agency == "S&P"))
        _, lei_info = link_obligors.link_lei(subset, {"lm_headers": headers})
        note = "no LEI source" if lei_info["source"] == "none" else ""
        total = stats.get("obligors", 0)
        named = stats.get("exact", 0) + stats.get("loose", 0) + stats.get("dated", 0)
        report[agency] = {
            "obligors": total,
            "exact": stats.get("exact", 0),
            "loose": stats.get("loose", 0),
            "ambiguous": stats.get("ambiguous", 0),
            "us": stats.get("us", 0),
            "linked_non_us": stats.get("linked_non_us", 0),
            "lei_source": note or "available",
            "lei_note": note,
            "lei_linked": lei_info["matched"],
            "lei_match_rate": round(lei_info["matched"] / total, 6) if total else 0.0,
            "name_linked": named,
            "match_rate": round(named / total, 6) if total else 0.0,
        }
        if agency == "S&P":
            sp_rows = rows
    link_obligors.write_links(out / "sp_links.csv", sp_rows)
    return report


def _run(args):
    stage = getattr(args, "stage", "all")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    counts = {}
    seconds = {}

    if stage in ("parse", "all"):
        start = time.monotonic()
        counts["events"] = dict(sorted(
            ratings_parser.parse_archives(args.archives, out).items()))
        seconds["parse"] = round(time.monotonic() - start, 3)
    else:
        seconds["parse"] = 0.0

    if stage == "parse":
        counts["seconds"] = seconds
        _write_json(out / "counts.json", counts)
        return 0

    if not args.lm_header:
        raise InputError("--lm-header is required for stage %s" % stage)
    headers = load_headers(args.lm_header)
    reduced = lm_headers.load(args.lm_header)

    if stage in ("link", "all"):
        start = time.monotonic()
        events = list(ratings_parser.read_events(out / "events.csv.gz"))
        if "events" not in counts:
            counts["events"] = dict(sorted(collections.Counter(
                row["agency"] for row in events).items()))
        counts["series_events"] = ratings_parser.series_counts(events)
        counts["series_events_corporate"] = ratings_parser.series_counts(
            events, corporate_only=True)
        counts["lm_headers_rows"] = len(reduced)
        counts["links"] = _link_agencies(events, reduced, out)
        seconds["link"] = round(time.monotonic() - start, 3)
    else:
        seconds["link"] = 0.0

    if stage == "link" or not (args.ccm and args.stocknames):
        counts["seconds"] = seconds
        _write_json(out / "counts.json", counts)
        return 0

    counts["seconds"] = seconds
    label_start = time.monotonic()
    ratings = parse_archives(args.archives)
    linked, methods = link_ciks(ratings, headers)

    dates_by_cik = collections.defaultdict(list)
    for header in headers:
        if header["form"] == _FORM_10K and header["filed"] is not None:
            dates_by_cik[header["cik"]].append(header["filed"])
    ciks = sorted({linked[key] for key in linked})

    compustat_rows = None
    if args.compustat:
        compustat_rows = load_compustat(args.compustat)
        ccm_rows = _read_parquet(args.ccm, ("gvkey", "linkprim", "linktype",
                                           "lpermno", "linkdt", "linkenddt"))
        stocknames_rows = []
    else:
        ccm_rows = []
        stocknames_rows = _read_parquet(args.stocknames,
                                        ("permno", "namedt", "nameenddt", "comnam"))
    permnos, permno_methods = map_permnos(
        ciks, dates_by_cik, headers, ccm_rows, stocknames_rows, compustat_rows)

    labels = build_labels(ratings, linked, permnos, headers)
    panel = [{
        "agency": row["agency"], "cik": row["cik"], "fy": row["fiscal_year"],
        "filed": row["filing_date"], "notch": row["notch"],
    } for row in labels]
    lock = choose_split(panel)
    counts.update(_counts(ratings, linked, methods, permnos, permno_methods,
                          labels, lock))
    counts["seconds"]["labels"] = round(time.monotonic() - label_start, 3)

    _write_json(out / "cik_permno.json", permnos)
    _write_labels(out / "labels.csv", labels)
    _write_json(out / "counts.json", counts)
    _write_json(out / "split.json", lock)
    for agency in counts["below_minimums"]:
        print("warning: %s below split minimums" % agency, file=sys.stderr)
    return 0 if lock["status"] == "locked" else 3


def main(argv=None):
    parser = argparse.ArgumentParser(description="R1 rating labels runner")
    parser.add_argument("--archives")
    parser.add_argument("--moodys-csv", default=None)
    parser.add_argument("--moodys-map", default=None)
    parser.add_argument("--lm-header")
    parser.add_argument("--ccm")
    parser.add_argument("--stocknames")
    parser.add_argument("--compustat")
    parser.add_argument("--out", required=True)
    parser.add_argument("--stage", choices=("parse", "link", "all"), default="all")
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
