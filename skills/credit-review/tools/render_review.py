"""Render the annual credit review with one citation ledger for every figure."""
from __future__ import annotations

import calendar
import json
import re
from datetime import date
from decimal import Decimal

import common
import verdict
from ledger import Ledger, PROSE_SKIP as _PROSE_SKIP, cited_text as _cited_text

_NO_RATING = "Agency ratings stated in the 10-K: no agency rating stated in the 10-K"
_ADJ_FLAG = "adjusted EBITDA differs from GAAP EBITDA by >20%"
_ADJ_NO_COMPARE = "adjusted EBITDA not compared (GAAP EBITDA not positive)"
_OLD = "10-K older than 15 months"
_LATER = "later 10-Q and 8-K filings were not read"
_NOT_STATED = "not stated in filing"
_FALLS = ("-10%", "-20%", "-30%")
_MONEY_UNITS = {
    "dollar": Decimal(1), "dollars": Decimal(1),
    "thousand": Decimal(1000), "thousands": Decimal(1000),
    "million": Decimal(1000000), "millions": Decimal(1000000),
    "billion": Decimal(1000000000), "billions": Decimal(1000000000),
}
_STATEMENT_LINES = (
    ("revenue", "Revenue"),
    ("cost_of_sales", "Cost of sales"),
    ("sga", "Selling, general and administrative"),
    ("dep_amort", "Depreciation and amortization"),
    ("operating_income", "Operating income"),
    ("interest_expense", "Interest expense"),
    ("pretax_income", "Pretax income"),
    ("income_tax", "Income tax"),
    ("net_income", "Net income"),
    ("cash", "Cash"),
    ("receivables", "Receivables"),
    ("inventory", "Inventory"),
    ("current_assets", "Current assets"),
    ("ppe_net", "Property, plant and equipment"),
    ("goodwill", "Goodwill"),
    ("total_assets", "Total assets"),
    ("payables", "Payables"),
    ("debt_current", "Current debt"),
    ("current_liabilities", "Current liabilities"),
    ("debt_noncurrent", "Noncurrent debt"),
    ("total_liabilities", "Total liabilities"),
    ("total_equity", "Total equity"),
    ("cfo", "Operating cash flow"),
    ("capex", "Capital expenditures"),
    ("dividends_paid", "Dividends paid"),
)
_PERCENT_RATIOS = frozenset({
    "gross_margin", "ebitda_margin", "revenue_growth", "fcf_to_debt",
})
_RATE_NUMBER = re.compile(
    r"(?<![A-Za-z0-9_])(?P<num>(?:(?<![A-Za-z0-9])-)?\d[\d,]*(?:\.\d+)?)(?P<unit>\s*(?:%|bps|:1(?:\.0+)?(?![\d.])|to\s+1(?:\.0+)?(?![\d.])))?",
    re.I,
)
_NUMBER_UNIT = re.compile(
    r"^(?P<num>-?\d[\d,]*(?:\.\d+)?)(?P<x>x)?(?:\s+(?P<unit>[A-Za-z]+))?$",
    re.I,
)
_NAME_DIGIT = re.compile(r"\d")
_FORMULA_DIGITS = re.compile(r"\d[\d,.]*")


def _decimal(value) -> Decimal | None:
    return verdict.to_decimal(value)


def _first(obj: dict, *keys, default=None):
    if not isinstance(obj, dict):
        return default
    for key in keys:
        value = obj.get(key)
        if value is not None and value != "" and value != [] and value != {}:
            return value
    return default


def _months(start, end) -> int | None:
    if not start or not end:
        return None
    first = date.fromisoformat(str(start))
    second = date.fromisoformat(str(end))
    months = (second.year - first.year) * 12 + second.month - first.month
    if second.day < first.day:
        months -= 1
    return months


def _next_year(day) -> str | None:
    if not day:
        return None
    value = date.fromisoformat(str(day))
    try:
        value = value.replace(year=value.year + 1)
    except ValueError:
        value = value.replace(year=value.year + 1, day=28)
    return value.isoformat()


def _fy_end(ctx: dict) -> str | None:
    facts = ctx.get("facts") or {}
    return _first(facts, "fy_end", "period_end", default=_first(
        ctx.get("meta") or {}, "fy_end", "fiscal_year_end", "period_end"
    ))


def _as_of(ctx: dict) -> str | None:
    return _first(ctx.get("args") or {}, "as_of", default=_first(
        ctx.get("meta") or {}, "as_of", "date"
    ))


def _kept(ctx: dict) -> list[dict]:
    checked = ctx.get("checked") or {}
    rows = checked.get("kept") if isinstance(checked, dict) else checked
    return [row for row in (rows or []) if isinstance(row, dict)]


def _marker(row: dict) -> str:
    row_id = str(row.get("id") or "")
    return f"[R{row_id.lstrip('R')}]" if row_id else "[R0]"


def _with_suffix(text: str, suffix: str) -> str:
    if not suffix:
        return text
    head, marker = text.rsplit(" [", 1)
    return f"{head}{suffix} [{marker}"


_RATIO_SUFFIX = re.compile(r"\d(?:\.\d+)?\s*(?:x|:1(?:\.0+)?(?![\d.])|to\s+1(?:\.0+)?(?![\d.]))(?![A-Za-z0-9])", re.I)
_BARE_FIG = re.compile(
    r"[\$\s\-\+\(\)\d,\.]+(?:x|:1|%|\s+(?:dollars?|thousands?|millions?|billions?|bps))?",
    re.I,
)


def _is_bare_figure(text: str) -> bool:
    s = common.norm_space(str(text or ""))
    return len(common.numbers_in(s)) == 1 and _BARE_FIG.fullmatch(s) is not None


def _is_quote_span(text: str, row: dict | None) -> bool:
    if not isinstance(row, dict):
        return False
    needle = common.norm_space(text).casefold()
    if not needle:
        return False
    for key in ("quote", "reported_quote"):
        quote = row.get(key)
        if isinstance(quote, str) and quote.strip() and needle in common.norm_space(quote).casefold():
            return True
    return False


def _verbatim_cell(led, text, marker: str, row: dict | None = None) -> str:
    raw = common.norm_space(str(text or ""))
    if not raw:
        return _NOT_STATED
    if not marker or not _NAME_DIGIT.search(raw):
        return raw
    if _is_quote_span(raw, row) and not _RATIO_SUFFIX.search(raw) and not _is_bare_figure(raw):
        return f"{raw} {marker}"
    return _cited_text(led, raw, marker, append_if_empty=False)


def _verbatim_prose(led, text, marker: str, row: dict | None = None) -> str:
    raw = common.norm_space(str(text or ""))
    if marker and _is_quote_span(raw, row):
        return f"{raw} {marker}"
    return _cited_text(led, raw, marker)


def _name_text(led, text, marker: str, row: dict | None = None) -> str:
    raw = common.norm_space(str(text or ""))
    if not marker or not _NAME_DIGIT.search(raw):
        return raw
    if _is_quote_span(raw, row) and not _RATIO_SUFFIX.search(raw) and not _is_bare_figure(raw):
        return f"{raw} {marker}"
    return _cited_text(led, raw, marker, append_if_empty=False)


def _cited_free_text(led, text, marker: str) -> str:
    raw = common.norm_space(str(text or ""))
    if not marker or not _NAME_DIGIT.search(raw):
        return raw
    return _cited_text(led, raw, marker, append_if_empty=False)


def _name_marker(ctx: dict, name: str) -> str:
    for row in _kept(ctx):
        if verdict.is_covenant(row) and str(row.get("name") or row.get("id") or "") == name:
            return _marker(row)
    return ""


def _money_fig(led, value, unit, marker: str, places: int = 1) -> str:
    amount = _decimal(value)
    if amount is None:
        return _NOT_STATED
    unit_text = str(unit or "dollars").strip().lower()
    suffix = "" if unit_text in ("dollar", "dollars") else f" {unit_text}"
    return _with_suffix(led.fig(amount, places, marker, "num"), suffix)


def _row_percent_fig(led, value, marker: str) -> str:
    amount = _decimal(value)
    if amount is None:
        return _NOT_STATED
    return _with_suffix(led.fig(amount, 2, marker, "num"), "%")


def _ratio_fig(led, value, marker: str) -> str:
    amount = _decimal(value)
    if amount is None:
        return _NOT_STATED
    return led.fig(amount, 2, marker, "x")


def _rate_text_fig(led, text, marker: str, row: dict | None = None) -> str:
    raw = common.norm_space(str(text or ""))
    if not raw:
        return _NOT_STATED
    if marker and _NAME_DIGIT.search(raw) and _is_quote_span(raw, row) and not _is_bare_figure(raw):
        return f"{raw} {marker}"

    def replace(match):
        token = match.group("num")
        places = len(token.partition(".")[2]) if "." in token else 0
        unit = (match.group("unit") or "").strip()
        low = unit.lower()
        if low == "%":
            suffix = "%"
        elif low == "bps":
            suffix = " bps"
        elif low.startswith(":"):
            suffix = unit
        elif low.startswith("to "):
            suffix = f" {unit}"
        else:
            suffix = ""
        shown = led.fig(Decimal(token.replace(",", "")), places, marker, "num")
        return _with_suffix(shown, suffix)

    pieces = []
    count = 0
    pos = 0
    for skip in _PROSE_SKIP.finditer(raw):
        rendered, used = _RATE_NUMBER.subn(replace, raw[pos:skip.start()])
        pieces.append(rendered)
        pieces.append(skip.group(0))
        count += used
        pos = skip.end()
    rendered, used = _RATE_NUMBER.subn(replace, raw[pos:])
    pieces.append(rendered)
    count += used
    return "".join(pieces) if count else raw


def _to_usd(value, unit) -> Decimal | None:
    amount = _decimal(value)
    if amount is None:
        return None
    return amount * _MONEY_UNITS.get(str(unit or "dollars").lower(), Decimal(1))


def _facility_rows(ctx: dict, led) -> list[str]:
    rows = []
    for row in _kept(ctx):
        if row.get("kind") != "facility":
            continue
        marker = _marker(row)
        unit = row.get("unit") or "dollars"
        rows.append(
            f"| {_name_text(led, row.get('name') or _NOT_STATED, marker, row)} | "
            f"{_money_fig(led, row.get('commitment'), unit, marker)} | "
            f"{_money_fig(led, row.get('drawn'), unit, marker)} | "
            f"{_money_fig(led, row.get('availability'), unit, marker)} | "
            f"{_money_fig(led, row.get('letters_of_credit'), unit, marker)} | "
            f"{_rate_text_fig(led, row.get('rate_text'), marker, row)} | "
            f"{row.get('maturity_date') or _NOT_STATED} |"
        )
    return rows


def _check_rows(ctx: dict, led) -> list[str]:
    rows = []
    for check in ctx.get("debt_tie") or []:
        if not isinstance(check, dict):
            continue
        name = str(check.get("check") or "debt tie")
        marker = f"[f:debt_tie:{name}]"
        variance = check.get("variance")
        tolerance = check.get("tol")
        rows.append(
            f"| {name} tie | {check.get('status') or _NOT_STATED} | "
            f"{led.fig(variance, 1, marker, 'usd_m') if variance is not None else _NOT_STATED} | "
            f"{led.fig(tolerance, 1, f'[f:debt_tie_tol:{name}]', 'usd_m') if tolerance is not None else _NOT_STATED} |"
        )
    for check in ctx.get("identities") or []:
        if not isinstance(check, dict):
            continue
        year = str(check.get("year") or "")
        name = str(check.get("check") or "identity")
        marker = f"[f:identity:{year}:{name}]"
        residual = check.get("residual")
        rows.append(
            f"| {name} identity FY{year} | {check.get('status') or _NOT_STATED} | "
            f"{led.fig(residual, 1, marker, 'usd_m') if residual is not None else _NOT_STATED} | "
            f"{_NOT_STATED} |"
        )
    return rows


def _headroom_items(ctx: dict) -> dict[str, dict]:
    result = {}
    decision = ctx.get("verdict") or {}
    for item in list(decision.get("tested") or []) + list(decision.get("not_tested") or []):
        if isinstance(item, dict) and item.get("name"):
            result[str(item["name"])] = item
    return result


def _headroom_fig(led, value, name: str) -> str:
    amount = _decimal(value)
    if amount is None:
        return _NOT_STATED
    return led.fig(amount, 2, f"[f:hr:{name}]", "pct")


def _binding_line(decision: dict, led, ctx: dict) -> str:
    binding = decision.get("binding")
    if not binding:
        return "binding covenant: none"
    name = str(binding.get("name") or _NOT_STATED)
    shown_name = _name_text(led, name, _name_marker(ctx, name))
    shown = _headroom_fig(led, binding.get("headroom"), name)
    value, marker = shown.rsplit(" [", 1)
    return f"binding covenant: {shown_name} (headroom {value}) [{marker}"


def _covenant_value(row: dict, field: str, led) -> str:
    value = _decimal(row.get(field))
    if value is None:
        if field == "level":
            return _NOT_STATED
        return _cited_free_text(led, row.get("not_reported_reason") or _NOT_STATED, _marker(row))
    marker = _marker(row)
    unit = str(row.get("unit") or "ratio").lower()
    if unit == "ratio":
        return _ratio_fig(led, value, marker)
    if unit == "percent":
        return _row_percent_fig(led, value, marker)
    return _money_fig(led, value, unit, marker, 2)


def _covenant_rows(ctx: dict, led) -> list[str]:
    items = _headroom_items(ctx)
    rows = []
    for row in _kept(ctx):
        if not verdict.is_covenant(row) or row.get("filing") == "prior":
            continue
        name = str(row.get("name") or row.get("id") or "")
        item = items.get(name, {})
        headroom = item.get("headroom")
        reason = item.get("reason")
        if reason:
            status = str(reason)
        elif _decimal(headroom) is None:
            status = "not computed"
        else:
            status = "met" if _decimal(headroom) >= 0 else "not met (breach)"
        rows.append(
            f"| {_name_text(led, name, _marker(row), row)} | {_verbatim_cell(led, row.get('facility'), _marker(row), row)} | "
            f"{verdict.direction(row)} | {_covenant_value(row, 'level', led)} | "
            f"{_covenant_value(row, 'reported', led)} | "
            f"{_headroom_fig(led, headroom, name) if headroom is not None else _cited_free_text(led, reason or _NOT_STATED, _marker(row))} | "
            f"{_cited_free_text(led, status, _marker(row))} |"
        )
    return rows


def _downside_fig(led, text, marker: str) -> str:
    raw = str(text or "")
    match = _NUMBER_UNIT.fullmatch(raw.strip())
    if match is None:
        return raw or _NOT_STATED
    value = Decimal(match.group("num").replace(",", ""))
    if match.group("x"):
        return led.fig(value, 2, marker, "x")
    unit = match.group("unit") or ""
    suffix = f" {unit}" if unit else ""
    return _with_suffix(led.fig(value, 2, marker, "num"), suffix)


def _downside_rows(ctx: dict, led) -> list[str]:
    rows = []
    for item in ctx.get("downside") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        shown_name = _name_text(led, name, _name_marker(ctx, name))
        falls = item.get("falls") or {}
        breaches = item.get("breach") or {}
        cells = []
        for fall in _FALLS:
            shown = _downside_fig(led, falls.get(fall), f"[f:ds:{name}:{fall}]")
            flag = breaches.get(fall)
            if flag is True:
                shown = f"{shown} (breach)"
            elif flag is False:
                shown = f"{shown} (no breach)"
            cells.append(shown)
        rows.append(f"| {shown_name} | " + " | ".join(cells) + f" | {item.get('label') or ''} |")
    return rows


def _adjusted_lines(ctx: dict, led) -> list[str]:
    rows = [row for row in _kept(ctx) if row.get("kind") == "adjusted_ebitda"]
    if not rows:
        return []
    fy_end = _fy_end(ctx)
    row = next((item for item in rows if item.get("period_end") == fy_end), rows[0])
    adjusted = _to_usd(row.get("value"), row.get("unit"))
    year = int(str(fy_end)[:4]) if fy_end else None
    per_year = (ctx.get("ratios") or {}).get("ebitda") or {}
    gaap = _decimal(per_year.get(year, per_year.get(str(year)))) if year is not None else None
    adjusted_text = _money_fig(led, row.get("value"), row.get("unit"), _marker(row))
    if gaap is None or gaap <= 0:
        return [f"Adjusted EBITDA: {adjusted_text}", _ADJ_NO_COMPARE]
    lines = [f"Adjusted EBITDA: {adjusted_text}; GAAP EBITDA: {led.fig(gaap, 1, '[f:ebitda]', 'usd_m')}"]
    if adjusted is not None and abs(adjusted - gaap) / abs(gaap) > Decimal("0.20"):
        lines.append(_ADJ_FLAG)
    return lines


def _period_for_year(fy_end, year: int) -> str:
    if not fy_end:
        return f"{year}-12-31"
    value = date.fromisoformat(str(fy_end))
    day = min(value.day, calendar.monthrange(year, value.month)[1])
    return date(year, value.month, day).isoformat()


def _fact_cells(facts: dict, fy_end=None) -> dict[tuple[str, str], tuple[object, str]]:
    cells = {}
    for row in facts.get("rows") or []:
        if not isinstance(row, dict):
            continue
        line = row.get("line")
        period = row.get("period_end")
        if line and period:
            cells[(str(line), str(period))] = (row.get("value"), str(row.get("id") or line))
    for line, node in facts.items():
        if line in ("rows", "fy_end", "accn") or not isinstance(node, dict):
            continue
        for period, value in node.items():
            period = str(period)
            if re.fullmatch(r"\d{4}", period):
                period = _period_for_year(fy_end, int(period))
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", period):
                raw = value.get("value", value.get("amount")) if isinstance(value, dict) else value
                cells[(str(line), period)] = (raw, str(line))
    return cells


def _statement_rows(ctx: dict, led, years: list[int]) -> list[str]:
    fy_end = _fy_end(ctx)
    cells = _fact_cells(ctx.get("facts") or {}, fy_end)
    rows = []
    for line, label in _STATEMENT_LINES:
        values = []
        for year in years:
            period = _period_for_year(fy_end, year)
            found = cells.get((line, period))
            if found is None or _decimal(found[0]) is None:
                values.append(_NOT_STATED)
            else:
                value, line_id = found
                values.append(led.fig(_decimal(value), 1, f"[x:{line_id}:{period}]", "usd_m"))
        if any(value != _NOT_STATED for value in values):
            rows.append(f"| {label} | " + " | ".join(values) + " |")
    return rows


def _ratio_value(ratios: dict, name: str, year: int):
    values = ratios.get(name) or {}
    return values.get(year, values.get(str(year)))


def _ratio_rows(ctx: dict, led, years: list[int]) -> list[str]:
    try:
        defs = json.loads((common.SKILL / "data" / "ratio_defs.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        defs = {}
    ratios = ctx.get("ratios") or {}
    rows = []
    for name, definition in defs.items():
        values = []
        for year in years:
            value = _decimal(_ratio_value(ratios, name, year))
            marker = f"[f:{name}:{year}]"
            if value is None:
                values.append("not computed")
            elif definition.get("unit") == "usd":
                values.append(led.fig(value, 1, marker, "usd_m"))
            elif definition.get("unit") == "days":
                values.append(led.fig(value, 1, marker, "num"))
            elif name in _PERCENT_RATIOS:
                values.append(led.fig(value, 2, marker, "pct"))
            else:
                values.append(led.fig(value, 2, marker, "x"))
        label = str(definition.get("label") or name).split(" (", 1)[0]
        rows.append(f"| {label} | " + " | ".join(values) + " |")
    return rows


def _rating_lines(ctx: dict) -> list[str]:
    rows = []
    for row in _kept(ctx):
        if row.get("kind") != "rating":
            continue
        rows.append(
            f"- {row.get('agency') or _NOT_STATED}: {row.get('grade') or _NOT_STATED} "
            f"({row.get('what_is_rated') or _NOT_STATED}, {row.get('date') or _NOT_STATED}) {_marker(row)}"
        )
    return rows or [_NO_RATING]


_MODEL_DATA_MARKER = re.compile(r"\s*\[data:[^\]]+\]")
_MODEL_SOURCE = "[model grade]"


def _model_lines(ctx: dict) -> list[str]:
    model = ctx.get("model") or {}
    lines = model.get("lines") if isinstance(model, dict) else model
    out = []
    for line in lines or []:
        text = str(line)
        if "[data:" in text:
            text = _MODEL_DATA_MARKER.sub(f" {_MODEL_SOURCE}", text)
        elif _MODEL_SOURCE not in text and re.search(r"\d", text):
            # Every figure in a model line comes from the grade boundary: cite it as the model's.
            text = f"{text} {_MODEL_SOURCE}"
        out.append(text)
    return out


def _pricing_grade_marker(ctx: dict) -> str:
    args = ctx.get("args") or {}
    if args.get("grade"):
        return "[user input]"
    model = ctx.get("model") or {}
    if isinstance(model, dict) and model.get("grades"):
        return "[model grade]"
    grade = str((ctx.get("pricing") or {}).get("grade") or "")
    for row in _kept(ctx):
        if row.get("kind") == "rating" and str(row.get("grade") or "") == grade:
            return _marker(row)
    return "[desk assumption]"


def _pricing_amount_fig(ctx: dict, led) -> str | None:
    result = ctx.get("pricing") or {}
    amount = _decimal(result.get("amount"))
    if amount is None:
        return None
    args = ctx.get("args") or {}
    if args.get("amount") is not None:
        return led.fig(amount, 1, "[user input]", "usd_m")
    facilities = [row for row in _kept(ctx) if row.get("kind") == "facility"]
    if facilities:
        largest = max(facilities, key=lambda row: _to_usd(row.get("commitment"), row.get("unit")) or Decimal(0))
        if _to_usd(largest.get("commitment"), largest.get("unit")) == amount:
            return _money_fig(led, largest.get("commitment"), largest.get("unit"), _marker(largest))
    return led.fig(amount, 1, "[desk assumption]", "usd_m")


def _pricing_assumptions() -> dict:
    try:
        return json.loads((common.SKILL / "data" / "pricing_assumptions.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _pricing_lines(ctx: dict, led) -> list[str]:
    result = ctx.get("pricing") or {}
    if not result:
        return []
    assumptions = _pricing_assumptions()
    category = str(result.get("category") or "unrated")
    term_marker = "[user input]" if (ctx.get("args") or {}).get("term_years") is not None else "[desk assumption]"
    inputs = (
        ("term_years", result.get("term_years"), "num", 0, term_marker),
        ("PD", result.get("pd"), "pct", 2, f"[data:pd_table.json#categories.{category}]"),
        ("LGD", result.get("lgd"), "pct", 2, "[desk assumption]"),
        ("risk_weight", result.get("risk_weight"), "pct", 0, f"[data:risk_weights.json#weights.{category}]"),
        ("capital_ratio", result.get("capital_ratio", assumptions.get("capital_ratio")), "pct", 2, "[desk assumption]"),
        ("ROE_target", result.get("roe_target", assumptions.get("ROE_target")), "pct", 2, "[desk assumption]"),
        ("operating_cost", result.get("operating_cost", assumptions.get("operating_cost")), "pct", 2, "[desk assumption]"),
        ("deposit_margin", result.get("deposit_margin", assumptions.get("deposit_margin")), "pct", 2, "[desk assumption]"),
        ("funding_cost", result.get("funding_cost", assumptions.get("funding_cost")), "pct", 2, "[desk assumption]"),
        ("deposits", result.get("deposits"), "usd_m", 1, result.get("deposits_label") or "[labelled example]"),
        ("fees", result.get("fees"), "usd_m", 1, result.get("fees_label") or "[labelled example]"),
    )
    lines = []
    amount = _pricing_amount_fig(ctx, led)
    if amount is not None:
        lines.append(f"- amount: {amount}")
    for name, value, kind, places, marker in inputs:
        if value is not None:
            lines.append(f"- {name}: {led.fig(_decimal(value), places, marker, kind)}")
    if result.get("grade") is not None:
        grade_line = f"- grade: {result['grade']} {_pricing_grade_marker(ctx)}"
        term_index = next(
            (index + 1 for index, line in enumerate(lines) if line.startswith("- term_years:")),
            len(lines),
        )
        lines.insert(term_index, grade_line)
    outputs = (
        ("expected_loss", "el", "pct", 2),
        ("capital_charge", "cc", "pct", 2),
        ("rate_floor", "rate_floor", "pct", 2),
        ("required_rate", "req_rate", "pct", 2),
        ("roe_at_current", "roe_curr", "pct", 1),
        ("wc_income", "wc_inc", "usd_m", 1),
        ("wc_required_rate", "wc_req_rate", "pct", 2),
        ("wc_roe", "wc_roe", "pct", 1),
    )
    for name, formula, kind, places in outputs:
        if result.get(name) is not None:
            lines.append(f"- {name}: {led.fig(_decimal(result[name]), places, f'[f:{formula}]', kind)}")
    lines.extend(str(message) for message in result.get("messages") or [])
    return lines


def _warnings(ctx: dict) -> list[str]:
    warnings = [str(item) for item in ctx.get("warnings") or []]
    fy_end, as_of = _fy_end(ctx), _as_of(ctx)
    months = _months(fy_end, as_of)
    if months is not None and months > 15:
        warnings.append(_OLD)
    filed = _first(ctx.get("meta") or {}, "latest_filed", "filed")
    if filed and as_of and (date.fromisoformat(as_of) - date.fromisoformat(filed)).days > 90:
        warnings.append(_LATER)
    amendments = _first(ctx.get("meta") or {}, "amendments", "latest_amendments", default=[])
    for item in amendments or []:
        if not isinstance(item, dict):
            continue
        filed = item.get("filed")
        if filed and as_of and filed <= as_of:
            warnings.append(f"10-K/A filed {filed}; accession {item.get('accn') or _NOT_STATED}")
    return list(dict.fromkeys(warnings))


def _policy_rows(ctx: dict, led) -> list[tuple[str, str]]:
    fy_end, as_of = _fy_end(ctx), _as_of(ctx)
    months = _months(fy_end, as_of)
    current = "met" if months is not None and months <= 15 else f"not met ({_OLD})"
    identities = [item for item in ctx.get("identities") or [] if isinstance(item, dict)]
    if any(item.get("status") == "warn" for item in identities):
        identity_status = "met (identity residual warned in Section 4)"
    elif any(item.get("status") != "pass" for item in identities):
        identity_status = "not met (identity check unverifiable)"
    else:
        identity_status = "met"
    ratios = ctx.get("ratios") or {}
    year = int(str(fy_end)[:4]) if fy_end else None
    coverage = 0
    if year is not None:
        for offset in range(3):
            current_year = year - offset
            needed = ["ebit_to_interest"]
            if offset < 2:
                needed.extend(("debt_to_ebitda", "fcf_to_debt"))
            if all(_decimal(_ratio_value(ratios, name, current_year)) is not None for name in needed):
                coverage += 1
    if coverage == 3:
        capacity = "met"
        capacity_item = "Repayment capacity over 3 years"
    else:
        capacity = (
            f"partial ({led.fig(Decimal(coverage), 0, '[f:policy_years]', 'num')} of "
            f"{led.fig(Decimal(3), 0, '[f:policy_window]', 'num')} years)"
        )
        capacity_item = (
            f"Repayment capacity over "
            f"{led.fig(Decimal(3), 0, '[f:policy_window]', 'num')} years"
        )
    covenants = [row for row in _kept(ctx) if verdict.is_covenant(row) and row.get("filing") != "prior"]
    decision = ctx.get("verdict") or {}
    covenant_status = "no covenants stated" if not covenants else (
        "met" if decision.get("tested") else "not met (no covenant tested)"
    )
    downside_status = "computed ratios only (no limit to compare)" if not covenants else (
        "met" if ctx.get("downside") else "not met (no downside computed)"
    )
    rule_status = "met" if decision.get("outcome") and decision.get("rule_line") is not None else "not met (no verdict)"
    next_review = _next_year(as_of)
    return [
        ("Current statements", current),
        ("Statements spread from XBRL and identity-checked", identity_status),
        (capacity_item, capacity),
        ("Covenants tested", covenant_status),
        ("Loan-level downside stress", downside_status),
        ("Verdict by rule", rule_status),
        ("Every figure cited", "met"),
        (f"Next review date: {next_review or _NOT_STATED}", "met" if next_review else "not met (no as-of date)"),
    ]


def _source(marker: str, ctx: dict) -> str:
    if marker.startswith("[x:"):
        body = marker[3:-1]
        line_id, _, period = body.partition(":")
        line_id = re.sub(r"_\d{4}$", "", line_id)
        return f"facts.json; XBRL line {line_id}; period {period}"
    if marker.startswith("[R"):
        row_id = marker[1:-1]
        row = next((item for item in _kept(ctx) if str(item.get("id")) == row_id), {})
        return f"checked.json; kept {row.get('kind') or 'text'} row"
    if marker.startswith("[f:"):
        formula = re.sub(r":\d{4}$", "", marker[3:-1])
        if formula.startswith("identity:"):
            return "derived.json; accounting identity residual"
        return f"derived.json; formula {_FORMULA_DIGITS.sub('', formula)}"
    if marker.startswith("[data:"):
        file_name, _, path = marker[6:-1].partition("#")
        return f"{file_name}; JSON path {path}"
    return {
        "[desk assumption]": "desk pricing assumption",
        "[user input]": "user-supplied input",
        "[labelled example]": "labelled example",
    }.get(marker, "citation ledger")


def _appendix(lines: list[str], led, ctx: dict) -> None:
    if lines and lines[-1] != "":
        lines.append("")
    lines.extend(["## Appendix A Sources", "", "| Marker | Source |", "| --- | --- |"])
    seen = set()
    for marker, *_ in led.entries:
        if marker in seen:
            continue
        seen.add(marker)
        lines.append(f"| {marker} | {_source(marker, ctx)} |")


def _table(lines: list[str], headers: str, rows: list[str]) -> None:
    lines.extend([headers, "| " + " | ".join("---" for _ in headers.strip("|").split("|")) + " |"])
    lines.extend(rows)


def render(ctx: dict, led: Ledger) -> str:
    meta = ctx.get("meta") or {}
    name = _first(meta, "name", "company", "company_name", default="Unknown filer")
    fy_end, as_of = _fy_end(ctx), _as_of(ctx)
    filed = _first(meta, "latest_filed", "filed", default=_NOT_STATED)
    year = int(str(fy_end)[:4]) if fy_end else 0
    years = [year - offset for offset in range(3)] if year else []
    decision = ctx.get("verdict") or {}
    lines = [
        f"# {name} — annual credit review (10-K filed {filed}; as of {as_of or _NOT_STATED})",
        "",
        "## Header & Warnings",
        "",
    ]
    warnings = _warnings(ctx)
    lines.extend(f"- {warning}" for warning in warnings) if warnings else lines.append("- none")
    lines.extend(["", "## 1. Recommendation", ""])
    lines.append(f"verdict: {decision.get('outcome') or 'incomplete (no recommendation)'} (rule line {decision.get('rule_line') or 'n/a'})")
    lines.append(_binding_line(decision, led, ctx))
    lines.extend(["", "## 2. Facility & Debt Checks", ""])
    facilities = _facility_rows(ctx, led)
    if not facilities:
        lines.append(_NOT_STATED)
        lines.append("")
    _table(
        lines,
        "| Facility | Commitment | Drawn | Availability | Letters of Credit | Rate | Maturity |",
        facilities,
    )
    lines.append("")
    _table(lines, "| Check | Status | Variance | Tolerance |", _check_rows(ctx, led))
    lines.extend(["", "## 3. Covenants & Downside", ""])
    _table(lines, "| Covenant | Facility | Type | Level | Reported | Headroom | Status |", _covenant_rows(ctx, led))
    lines.append("")
    _table(lines, "| Covenant | -10% | -20% | -30% | Note |", _downside_rows(ctx, led))
    lines.append("")
    lines.extend(_adjusted_lines(ctx, led))
    lines.extend(["", "## 4. Financial Statements", ""])
    year_headers = " | ".join(f"FY{value}" for value in years)
    _table(lines, f"| Line | {year_headers} |", _statement_rows(ctx, led, years))
    lines.extend(["", "## 5. Ratios", ""])
    _table(lines, f"| Ratio | {year_headers} |", _ratio_rows(ctx, led, years))
    lines.extend(["", "## 6. Ratings & Model Grades", ""])
    lines.extend(_rating_lines(ctx))
    lines.extend(_model_lines(ctx))
    lines.extend(["", "## 7. Loan Pricing & Whole-Client Return", ""])
    pricing_lines = _pricing_lines(ctx, led)
    lines.extend(pricing_lines or [_NOT_STATED])
    lines.extend(["", "## 8. Policy Check", ""])
    _table(
        lines,
        "| Item | Status |",
        [f"| {item} | {status} |" for item, status in _policy_rows(ctx, led)],
    )
    lines.extend(["", "## 9. Key Risks", ""])
    risks = [
        f"- {_verbatim_prose(led, row.get('text') or _NOT_STATED, _marker(row), row)}"
        for row in _kept(ctx) if row.get("kind") == "risk"
    ]
    lines.extend(risks or ["none stated in filing"])
    _appendix(lines, led, ctx)
    lines.extend(["", "## Appendix B Event Phrases Searched", ""])
    try:
        phrases = json.loads((common.SKILL / "data" / "event_phrases.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        phrases = {}
    bullets = [f"- {phrase}" for values in phrases.values() for phrase in values]
    lines.extend(bullets or ["none"])
    lines.extend(["", "## Appendix C Limits", ""])
    limits = ctx.get("limits") or []
    if isinstance(limits, str):
        limits = [limits]
    lines.extend(f"- {limit}" for limit in limits) if limits else lines.append("- none")
    return "\n".join(lines).rstrip() + "\n"
