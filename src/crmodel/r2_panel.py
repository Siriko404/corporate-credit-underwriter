"""Build the R2 model panel with Set 1 inputs from SEC companyfacts and CRSP daily data."""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import gzip
import json
import random
import re
import sys
import time
import zipfile
from pathlib import Path

try:
    import pyarrow.parquet as pq
except ImportError:
    pq = None

_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = _ROOT / "skills" / "credit-review" / "tools"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import spread

from . import build_panel, features, lm_headers, moodys_csv, r1_labels, ratings_parser

_AGENCY = {"sp": "S&P", "moodys": "Moody's", "fitch": "Fitch"}
_FORM = "10-K"
_NEEDED = ("PERMNO", "date", "SHRCD", "PRC", "RET", "SHROUT", "vwretd")
_MEMBER_CIK = re.compile(r"(\d+)\.json$", re.I)
_ZIP_MEMBER = re.compile(r"\.csv$", re.I)
_BOUNDARY = dt.timedelta(days=400)
_SET1_COLUMNS = [
    ("n_years", "n_years"), ("disclosure", "disclosure"),
    ("coverage_1", "coverage_pieces"), ("coverage_2", "coverage_pieces"),
    ("coverage_3", "coverage_pieces"), ("coverage_4", "coverage_pieces"),
    ("op_margin", "op_margin"), ("ltd_ta", "ltd_ta"), ("td_ta", "td_ta"),
    ("size", "size"), ("beta", "beta"), ("se", "se"),
]
_PANEL_FIELDS = [
    "cik", "stock_key", "filing_date", "fiscal_year", "agency", "notch",
    "n_years", "disclosure", "coverage_1", "coverage_2", "coverage_3",
    "coverage_4", "op_margin", "ltd_ta", "td_ta", "size", "beta", "se",
    "missing_size", "missing_beta", "missing_se", "missing_inputs",
    "interest_proxy",
]
_MISSING = ("size", "beta", "se", "op_margin", "ltd_ta", "td_ta")


class InputError(Exception):
    """Bad or missing input; the CLI maps this to exit status 2."""


def _day(value):
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if value in (None, ""):
        return None
    return dt.date.fromisoformat(str(value).strip()[:10])


def _cik(value):
    text = str(value or "").strip()
    return text.zfill(10) if text.isdigit() else ""


def _permno(value):
    if value is None or value == "":
        return ""
    try:
        return str(int(float(str(value).strip())))
    except (TypeError, ValueError):
        return str(value).strip()


def _float(value):
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text or text.casefold() in ("na", "nan", "none", "null"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _month(value):
    text = str(value or "").strip()
    if len(text) >= 10:
        return text[:7]
    if re.fullmatch(r"\d{6}", text):
        return text[:4] + "-" + text[4:6]
    return text[:7]


def _sic_excluded(sic):
    try:
        value = int(str(sic).strip())
    except (TypeError, ValueError):
        return False
    return 6000 <= value <= 6799 or 4900 <= value <= 4949


def _notch(agency, grade):
    label = str(grade or "").strip()
    if agency == "S&P":
        text = label.split("/")[0]
        table = {r: i for i, r in enumerate(
            "AAA AA+ AA AA- A+ A A- BBB+ BBB BBB- BB+ BB BB- B+ B B- "
            "CCC+ CCC CCC- CC C".split(), 1)}
        table.update({"SD": 22, "D": 22})
        return table.get(text)
    return ratings_parser.scale.notch(agency, label)


def _series_ok(row, agency):
    kind = ratings_parser._agency(agency)
    sec = str(row.get("sec_class") or "").strip().casefold()
    rating_type = str(row.get("rating_type") or "").strip().casefold()
    subtype = str(row.get("rating_subtype") or "").strip().casefold()
    if kind == "sp":
        return (sec == "corporate" and rating_type == "issuer credit rating"
                and subtype == "local currency lt")
    if kind == "moody":
        return moodys_csv.series_ok(row)
    if kind == "fitch":
        return rating_type == "long term issuer default rating"
    return False


def _link_key(row, name_fields=("obligor_name", "name", "sp_name")):
    """Same obligor key the lecture linker writes: id, else LEI, else upper name."""
    key = str(row.get("obligor_id") or "").strip()
    if key:
        return key
    lei = str(row.get("lei") or "").strip()
    if lei:
        return "LEI:" + lei
    for field in name_fields:
        name = str(row.get(field) or "").strip()
        if name:
            return "NAME:" + name.upper()
    return ""


def _interest_proxy(rows, period_end):
    """1 when the current-year interest line came from the InterestPaidNet fallback."""
    current = period_end.isoformat()
    for row in rows:
        if row.get("line") != "interest_expense":
            continue
        if row.get("period_end") not in (None, current):
            continue
        return int(str(row.get("tag") or "") == "InterestPaidNet")
    return 0


def load_cpi(path):
    path = Path(path)
    if not path.is_file():
        raise InputError("cpi is not a file")
    values = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            month = _month(row.get("month") or row.get("date"))
            value = _float(row.get("cpi"))
            if month and value is not None:
                values[month] = value
    return values


def _cpi_at(values, day):
    if day is None or not values:
        return None
    target = _day(day).strftime("%Y-%m")
    keys = sorted(values)
    eligible = [key for key in keys if key <= target]
    return values[eligible[-1]] if eligible else values[keys[0]]


def _candidate_link_keys(row, name_fields=("obligor_name", "name", "sp_name")):
    """Return candidate obligor link keys in strict fallback order: id -> LEI -> name."""
    keys = []
    oid = str(row.get("obligor_id") or "").strip()
    if oid:
        keys.append(oid)
    lei = str(row.get("lei") or "").strip().upper()
    if lei:
        keys.append("LEI:" + lei)
    for field in name_fields:
        name = str(row.get(field) or "").strip()
        if name:
            keys.append("NAME:" + name.upper())
            break
    return keys


def _resolve_event_link_key(row, links):
    """Try id -> LEI -> name against links; return first matching key or default _link_key."""
    for key in _candidate_link_keys(row):
        if key in links:
            return key
    return _link_key(row)


def load_links(path):
    path = Path(path)
    if not path.is_file():
        raise InputError("links is not a file")
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    links = {}
    info = {}
    has_us = bool(rows and "us" in rows[0])
    for row in rows:
        key = _link_key(row)
        cik = _cik(row.get("cik"))
        if not cik:
            continue
        if key:
            links[key] = cik
        record = info.setdefault(cik, {"us": False, "sic": ""})
        if not has_us or str(row.get("us") or "").strip() == "1":
            record["us"] = True
        if str(row.get("sic") or "").strip():
            record["sic"] = str(row.get("sic") or "").strip()
    return links, info, len(rows)


def _load_fallback_links(path, primary_links):
    """Build combined lookup map with id -> LEI -> name keys for event fallback resolution."""
    combined = dict(primary_links)
    if not path or not Path(path).is_file():
        return combined
    with open(Path(path), newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            cik = _cik(row.get("cik"))
            if not cik:
                continue
            for key in _candidate_link_keys(row):
                combined.setdefault(key, cik)
    return combined


def load_events(path, agency):
    path = Path(path)
    if not path.is_file():
        raise InputError("events is not a file")
    label = _AGENCY[agency]
    events = []
    for position, row in enumerate(ratings_parser.read_events(path)):
        if str(row.get("agency") or "").strip() != label:
            continue
        if not _series_ok(row, label):
            continue
        grade = str(row.get("rating") or "").strip()
        notch = _notch(label, grade)
        if notch is None:
            continue
        item = dict(row)
        item["obligor_id"] = _link_key(item)
        item["grade"] = grade
        item["notch"] = notch
        item["seq"] = position
        events.append(item)
    return events


def _member_cik(name):
    match = _MEMBER_CIK.search(name)
    return _cik(match.group(1)) if match else ""


def iter_companyfacts(path, ciks):
    """Yield (cik, doc) one member at a time from the companyfacts zip without retaining all JSON dicts."""
    path = Path(path)
    if not path.is_file():
        raise InputError("companyfacts is not a file")
    wanted = set(ciks)
    with zipfile.ZipFile(str(path)) as archive:
        for name in archive.namelist():
            cik = _member_cik(name)
            if not cik or cik not in wanted:
                continue
            with archive.open(name) as handle:
                yield cik, json.loads(handle.read().decode("utf-8"))


def read_companyfacts(path, ciks):
    """Read requested CIK members from companyfacts zip into a dict (prefer iter_companyfacts for low memory)."""
    return dict(iter_companyfacts(path, ciks))


def build_snapshots_streaming(path, ciks, rules, permnos=None):
    """Stream companyfacts one CIK at a time, build compact snapshots, and discard raw JSON immediately."""
    permnos = permnos or {}
    snapshots_by_cik = {}
    seen_ciks = set()
    for cik, doc in iter_companyfacts(path, ciks):
        seen_ciks.add(cik)
        snapshots_by_cik[cik] = build_snapshots(doc, rules, permnos.get(cik))
        del doc
    return snapshots_by_cik, seen_ciks


def _tag_rules():
    path = _ROOT / "skills" / "credit-review" / "data" / "tag_rules.json"
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _alias_long_term_debt(rows):
    lines = {row["line"]: row for row in rows}
    if "long_term_debt" in lines:
        return rows
    noncurrent = lines.get("debt_noncurrent")
    if noncurrent is None:
        return rows
    extra = dict(noncurrent)
    extra["line"] = "long_term_debt"
    return rows + [extra]


def _fact_days(fact):
    start = fact.get("start")
    end = fact.get("end")
    if not start or not end:
        return None
    try:
        return (_day(end) - _day(start)).days
    except (TypeError, ValueError):
        return None


def _current_fact(taxonomy, tags, end, kind, unit="USD"):
    """Pick the earliest-filed current-period fact for the first tag that has one."""
    end_text = end.isoformat()
    for tag in tags:
        entries = (
            taxonomy.get("us-gaap", {}).get(tag, {}).get("units", {}).get(unit, [])
        )
        found = []
        for fact in entries or []:
            if str(fact.get("end") or "").strip()[:10] != end_text:
                continue
            if kind == "flow":
                days = _fact_days(fact)
                if days is None or not 330 <= days <= 400:
                    continue
            elif fact.get("start"):
                continue
            found.append(fact)
        if found:
            chosen = min(found, key=lambda f: (f.get("filed") or "9999-12-31",
                                               f.get("accn") or ""))
            return tag, chosen
    return None, None


def _fallback_rows(taxonomy, end, existing):
    """Fill Set 1 lines from alternate real-SEC tags when the primary tag is absent."""
    specs = (
        ("long_term_debt", "balance", (
            "LongTermDebt", "LongTermDebtAndCapitalLeaseObligations",
            "DebtInstrumentCarryingAmount", "LongTermDebtNoncurrent")),
        ("debt_current", "balance", (
            "LongTermDebtCurrent", "DebtCurrent",
            "LongTermDebtAndCapitalLeaseObligationsCurrent",
            "LongTermDebtCurrentMaturities")),
        ("short_term_borrowings", "balance", (
            "ShortTermBorrowings", "CommercialPaper", "OtherBorrowings",
            "LineOfCredit")),
        ("interest_expense", "flow", (
            "InterestExpenseNonoperating", "InterestExpense",
            "InterestExpenseDebt", "InterestExpenseDebtExcludingAmortization",
            "InterestPaidNet")),
        ("operating_income", "flow", (
            "OperatingIncomeLoss", "OperatingIncomeLossIncludingEquityMethod")),
        ("revenue", "flow", (
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "Revenues", "SalesRevenueNet", "SalesRevenueGross")),
        ("dep_amort", "flow", (
            "DepreciationAndAmortization", "DepreciationDepletionAndAmortization",
            "DepreciationAmortizationAndAccretionNet", "Depreciation")),
    )
    lines = {row["line"] for row in existing}
    added = []
    for line, kind, tags in specs:
        if line in lines:
            continue
        tag, fact = _current_fact(taxonomy, tags, end, kind)
        if fact is None:
            continue
        added.append({
            "line": line, "value": fact["val"], "tag": tag,
            "filed": fact.get("filed"), "accn": fact.get("accn"),
        })
    return added


def build_snapshots(doc, rules, permno=None):
    """Return one first-filed 10-K snapshot per accession, with current-period rows."""
    grouped = collections.defaultdict(
        lambda: collections.defaultdict(lambda: collections.defaultdict(lambda: collections.defaultdict(list)))
    )
    facts = (doc or {}).get("facts") or {}
    for taxonomy, tags in facts.items():
        for tag, node in (tags or {}).items():
            for unit, entries in ((node or {}).get("units") or {}).items():
                for fact in entries or []:
                    if str(fact.get("form") or "").strip().upper() != _FORM:
                        continue
                    accn = str(fact.get("accn") or "").strip()
                    if not accn:
                        continue
                    grouped[accn][taxonomy][tag][unit].append(fact)

    snapshots = []
    for accn, taxonomy in grouped.items():
        all_facts = [
            fact for tags in taxonomy.values() for tag in tags.values()
            for unit in tag.values() for fact in unit
        ]
        filed_values = [fact.get("filed") for fact in all_facts if fact.get("filed")]
        if not filed_values:
            continue
        filed = _day(min(filed_values))
        asset_facts = (
            taxonomy.get("us-gaap", {}).get("Assets", {}).get("USD", [])
        )
        ends = [fact.get("end") for fact in asset_facts if fact.get("end")]
        if not ends:
            ends = [fact.get("end") for fact in all_facts if fact.get("end")]
        if not ends:
            continue
        period_end = _day(max(ends))
        filtered_facts = {}
        for taxonomy_name, tags in taxonomy.items():
            filtered_tags = {}
            for tag, units in tags.items():
                filtered_tags[tag] = {
                    "units": {unit: list(entries) for unit, entries in units.items()}
                }
            filtered_facts[taxonomy_name] = filtered_tags
        filtered = filtered_facts
        try:
            built = spread.build(filtered, period_end, accn, rules)
        except (ValueError, KeyError, TypeError):
            continue
        rows = []
        for row in built.get("rows", []):
            if row.get("period_end") != period_end.isoformat():
                continue
            item = dict(row)
            item["filed"] = filed.isoformat()
            rows.append(item)
        if not rows:
            continue
        rows = rows + _fallback_rows(filtered, period_end, rows)
        rows = _alias_long_term_debt(rows)
        if permno is not None and permno != "":
            rows.append({"line": "stock_key", "value": int(permno),
                         "filed": filed.isoformat(), "accn": accn})
        snapshots.append({
            "accn": accn, "filed": filed, "fy": period_end.year,
            "fy_end": period_end, "rows": rows,
            "interest_proxy": _interest_proxy(rows, period_end),
        })
    snapshots.sort(key=lambda item: item["filed"])
    return snapshots


def _pick_snapshot(snapshots, filed, period):
    """Pick the companyfacts 10-K nearest the header filing date, never discarding a year.

    The header period can lag the XBRL balance-sheet date (52/53-week and
    non-December fiscal years) or be absent, so a period mismatch must not drop
    a filing that has an original 10-K accession in companyfacts.
    """
    if not snapshots:
        return None
    near = [s for s in snapshots
            if abs((s["filed"] - filed).days) <= 10]
    pool = near or snapshots
    if period is not None:
        exact = [s for s in pool if abs((s["fy_end"] - period).days) <= 10]
        if exact:
            return max(exact, key=lambda s: (s["filed"], s["accn"]))
        same_year = [s for s in pool if s["fy_end"].year == period.year]
        if same_year:
            pool = same_year
    return min(pool, key=lambda s: (
        abs((s["filed"] - filed).days),
        abs((s["fy_end"] - period).days) if period is not None else 0,
        -s["filed"].toordinal(),
    ))


def _market_row(source):
    permno = _permno(source.get("PERMNO"))
    day = _day(source.get("date"))
    if not permno or day is None:
        return None
    return {
        "permno": permno, "date": day, "shrcd": source.get("SHRCD"),
        "prc": _float(source.get("PRC")), "ret": _float(source.get("RET")),
        "shrout": _float(source.get("SHROUT")), "vwretd": _float(source.get("vwretd")),
    }


def _parquet_files(dsf_dir):
    found = []
    for path in sorted(Path(dsf_dir).glob("CRSP_DSF_*_Q*.parquet")):
        found.append(path)
    if not found:
        raise InputError("no DSF parquet files found")
    return found


def _parquet_rows(path, needed, lo, hi):
    if pq is None:
        raise InputError("pyarrow is required to read parquet")
    parquet = pq.ParquetFile(str(path))
    names = set(parquet.schema_arrow.names)
    missing = [name for name in _NEEDED if name not in names]
    if missing:
        raise InputError("DSF parquet is missing needed columns")
    for batch in parquet.iter_batches(columns=list(_NEEDED), batch_size=32768):
        data = batch.to_pydict()
        for index in range(batch.num_rows):
            row = _market_row({name: data[name][index] for name in _NEEDED})
            if row is None or row["permno"] not in needed:
                continue
            if lo is not None and row["date"] < lo:
                continue
            if hi is not None and row["date"] > hi:
                continue
            yield row


def _zip_rows(path, needed, lo, hi):
    path = Path(path)
    if not path.is_file():
        raise InputError("dsf-zip is not a file")
    with zipfile.ZipFile(str(path)) as archive:
        members = [name for name in archive.namelist() if _ZIP_MEMBER.search(name)]
        if not members:
            raise InputError("dsf-zip has no CSV member")
        for name in members:
            with archive.open(name) as raw:
                import io
                reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
                if not reader.fieldnames or not set(_NEEDED) <= set(reader.fieldnames):
                    raise InputError("dsf-zip CSV is missing needed columns")
                for source in reader:
                    row = _market_row(source)
                    if row is None or row["permno"] not in needed:
                        continue
                    if lo is not None and row["date"] < lo:
                        continue
                    if hi is not None and row["date"] > hi:
                        continue
                    yield row


def load_market(dsf_dir, dsf_zip, permnos, lo, hi):
    needed = {str(permno) for permno in permnos}
    stocks = collections.defaultdict(dict)
    index = {}
    kept = 0
    for rows in (_parquet_rows(path, needed, lo, hi) for path in _parquet_files(dsf_dir)):
        for row in rows:
            kept += 1
            stocks[row["permno"]][row["date"]] = row
            if row["vwretd"] is not None:
                index.setdefault(row["date"], row["vwretd"])
    for row in _zip_rows(dsf_zip, needed, lo, hi):
        kept += 1
        stocks[row["permno"]][row["date"]] = row
        if row["vwretd"] is not None:
            index.setdefault(row["date"], row["vwretd"])
    stock_lists = {
        int(permno): [
            (day, item["ret"], item["prc"], item["shrout"])
            for day, item in sorted(by_day.items())
        ]
        for permno, by_day in stocks.items()
    }
    return stock_lists, sorted(index.items()), kept


def _load_headers(path):
    if not Path(path).is_file():
        raise InputError("headers is not a file")
    headers = lm_headers.load(path)
    result = []
    seen = set()
    for row in headers:
        cik = _cik(row.get("cik"))
        filed = _day(row.get("filing_date"))
        form = str(row.get("form") or "").strip().upper()
        if not cik or filed is None or form != _FORM:
            continue
        period = _day(row.get("period"))
        key = (cik, filed, period)
        if key in seen:
            continue
        seen.add(key)
        result.append({
            "cik": cik, "filed": filed, "period": period,
            "sic": str(row.get("sic") or "").strip(),
            "fy": period.year if period is not None else filed.year,
        })
    return result


def _select_ciks(info, ciks_file, slice_n, seed):
    eligible = sorted(
        cik for cik, record in info.items()
        if record["us"] and not _sic_excluded(record["sic"])
    )
    if ciks_file:
        path = Path(ciks_file)
        if not path.is_file():
            raise InputError("ciks is not a file")
        wanted = {
            _cik(line.split("#", 1)[0].strip())
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.split("#", 1)[0].strip()
        }
        return [cik for cik in eligible if cik in wanted]
    if slice_n is not None:
        if slice_n < 0:
            raise InputError("slice must be non-negative")
        if slice_n >= len(eligible):
            return eligible
        return sorted(random.Random(seed).sample(eligible, slice_n))
    return eligible


def _map_permnos(ciks, headers, ccm, compustat):
    dates_by_cik = collections.defaultdict(list)
    for header in headers:
        dates_by_cik[header["cik"]].append(header["filed"])
    compustat_rows = r1_labels.load_compustat(compustat)
    ccm_rows = r1_labels._read_parquet(
        ccm, ("gvkey", "linkprim", "linktype", "lpermno", "linkdt", "linkenddt"))
    return r1_labels.map_permnos(
        ciks, dates_by_cik, headers, ccm_rows, [], compustat_rows)


def _value(row, key):
    value = row.get(key)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, list):
        return ";".join("" if item is None else str(item) for item in value)
    return "" if value is None else str(value)


def _panel_row(row, permno):
    set1 = row.get("set1") or {}
    values = {}
    for column, key in _SET1_COLUMNS:
        if key == "coverage_pieces":
            pieces = set1.get(key) or [None, None, None, None]
            values[column] = pieces[int(column[-1]) - 1]
        else:
            values[column] = set1.get(key)
    missing = [name for name in _MISSING if set1.get(name) is None]
    out = {
        "cik": row["cik"], "stock_key": permno, "filing_date": row["filed"],
        "fiscal_year": row["fy"], "agency": row["agency"], "notch": row["notch"],
    }
    for column, _ in _SET1_COLUMNS:
        out[column] = _value(values, column)
    out["missing_size"] = int(set1.get("size") is None)
    out["missing_beta"] = int(set1.get("beta") is None)
    out["missing_se"] = int(set1.get("se") is None)
    out["missing_inputs"] = ";".join(missing)
    out["interest_proxy"] = int(row.get("interest_proxy") or 0)
    return out


def _write_panel(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=_PANEL_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _write_timing(path, timing):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(timing, fh, indent=2, sort_keys=True)
        fh.write("\n")


def _stage(start, rows):
    return {"rows": int(rows), "seconds": round(time.monotonic() - start, 6)}


def _run(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    timing = {}

    start = time.monotonic()
    links, info, link_rows = load_links(args.links)
    selected = _select_ciks(info, args.ciks, args.slice_n, args.seed)
    headers = _load_headers(args.headers)
    scoped_headers = [row for row in headers if row["cik"] in set(selected)]
    permnos, _ = _map_permnos(selected, scoped_headers, args.ccm, args.compustat)
    selected = [cik for cik in selected if cik in permnos]
    scoped_headers = [row for row in scoped_headers if row["cik"] in set(selected)]
    timing["links"] = _stage(start, len(permnos))

    start = time.monotonic()
    filings = []
    for header in scoped_headers:
        if _sic_excluded(header["sic"]):
            continue
        filings.append(header)
    timing["filings"] = _stage(start, len(filings))

    start = time.monotonic()
    cf_ciks = sorted({row["cik"] for row in filings})
    rules = _tag_rules()
    snapshot_start = time.monotonic()
    snapshots_by_cik, seen_ciks = build_snapshots_streaming(
        args.companyfacts, cf_ciks, rules, permnos
    )
    snapshot_seconds = time.monotonic() - snapshot_start
    timing["companyfacts_read"] = _stage(start, len(seen_ciks))

    start = time.monotonic()
    cpi = load_cpi(args.cpi)
    drops = collections.Counter()
    filings_by_cik = collections.defaultdict(list)
    proxy_by_filing = {}
    for header in filings:
        if header["cik"] not in seen_ciks:
            drops["no_companyfacts"] += 1
            continue
        snapshots = snapshots_by_cik.get(header["cik"]) or []
        if not snapshots:
            drops["no_first_filed_facts"] += 1
            continue
        snapshot = _pick_snapshot(snapshots, header["filed"], header["period"])
        if snapshot is None:
            drops["no_first_filed_facts"] += 1
            continue
        filing = dict(header)
        filing["accn"] = snapshot["accn"]
        filing["fy"] = snapshot["fy"]
        filing["fy_end"] = snapshot["fy_end"]
        filing["agency"] = _AGENCY[args.agency]
        proxy_by_filing[(header["cik"], header["filed"].isoformat())] = (
            snapshot.get("interest_proxy", 0))
        filings_by_cik[header["cik"]].append(filing)
    filing_rows = [filing for group in filings_by_cik.values() for filing in group]
    if filing_rows:
        lo = min(row["fy_end"] for row in filing_rows) - _BOUNDARY
        hi = max(row["fy_end"] for row in filing_rows)
    else:
        lo = hi = None
    stock_lists, index, market_rows = load_market(
        args.dsf_dir, args.dsf_zip, permnos.values(), lo, hi)
    timing["market_inputs"] = _stage(start, market_rows)

    cpi_by_year = {}
    for filing in filing_rows:
        value = _cpi_at(cpi, filing["fy_end"])
        if value is not None:
            cpi_by_year[filing["fy"]] = value
    prices = {"stocks": stock_lists, "index": index, "cpi": cpi_by_year}

    start = time.monotonic()
    events = load_events(args.events, args.agency)
    resolved_links = _load_fallback_links(args.links, links)
    matched_events = 0
    for ev in events:
        resolved = _resolve_event_link_key(ev, resolved_links)
        ev["obligor_id"] = resolved
        if resolved in resolved_links:
            matched_events += 1
    if events and matched_events == 0:
        drops["no_matching_agency_links"] = len(events)
        msg = (
            f"0 of {len(events)} {_AGENCY[args.agency]} events matched "
            f"links file {Path(args.links).name}"
        )
        timing["link_diagnostic"] = msg
        print("note: " + msg, file=sys.stderr)
    fy_means = {}
    built = build_panel.build(
        filing_rows, snapshots_by_cik, events, resolved_links, prices=prices,
        drops=drops, means_out=fy_means)
    panel = []
    for row in built:
        row["interest_proxy"] = proxy_by_filing.get(
            (row["cik"], row["filed"]), 0)
        notch = row.get("notch")
        if notch is None or notch >= 22:
            drops["no_rating_state"] += 1
            continue
        permno = permnos.get(row["cik"])
        if not permno:
            drops["no_permno"] += 1
            continue
        set1 = row.get("set1") or {}
        for name in ("op_margin", "ltd_ta", "td_ta"):
            if set1.get(name) is None:
                drops["missing_input:" + name] += 1
        pieces = set1.get("coverage_pieces") or [0.0, 0.0, 0.0, 0.0]
        if not any(value for value in pieces):
            drops["missing_input:coverage_1"] += 1
        panel.append(_panel_row(row, permno))
    panel.sort(key=lambda row: (row["cik"], row["filing_date"], row["agency"]))
    timing["features"] = {
        "rows": len(panel),
        "seconds": round(snapshot_seconds + time.monotonic() - start, 6),
    }
    if drops:
        timing["drops"] = dict(sorted(drops.items()))
    proxy_rows = sum(int(row["interest_proxy"]) for row in panel)
    if proxy_rows:
        timing["interest_proxy"] = {"rows": proxy_rows, "seconds": 0.0}

    start = time.monotonic()
    _write_panel(out / "panel.csv", panel)
    # Raw fiscal-year means of beta and se (the divisors of build_panel._standardize); run-time grades use the same.
    (out / "fy_means.json").write_text(
        json.dumps(dict(sorted(fy_means.items())), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    timing["write"] = _stage(start, len(panel))
    _write_timing(out / "timing.json", timing)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description="R2 panel and Set 1 inputs runner")
    parser.add_argument("--companyfacts", required=True)
    parser.add_argument("--dsf-dir", required=True)
    parser.add_argument("--dsf-zip", required=True)
    parser.add_argument("--cpi", required=True)
    parser.add_argument("--links", required=True)
    parser.add_argument("--events", required=True)
    parser.add_argument("--headers", required=True)
    parser.add_argument("--ccm", required=True)
    parser.add_argument("--compustat", required=True)
    parser.add_argument("--agency", required=True, choices=tuple(_AGENCY))
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--ciks")
    selection.add_argument("--slice", dest="slice_n", type=int)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--out", required=True)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return _run(args)
    except (InputError, OSError, ValueError, KeyError, csv.Error,
            zipfile.BadZipFile, json.JSONDecodeError) as exc:
        print("error: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
