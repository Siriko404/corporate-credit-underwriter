"""Twenty XBRL-derived ratios evaluated with Decimal arithmetic; missing inputs stay None."""
from __future__ import annotations

import ast
import operator
import re
from decimal import Decimal, DecimalException, ROUND_HALF_EVEN

_ID = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*_[A-Za-z0-9_]+\b")
_TAIL_YEAR = re.compile(r"_([0-9]{4})$")
_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_QUANT = {
    "usd": Decimal("1"),
    "days": Decimal("0.1"),
    "ratio": Decimal("0.0001"),
}
_TOL = {"usd": 0.5, "days": 0.05, "ratio": 0.00005}
_LINE_ID = re.compile(r"^X_(.+)_([0-9]{4})$")


def _line_of(rid: str) -> str:
    match = _LINE_ID.fullmatch(rid)
    if match is not None:
        return match.group(1)
    match = _TAIL_YEAR.search(rid)
    if match is not None:
        rid = rid[: match.start()]
    return rid[2:] if rid.startswith("X_") else rid


def _lines(rids) -> list[str]:
    return _unique(_line_of(rid) for rid in rids)


def _decimal(value) -> Decimal:
    return Decimal(str(value))


def _eval(node, values: dict[str, Decimal]) -> Decimal:
    if isinstance(node, ast.Expression):
        return _eval(node.body, values)
    if isinstance(node, ast.Constant):
        if type(node.value) not in (int, float):
            raise ValueError("number required")
        return _decimal(node.value)
    if isinstance(node, ast.Name):
        if node.id not in values:
            raise ValueError("name not an input")
        return values[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval(node.operand, values)
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        return _BINOPS[type(node.op)](
            _eval(node.left, values), _eval(node.right, values)
        )
    raise ValueError("part not allowed")


def _unique(items) -> list:
    seen = set()
    result = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _year_of(row: dict) -> int | None:
    rid = row.get("id")
    if isinstance(rid, str):
        match = _TAIL_YEAR.search(rid)
        if match is not None:
            return int(match.group(1))
    period_end = row.get("period_end")
    if isinstance(period_end, str) and len(period_end) >= 4:
        head = period_end[:4]
        if head.isdigit():
            return int(head)
    return None


def _fill(template: str, year: int) -> str:
    return template.replace("{y}", str(year)).replace("{p}", str(year - 1))


def _divisor(formula: str) -> str | None:
    depth = 0
    slash = None
    for index, char in enumerate(formula):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "/" and depth == 0:
            slash = index
    if slash is None:
        return None
    text = formula[slash + 1 :].strip()
    if text.startswith("(") and text.endswith(")"):
        depth = 0
        outer = True
        for index, char in enumerate(text):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0 and index != len(text) - 1:
                    outer = False
                    break
        if outer:
            text = text[1:-1].strip()
    return text


def _inputs(facts: dict) -> tuple[dict, list[int]]:
    rows = facts.get("rows") if isinstance(facts, dict) else None
    values: dict[str, object] = {}
    years: set[int] = set()
    if isinstance(rows, list):
        for row in rows:
            rid = row.get("id")
            value = row.get("value")
            if rid is not None:
                values[rid] = value
            line = row.get("line")
            year = _year_of(row)
            if isinstance(line, str) and year is not None:
                values[f"X_{line}_{year}"] = value
                values[f"{line}_{year}"] = value
            if year is not None:
                years.add(year)
    elif isinstance(facts, dict):
        for rid, value in facts.items():
            if isinstance(value, dict):
                for year, nested in value.items():
                    year = int(year)
                    values[f"X_{rid}_{year}"] = nested
                    values[f"{rid}_{year}"] = nested
                    years.add(year)
                continue
            values[str(rid)] = value
            year = _year_of({"id": str(rid)})
            if year is not None:
                years.add(year)
    else:
        for row in facts:
            rid = row.get("id")
            if rid is not None:
                values[rid] = row.get("value")
            year = _year_of(row)
            if year is not None:
                years.add(year)
    return values, sorted(years)


def _definitions(defs: dict) -> list[tuple[str, dict]]:
    if isinstance(defs, dict) and isinstance(defs.get("ratios"), list):
        defs = defs["ratios"]
    if isinstance(defs, dict):
        return [(name, body) for name, body in defs.items()]
    return [(item["name"], item) for item in defs]


def _rounded(value: Decimal, unit: str) -> Decimal:
    quantum = _QUANT[unit]
    while True:
        rounded = value.quantize(quantum, rounding=ROUND_HALF_EVEN)
        bound = max(Decimal("0.00005"), Decimal("0.002") * abs(rounded))
        tol = min(_decimal(_TOL[unit]), bound)
        if abs(value - rounded) <= tol:
            return rounded
        quantum = quantum / 10


def _compute(facts: dict, defs: dict) -> tuple[dict, list[dict]]:
    values, years = _inputs(facts)
    result: dict[str, dict[int, Decimal | None]] = {}
    missing: list[dict] = []
    for name, definition in _definitions(defs):
        template = definition["formula"]
        unit = definition["unit"]
        per_year: dict[int, Decimal | None] = {}
        for year in years:
            formula = _fill(template, year)
            ids = _unique(_ID.findall(formula))
            absent = [
                rid for rid in ids if rid not in values or values[rid] is None
            ]
            if absent:
                per_year[year] = None
                missing.append(
                    {"ratio_id": name, "year": year, "missing": _lines(absent)}
                )
                continue
            context = {rid: _decimal(values[rid]) for rid in ids}
            divisor = _divisor(formula)
            divisor_ids = _unique(_ID.findall(divisor)) if divisor else []
            try:
                if (
                    divisor is not None
                    and _eval(ast.parse(divisor, mode="eval"), context) == 0
                ):
                    raise ZeroDivisionError("zero divisor")
                value = _eval(ast.parse(formula, mode="eval"), context)
            except (
                SyntaxError,
                ValueError,
                ArithmeticError,
                DecimalException,
                ZeroDivisionError,
            ):
                per_year[year] = None
                missing.append(
                    {
                        "ratio_id": name,
                        "year": year,
                        "missing": _lines(divisor_ids or ids),
                    }
                )
                continue
            if not value.is_finite():
                per_year[year] = None
                missing.append(
                    {"ratio_id": name, "year": year, "missing": _lines(ids)}
                )
                continue
            per_year[year] = _rounded(value, unit)
        result[name] = per_year
    return result, missing


def build(facts: dict, defs: dict) -> dict:
    return _compute(facts, defs)[0]


def build_with_missing(facts: dict, defs: dict) -> tuple[dict, list[dict]]:
    return _compute(facts, defs)
