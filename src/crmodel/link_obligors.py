"""Link all agency obligors to SEC filers by Loughran-McDonald 10-K header name."""
from __future__ import annotations

import collections
import csv
import re

US_STATES = set(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV "
    "NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR".split()
)
LINK_COLUMNS = [
    "obligor_id", "sp_name", "lei", "sp_first", "sp_last", "sp_dg_rows", "cik",
    "sec_name", "match", "sic", "ba_state", "us", "n_10k", "first_10k", "last_10k",
]

_SUFFIX = {
    "INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "LTD", "LIMITED",
    "LLC", "LP", "PLC", "THE", "NV", "SA", "AG", "LLP", "COS", "CORPORATIONS", "DE", "NEW",
}
_LOOSE = {"HOLDINGS", "HOLDING", "GROUP", "INTERNATIONAL", "INTL"}


def norm(name, loose=False):
    """Upper case, strip punctuation and legal endings so names can be compared."""
    text = str(name or "").upper().replace("&", " AND ")
    text = re.sub(r"\(.*?\)", " ", text)
    text = re.sub(r"/[A-Z]{2}/?$", " ", text)
    text = re.sub(r"[^A-Z0-9 ]", " ", text)
    words = text.split()
    endings = _SUFFIX | (_LOOSE if loose else set())
    while words and words[-1] in endings:
        words.pop()
    if words and words[0] == "THE":
        words = words[1:]
    if loose:
        words = [word for word in words if word not in _LOOSE]
    return " ".join(words)


def _key(row):
    if row.get("obligor_id"):
        return str(row["obligor_id"])
    if row.get("lei"):
        return "LEI:" + str(row["lei"])
    name = str(row.get("name") or "").strip().upper()
    return "NAME:" + name if name else ""


def link(ratings, headers):
    """Return {obligor_id: cik} for unambiguous exact-then-loose name matches."""
    index = {False: collections.defaultdict(set), True: collections.defaultdict(set)}
    for header in headers or []:
        cik = str(header.get("cik") or "").strip()
        if not cik:
            continue
        for loose in (False, True):
            key = norm(header.get("name"), loose)
            if key:
                index[loose][key].add(cik)

    obligors = collections.defaultdict(list)
    for row in ratings or []:
        key = _key(row)
        name = str(row.get("name") or "").strip()
        if key and name and name not in obligors[key]:
            obligors[key].append(name)

    links = {}
    for key, names in obligors.items():
        for loose in (False, True):
            hits = set()
            for name in names:
                normalized = norm(name, loose)
                if normalized:
                    hits |= index[loose].get(normalized, set())
            if len(hits) == 1:
                links[key] = hits.pop()
                break
    return links


def _event_key(row):
    if row.get("obligor_id"):
        return str(row["obligor_id"])
    if row.get("lei"):
        return "LEI:" + str(row["lei"])
    name = str(row.get("obligor_name") or row.get("name") or "").strip().upper()
    return "NAME:" + name if name else ""


def _series_ok(row, agency=None, series_filter=True):
    if not series_filter:
        return True
    label = str(agency or row.get("agency") or "S&P")
    name = re.sub(r"[^a-z]", "", label.lower())
    if "poor" in name or name.startswith("sp"):
        return (str(row.get("sec_class") or "").strip().casefold() == "corporate"
                and str(row.get("rating_type") or "").strip().casefold()
                == "issuer credit rating")
    return True


def _day(value):
    return str(value or "").strip().replace("-", "")


def link_full(ratings, headers, by_dates=False, agency=None, series_filter=True):
    """Lecture link_obligors: exact/loose passes, ambiguity, US flag, dated scoring pass.

    Returns (rows in LINK_COLUMNS order, stats dict) for one agency's events.
    """
    sec = collections.defaultdict(lambda: {
        "names": set(), "filings": 0, "first": "9", "last": "0",
        "sic": "", "state": "", "name": "",
    })
    named = collections.defaultdict(list)
    for header in headers or []:
        cik = str(header.get("cik") or "").strip()
        if not cik:
            continue
        record = sec[cik]
        form = str(header.get("form") or "").strip().upper()
        filed = _day(header.get("filing_date"))
        name = str(header.get("name") or "")
        if form != "10-K/A":
            named[cik].append((filed, norm(name), norm(name, True)))
        record["names"].add(name)
        record["names"].update(
            item for item in str(header.get("former_names") or "").split("|") if item)
        if form != "10-K/A":
            record["filings"] += 1
        if filed >= record["last"]:
            record["last"] = filed
            record["sic"] = str(header.get("sic") or "")
            record["state"] = str(header.get("ba_state") or "")
            record["name"] = name
        record["first"] = min(record["first"], filed)

    index = {False: collections.defaultdict(set), True: collections.defaultdict(set)}
    for cik, record in sec.items():
        for name in record["names"]:
            for loose in (False, True):
                key = norm(name, loose)
                if key:
                    index[loose][key].add(cik)

    obl = {}
    for row in ratings or []:
        if not _series_ok(row, agency, series_filter):
            continue
        key = _event_key(row)
        if not key:
            continue
        item = obl.setdefault(key, {
            "names": collections.Counter(), "lei": "", "dg": 0,
            "first": "9", "last": "0",
        })
        name = str(row.get("obligor_name") or row.get("name") or "").strip()
        if name:
            item["names"][name] += 1
        item["lei"] = item["lei"] or str(row.get("lei") or "")
        item["dg"] += str(row.get("action_class") or "") == "DG"
        when = _day(row.get("action_date"))
        item["first"] = min(item["first"], when)
        item["last"] = max(item["last"], when)

    stats = collections.Counter()
    result = []
    for oid, item in obl.items():
        names = [name for name, _ in item["names"].most_common()]
        cik, how = None, "none"
        for loose in (False, True):
            hits = set()
            for name in names:
                key = norm(name, loose)
                if key:
                    hits |= index[loose].get(key, set())
            if len(hits) == 1:
                cik, how = hits.pop(), ("loose" if loose else "exact")
                break
            if len(hits) > 1:
                how = "ambiguous"
                keys = {norm(name, loose) for name in names}
                live = [
                    candidate for candidate in hits
                    if any(item["first"] <= date <= item["last"]
                           and (second if loose else first) in keys
                           for date, first, second in named[candidate])
                ]
                if by_dates and len(live) == 1:
                    cik, how = live[0], "dated"
                break
        stats[how] += 1
        chosen = sec.get(cik) if cik else None
        us = bool(chosen and chosen["state"] in US_STATES)
        stats["us" if us else ("linked_non_us" if chosen else "")] += 1
        result.append({
            "obligor_id": oid,
            "sp_name": names[0] if names else "",
            "lei": item["lei"],
            "sp_first": item["first"],
            "sp_last": item["last"],
            "sp_dg_rows": item["dg"],
            "cik": cik or "",
            "sec_name": chosen["name"] if chosen else "",
            "match": how,
            "sic": chosen["sic"] if chosen else "",
            "ba_state": chosen["state"] if chosen else "",
            "us": int(us),
            "n_10k": chosen["filings"] if chosen else 0,
            "first_10k": chosen["first"] if chosen else "",
            "last_10k": chosen["last"] if chosen else "",
        })
    stats["obligors"] = len(obl)
    stats.pop("", None)
    return result, dict(stats)


def link_lei(events, tables=None):
    """LEI-first linking; report 'no LEI source' when no table carries LEI values."""
    available = set()
    for rows in (tables or {}).values():
        for row in rows or []:
            value = str(row.get("lei") or row.get("LEI") or "").strip()
            if value:
                available.add(value)
    links = {}
    for row in events or []:
        lei = str(row.get("lei") or "").strip()
        if lei and lei in available:
            links[_event_key(row)] = lei
    info = {
        "source": "none" if not available else "available",
        "leis_available": len(available),
        "matched": len(links),
    }
    return links, info


def write_links(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=LINK_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
