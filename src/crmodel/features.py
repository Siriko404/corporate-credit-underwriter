"""BLM Set 1 and GFC Set 2 inputs, feature recomputation and licensed-column scan."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

_MAP_PATH = Path(__file__).with_name("xbrl_map.json")

LICENSED = {"permno", "gvkey", "cusip", "prc", "ret", "shrout"}
MAX_PRICE_GAP_DAYS = 14

_FEWER_YEARS = "fewer than 3 years"
_TERMS = "|".join(sorted(LICENSED))
_HEADER = re.compile(r"[,\t]")
_JSON_KEY = re.compile(r'["\'](%s)["\']\s*:' % _TERMS)
_QUOTED = re.compile(r'["\'](%s)["\'](?=\s*[,;)\]]|\s*$)' % _TERMS)
_STATEMENT = re.compile(r"^\s*(for|if|while|return|with|def|class|import|from|else|elif|try|except|raise|yield)\b")
_CODE = "={}()#"


def _load_map():
    with _MAP_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def flat(rows):
    """Flatten spread rows into a line -> value mapping."""
    return {row["line"]: row["value"] for row in rows}


def _mean(values):
    present = [value for value in values if value is not None]
    return sum(present) / len(present) if present else None


def _clip(value, low, high):
    return max(low, min(value, high))


def _market(set1_out, row, prices):
    """Fill size, beta and market-model standard error from licensed daily data."""
    cpi = prices.get("cpi") or {}
    stocks = prices.get("stocks") or {}
    index = prices.get("index") or []
    stock = stocks.get(row.get("stock_key"))
    if not stock:
        return
    order = sorted(stock, key=lambda item: str(item[0])[:10])
    if not order:
        return
    fy_end = str(row.get("fy_end"))[:10] if row.get("fy_end") else ""
    eligible = [item for item in order if not fy_end or str(item[0])[:10] <= fy_end]
    end = eligible[-1] if eligible else order[-1]
    if fy_end and prices.get("enforce_gap"):
        from datetime import date as _date
        if not eligible:
            return
        try:
            gap = (_date.fromisoformat(fy_end) - _date.fromisoformat(str(end[0])[:10])).days
        except ValueError:
            return
        if gap < 0 or gap > MAX_PRICE_GAP_DAYS:
            return
    window = [item for item in order if str(item[0])[:10] <= str(end[0])[:10]][-252:]

    price, shares = end[2], end[3]
    cpi_value = cpi.get(row.get("fy"))
    if price is not None and shares is not None and cpi_value:
        market_value = abs(float(price)) * float(shares)
        if market_value > 0 and float(cpi_value) > 0:
            set1_out["size"] = math.log(market_value / float(cpi_value))

    market = {str(day)[:10]: ret for day, ret in index}
    pairs = []
    for day, ret, price, shares in window:
        market_ret = market.get(str(day)[:10])
        if ret is None or market_ret is None:
            continue
        pairs.append((float(ret), float(market_ret)))
    if len(pairs) < 200:
        return

    xs = [x for x, _ in pairs]
    ys = [y for _, y in pairs]
    mean_x, mean_y = sum(xs) / len(xs), sum(ys) / len(ys)
    var_y = sum((y - mean_y) ** 2 for y in ys)
    scale_y = max((abs(y) for y in ys), default=0.0)
    if max(ys) == min(ys) or var_y <= len(ys) * (1e-12 * max(scale_y, 1.0)) ** 2:
        return
    beta = sum((x - mean_x) * (y - mean_y) for x, y in pairs) / var_y
    alpha = mean_x - beta * mean_y
    residual = sum((x - alpha - beta * y) ** 2 for x, y in pairs)
    set1_out["beta"] = beta
    set1_out["se"] = math.sqrt(residual / (len(pairs) - 2))


def set1(row_hist, prices):
    """Compute the seven BLM inputs; market inputs stay None without price data."""
    history = list(row_hist or [])
    covers, margins, ltds, tds = [], [], [], []
    for raw_row in history:
        row = normalize_accounting(raw_row)
        interest = row.get("interest_expense")
        operating = row.get("operating_income")
        if interest and operating is not None:
            covers.append(max(0.0, (operating + interest) / interest))
        revenue = row.get("revenue")
        if revenue and operating is not None:
            margins.append((operating + (row.get("dep_amort") or 0)) / revenue)
        assets = row.get("total_assets")
        if assets:
            if row.get("long_term_debt") is not None:
                ltds.append(row["long_term_debt"] / assets)
            total_debt = _total_debt(row)
            if total_debt is not None:
                tds.append(total_debt / assets)

    coverage = min(_mean(covers) or 0.0, 100.0)
    out = {
        "n_years": len(history),
        "disclosure": _FEWER_YEARS if len(history) < 3 else "",
        "coverage_pieces": [
            min(coverage, 5.0),
            _clip(coverage - 5.0, 0.0, 5.0),
            _clip(coverage - 10.0, 0.0, 10.0),
            max(0.0, coverage - 20.0),
        ],
        "op_margin": _mean(margins),
        "ltd_ta": _mean(ltds),
        "td_ta": _mean(tds),
        "size": None,
        "beta": None,
        "se": None,
    }
    if prices and history:
        _market(out, history[-1], prices)
    return out


def normalize_accounting(values: dict) -> dict:
    """Shared train/serve accounting derivations (G1): no guessed inputs."""
    out = dict(values)
    # Derive operating_income = pretax_income + interest_expense when OperatingIncomeLoss is absent
    if (
        out.get("operating_income") is None
        and out.get("pretax_income") is not None
        and out.get("interest_expense") is not None
    ):
        out["operating_income"] = float(out["pretax_income"]) + float(out["interest_expense"])
    # Map debt_noncurrent -> long_term_debt; if only current/short-term debt reported, long_term_debt = 0.0
    if out.get("long_term_debt") is None:
        if out.get("debt_noncurrent") is not None:
            out["long_term_debt"] = out["debt_noncurrent"]
        elif out.get("debt_current") is not None or out.get("short_term_borrowings") is not None:
            out["long_term_debt"] = 0.0
    return out


def _total_debt(values):
    """Long-term debt plus current debt; uses shared total_debt_parts so current-only filers compute td_ta."""
    norm = normalize_accounting(values)
    long_term = norm.get("long_term_debt")
    if long_term is None:
        return total_debt_parts(norm)
    return (long_term + (norm.get("debt_current") or 0)
            + (norm.get("short_term_borrowings") or 0))


def _sum_terms(values, names, signs=None):
    picked = [values.get(name) for name in names]
    if any(value is None for value in picked):
        return None
    signs = signs or [1] * len(picked)
    return sum(sign * value for sign, value in zip(signs, picked))



def total_debt_parts(values):
    """Sum whichever debt balance lines are present; return None only if all are absent."""
    parts = [values.get(name) for name in ("debt_current", "debt_noncurrent", "short_term_borrowings")]
    present = [v for v in parts if v is not None]
    if present:
        return sum(present)
    return values.get("total_debt")


def set2(facts):
    """Compute the 19 locked GFC ratios from first-filed spread lines."""
    values = flat(facts.get("rows", [])) if isinstance(facts, dict) else {}
    derived = {
        "ebitda": _sum_terms(values, ["operating_income", "dep_amort"]),
        "ffo": _sum_terms(values, ["net_income", "dep_amort"]),
        "nwc": _sum_terms(values, ["current_assets", "current_liabilities"], [1, -1]),
        "total_debt": total_debt_parts(values),
        "tangible_net_worth": _sum_terms(values, ["total_equity", "goodwill", "intangibles"], [1, -1, -1]),
        "total_fixed_assets": values.get("ppe_net"),
        "total_fixed_capital": _sum_terms(values, ["total_equity", "debt_noncurrent"]),
    }
    derived["capital"] = (
        derived["total_debt"] + values["total_equity"]
        if derived["total_debt"] is not None and values.get("total_equity") is not None
        else None
    )
    combined = {**values, **derived}

    out = {}
    for spec in _load_map().values():
        numerator = _sum_terms(combined, spec["numerator"])
        denominator = _sum_terms(combined, spec["denominator"])
        out[spec["name"]] = (
            numerator / denominator
            if numerator is not None and denominator not in (None, 0)
            else None
        )
    return out


def _close(left, right):
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, (list, tuple)) or isinstance(right, (list, tuple)):
        if not isinstance(left, (list, tuple)) or not isinstance(right, (list, tuple)):
            return False
        return len(left) == len(right) and all(
            _close(a, b) for a, b in zip(left, right)
        )
    if isinstance(left, str) or isinstance(right, str):
        return left == right
    return math.isclose(float(left), float(right), rel_tol=1e-9, abs_tol=1e-12)


def verify(row, facts):
    """Recompute every feature and return the names that do not match."""
    bad = []
    supplied = facts or {}
    expected = set1(supplied.get("history") or [], supplied.get("prices"))
    means = supplied.get("fy_means") or {}
    for key, value in expected.items():
        if key in ("n_years", "disclosure"):
            continue
        target = value / means[key] if key in means and value is not None and means[key] else value
        if not _close(row.get("set1", {}).get(key), target):
            bad.append("set1." + key)
    for key, value in set2(supplied.get("current") or {}).items():
        if not _close(row.get("set2", {}).get(key), value):
            bad.append("set2." + key)
    return bad


def scan_licensed(paths):
    """Return file:line locations of licensed column headers in the given files."""
    found = []
    for path in paths:
        path = Path(path)
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        is_json = path.suffix.lower() == ".json"
        for number, line in enumerate(lines, 1):
            stripped = line.strip()
            if not stripped or _STATEMENT.match(stripped):
                continue
            if is_json and _JSON_KEY.search(stripped):
                found.append(f"{path}:{number}")
                continue
            if any(char in stripped for char in _CODE):
                continue
            if _QUOTED.search(stripped):
                found.append(f"{path}:{number}")
                continue
            fields = [field.strip().strip("\"'") for field in _HEADER.split(stripped)]
            if any(field in LICENSED for field in fields):
                found.append(f"{path}:{number}")
    return found
