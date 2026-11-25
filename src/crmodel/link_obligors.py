"""Link all agency obligors to SEC filers by Loughran-McDonald 10-K header name."""
from __future__ import annotations

import collections
import re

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
