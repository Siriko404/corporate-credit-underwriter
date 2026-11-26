"""First-filed SEC panel: rating state at the snapshot, Set 1/Set 2 inputs and provenance."""
from __future__ import annotations

import collections
import datetime as dt

from .features import flat, set1, set2


def _day(value):
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value)[:10])


def _iso(value):
    return _day(value).isoformat()


def rating_state(actions, t):
    """Rating in force at t (snapshot date); ties go to file order, then worst grade."""
    when = _day(t)
    past = []
    for position, action in enumerate(actions or []):
        day = _day(action["action_date"])
        if day < when:
            past.append((day, action.get("seq", position), action))
    if not past:
        return None

    latest = max(item[0] for item in past)
    same_day = [item for item in past if item[0] == latest]
    last_order = max(item[1] for item in same_day)
    final = [item for item in same_day if item[1] == last_order]
    chosen = max(final, key=lambda item: (item[2].get("notch") or 0, item[1]))[2]
    return {
        "grade": chosen.get("grade", ""),
        "notch": chosen.get("notch"),
        "agency": chosen.get("agency", ""),
        "action_date": latest.isoformat(),
    }


def verify_provenance(row, facts):
    """Flag facts recorded after the original 10-K filing date of the row."""
    if not row.get("original_10k_filed"):
        return ["missing original_10k_filed"]
    limit = _day(row["original_10k_filed"])
    bad = []
    for line, info in (row.get("provenance") or {}).items():
        filed = info.get("filed") if isinstance(info, dict) else info
        if filed is None:
            continue
        when = _day(filed)
        if when > limit:
            bad.append(f"{line}: {when.isoformat()} > {limit.isoformat()}")
    return bad


def _match_snapshot(snapshots, accn, filed):
    for snapshot in snapshots:
        if accn and snapshot.get("accn") == accn:
            return snapshot
    for snapshot in snapshots:
        if _day(snapshot.get("filed") or "9999-12-31") == filed:
            return snapshot
    return None


def _first_filed(snapshot):
    limit = _day(snapshot.get("filed") or "9999-12-31")
    rows = [
        row for row in snapshot.get("rows", [])
        if _day(row.get("filed") or limit) <= limit
    ]
    provenance = {
        row["line"]: {"filed": _iso(row.get("filed") or limit), "accn": row.get("accn", "")}
        for row in rows
    }
    return rows, provenance


def _actions_for(cik, agency, ratings, links):
    wanted = str(agency or "").casefold()
    return [
        row for row in ratings
        if links.get(row.get("obligor_id")) == cik
        and (not wanted or str(row.get("agency") or "").casefold() == wanted)
    ]


def _history(cik, filing, snapshots, current_values):
    fy = filing.get("fy")
    years = []
    for snapshot in snapshots:
        rows, _ = _first_filed(snapshot)
        values = flat(rows)
        if not values:
            continue
        snapshot_fy = snapshot.get("fy")
        if fy is not None and snapshot_fy is not None and snapshot_fy > fy:
            continue
        years.append((snapshot_fy if snapshot_fy is not None else -1,
                      dict(values, fy=snapshot_fy, fy_end=snapshot.get("fy_end"))))
    years.sort(key=lambda item: item[0])
    result = [values for _, values in years[-3:]]
    if not result or result[-1].get("fy") != fy:
        result.append(dict(current_values, fy=fy, fy_end=filing.get("fy_end")))
    return result[-3:]


def _standardize(rows, means_out=None):
    """Divide beta and se by their fiscal-year cross-sectional mean; record the raw means in means_out."""
    grouped = collections.defaultdict(list)
    for row in rows:
        grouped[row["fy"]].append(row)
    for group in grouped.values():
        for key in ("beta", "se"):
            values = [row["set1"][key] for row in group if row["set1"].get(key) is not None]
            if not values:
                continue
            mean = sum(values) / len(values)
            if means_out is not None:
                means_out.setdefault(str(group[0]["fy"]), {})[key] = mean
            if mean:
                for row in group:
                    if row["set1"].get(key) is not None:
                        row["set1"][key] /= mean


def build(filings, facts_by_cik, ratings, links, prices=None, cpi=None,
          drops=None, means_out=None):
    """Build one first-filed row per filing with its rating state and model inputs."""
    ratings = ratings or []
    links = links or {}
    if cpi is not None and prices is not None and "cpi" not in prices:
        prices = {**prices, "cpi": cpi}

    def note(reason):
        if drops is not None:
            drops[reason] += 1

    rows = []
    for filing in filings:
        raw_cik = str(filing["cik"])
        cik = raw_cik.zfill(10)
        filed = _day(filing["filed"])
        agency = filing.get("agency", "")
        snapshots = facts_by_cik.get(cik) or facts_by_cik.get(raw_cik) or []
        snapshot = _match_snapshot(snapshots, filing.get("accn"), filed)
        if snapshot is None:
            note("no_first_filed_facts")
            continue

        original = _day(snapshot.get("filed") or filed)
        first_rows, provenance = _first_filed(snapshot)
        values = flat(first_rows)
        if not values:
            note("no_first_filed_facts")
            continue
        state = rating_state(_actions_for(cik, agency, ratings, links),
                             filed + dt.timedelta(days=1))
        if state is None:
            note("no_rating_state")
            continue

        history = _history(cik, filing, snapshots, values)
        row = {
            "cik": cik,
            "fy": filing.get("fy"),
            "filed": filed.isoformat(),
            "fy_end": _iso(filing["fy_end"]) if filing.get("fy_end") else "",
            "agency": agency,
            "notch": state["notch"],
            "set1": set1(history, prices),
            "set2": set2({"rows": first_rows}),
            "provenance": provenance,
            "original_10k_filed": original.isoformat(),
        }
        if verify_provenance(row, snapshot):
            note("provenance_fail")
            continue
        rows.append(row)

    _standardize(rows, means_out)
    return rows
