"""Reduce the Loughran-McDonald 10-K header file to the filings needed for linking.

Accepts the raw LM CSV (fv_form_type / fc_former_conformed_name_* / ba_state) and the
normalised header shape used by the model tests; both produce the same reduced rows.
"""
from __future__ import annotations

import csv
import sys

KEEP_FORMS = {"10-K", "10-K405", "10-KSB", "10-K/A"}
FIELDS = ["cik", "filing_date", "form", "period", "name", "former_names", "sic",
          "state_inc", "ba_state", "fye"]

_ALIASES = {
    "cik": ("cd_central_index_key", "filer_cik", "cik", "CIK"),
    "filing_date": ("filing_date", "filed", "filingdate"),
    "form": ("fv_form_type", "form", "form_type", "FORM"),
    "period": ("g_conformed_period_of_report", "period"),
    "name": ("cd_company_conformed_name", "conformed_name", "name"),
    "sic": ("cd_standard_industrial_classification", "sic", "siccd"),
    "state_inc": ("cd_state_of_incorporation", "state_inc"),
    "ba_state": ("ba_state",),
    "fye": ("cd_fiscal_year_end", "fye"),
}


def _pick(source, names):
    for name in names:
        value = source.get(name)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _cik(value):
    text = str(value or "").strip()
    return str(int(text)) if text.isdigit() else text


def _former(source):
    found = [
        _pick(source, ("fc_former_conformed_name_%d" % index,))
        for index in range(1, 6)
    ]
    if any(found):
        return "|".join(name for name in found if name)
    return _pick(source, ("former_names",))


def reduce_headers(rows, from_year="2009"):
    """Return lecture lm_headers rows; raw LM forms filtered, from_year applied."""
    result = []
    cutoff = str(from_year or "")
    for source in rows or []:
        form = _pick(source, _ALIASES["form"])
        filed = _pick(source, _ALIASES["filing_date"])
        if form and form not in KEEP_FORMS:
            continue
        if cutoff and filed[:4] < cutoff:
            continue
        result.append({
            "cik": _cik(_pick(source, _ALIASES["cik"])),
            "filing_date": filed,
            "form": form,
            "period": _pick(source, _ALIASES["period"]),
            "name": _pick(source, _ALIASES["name"]),
            "former_names": _former(source),
            "sic": _pick(source, _ALIASES["sic"]),
            "state_inc": _pick(source, _ALIASES["state_inc"]),
            "ba_state": _pick(source, _ALIASES["ba_state"]),
            "fye": _pick(source, _ALIASES["fye"]),
        })
    return result


def load(path, from_year="2009"):
    """Read an LM header CSV and reduce it."""
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    return reduce_headers(rows, from_year)


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("usage: lm_headers.py OUT_CSV [FROM_YEAR]", file=sys.stderr)
        return 2
    out, from_year = args[0], args[1] if len(args) > 1 else "2009"
    rows = reduce_headers(list(csv.DictReader(sys.stdin)), from_year)
    with open(out, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    print("%d rows written to %s" % (len(rows), out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
