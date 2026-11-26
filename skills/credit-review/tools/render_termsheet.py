"""Render the renewal term sheet from kept filing rows and the citation ledger."""
from __future__ import annotations

import verdict
from ledger import Ledger, cited_text as _cited_text

from render_review import (
    _NOT_STATED,
    _appendix,
    _cited_free_text,
    _as_of,
    _binding_line,
    _covenant_value,
    _first,
    _headroom_fig,
    _headroom_items,
    _kept,
    _marker,
    _money_fig,
    _name_marker,
    _name_text,
    _next_year,
    _rate_text_fig,
)

def _facility_bullets(ctx: dict, led) -> list[str]:
    lines = []
    for row in _kept(ctx):
        if row.get("kind") != "facility":
            continue
        marker = _marker(row)
        unit = row.get("unit") or "dollars"
        lines.append(
            f"- {_name_text(led, row.get('name') or _NOT_STATED, marker, row)}: commitment "
            f"{_money_fig(led, row.get('commitment'), unit, marker)}; drawn "
            f"{_money_fig(led, row.get('drawn'), unit, marker)}; availability "
            f"{_money_fig(led, row.get('availability'), unit, marker)}; letters of credit "
            f"{_money_fig(led, row.get('letters_of_credit'), unit, marker)}; rate "
            f"{_rate_text_fig(led, row.get('rate_text'), marker, row)}; maturity "
            f"{row.get('maturity_date') or _NOT_STATED}"
        )
    return lines


def _maturity_bullets(ctx: dict, led) -> list[str]:
    lines = []
    for row in _kept(ctx):
        marker = _marker(row)
        if row.get("kind") == "maturity":
            lines.append(
                f"- FY{row.get('year')}: "
                f"{_money_fig(led, row.get('amount'), row.get('unit'), marker)}"
            )
        elif row.get("kind") == "facility" and row.get("maturity_date"):
            name = _name_text(led, row.get("name") or _NOT_STATED, marker, row)
            suffix = "" if marker in name else f" {marker}"
            lines.append(f"- {name}: {row['maturity_date']}{suffix}")
    return lines


def _amendment_bullets(ctx: dict, led) -> list[str]:
    lines = []
    for row in _kept(ctx):
        if row.get("kind") != "amendment":
            continue
        day = row.get("date")
        change = row.get("change") or row.get("quote") or _NOT_STATED
        prefix = f"{day}: " if day else ""
        lines.append(f"- {prefix}{_cited_text(led, change, _marker(row))}")
    return lines


def _covenant_bullets(ctx: dict, led) -> list[str]:
    items = _headroom_items(ctx)
    lines = []
    for row in _kept(ctx):
        if not verdict.is_covenant(row) or row.get("filing") == "prior":
            continue
        name = str(row.get("name") or row.get("id") or "")
        item = items.get(name, {})
        headroom = item.get("headroom")
        lines.append(
            f"- {_name_text(led, name, _marker(row), row)}: {verdict.direction(row)}; level {_covenant_value(row, 'level', led)}; "
            f"reported {_covenant_value(row, 'reported', led)}; headroom "
            f"{_headroom_fig(led, headroom, name) if headroom is not None else _cited_free_text(led, item.get('reason') or _NOT_STATED, _marker(row))}"
        )
    return lines


def _condition_bullets(ctx: dict, led) -> list[str]:
    decision = ctx.get("verdict") or {}
    if not decision:
        return []
    lines = [
        f"- verdict: {decision.get('outcome') or 'incomplete (no recommendation)'} "
        f"(rule line {decision.get('rule_line') or 'n/a'})",
        f"- {_binding_line(decision, led, ctx)}",
    ]
    if decision.get("outcome") == "renew":
        lines.append("- Conditions: none required by the rule.")
    else:
        for item in decision.get("not_tested") or []:
            if isinstance(item, dict):
                name = str(item.get("name") or _NOT_STATED)
                marker = _name_marker(ctx, name)
                lines.append(
                    f"- {_name_text(led, name, marker)}: "
                    f"{_cited_free_text(led, item.get('reason') or _NOT_STATED, marker)}"
                )
    return lines


def _reporting_bullets(ctx: dict) -> list[str]:
    next_review = _next_year(_as_of(ctx))
    if not next_review:
        return []
    return ["- Annual statements required.", f"- Next review: {next_review}"]


def render(ctx: dict, led: Ledger) -> str:
    meta = ctx.get("meta") or {}
    name = _first(meta, "name", "company", "company_name", default="Unknown filer")
    as_of = _as_of(ctx) or _NOT_STATED
    parties = [f"- Borrower: {name}"] if name != "Unknown filer" else []
    facilities = _facility_bullets(ctx, led)
    maturities = _maturity_bullets(ctx, led)
    amendments = _amendment_bullets(ctx, led)
    covenants = _covenant_bullets(ctx, led)
    conditions = _condition_bullets(ctx, led)
    reporting = _reporting_bullets(ctx)
    lines = [f"# Summary of terms at renewal: {name} — as of {as_of}", ""]
    sections = (
        ("## 1. Parties", parties),
        ("## 2. Facilities", facilities),
        ("## 3. Maturity", maturities),
        ("## 4. Pricing Changes in Latest Amendment", amendments),
        ("## 5. Financial Covenants", covenants),
        ("## 6. Conditions at Renewal", conditions),
        ("## 7. Reporting and Review", reporting),
    )
    for heading, bullets in sections:
        lines.extend([heading, ""])
        lines.extend(bullets or [_NOT_STATED])
        lines.append("")
    _appendix(lines, led, ctx)
    return "\n".join(lines).rstrip() + "\n"
