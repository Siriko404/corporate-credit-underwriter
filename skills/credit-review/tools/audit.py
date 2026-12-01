"""Independent citation audit: re-parse rendered markdown and verify every figure carries a valid source marker."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN

import common

_MARKER = re.compile(
    r"\[x:[^\]\n]+\]"
    r"|\[R\d+\]"
    r"|\[f:[^\]\n]+\]"
    r"|\[data:[^\]\n]+\]"
    r"|\[model grade\]"
    r"|\[desk assumption\]"
    r"|\[user input\]"
    r"|\[labelled example\]"
)
_NUM = re.compile(
    r"(?P<open>\()?\s*(?P<sign>(?<![A-Za-z0-9])-(?!\s))?(?:\$\s*)?(?P<num>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?P<suffix>x|:1(?:\.0+)?(?![\d.])|%|to\s+1(?:\.0+)?(?![\d.]))?\s*(?P<close>\))?",
    re.I,
)
_MONTHS = (
    r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
)
_EXEMPT = re.compile(
    r"\b\d{10}-\d{2}-\d{6}\b"
    r"|\b\d{4}-\d{2}-\d{2}\b"
    r"|\bP\d+\b|\bR\d+\b|\bFY\d{4}\b"
    r"|\brule\s+line\s+\d+\b"
    r"|\b(?:10-K/A|10-K|10-Q|8-K|40-F|20-F)\b"
    r"|(?<![\w.-])(?:-10|-20|-30|10|20)%(?!\d)"
    r"|\[TRUNCATED:[^\]]*\]"
    r"|\bAppendix\s+[ABC]\b"
    r"|(?<!\$)\(\d{1,2}\)(?!\s*(?:%|bps|x|:1|million|thousand|billion))"
    r"|\b(?:" + _MONTHS + r")\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,\s*(?:19|20)\d{2})?\b"
    r"|\b(?:" + _MONTHS + r")\.?\s+(?:19|20)\d{2}\b",
    re.I,
)
_LABEL_LINE = re.compile(r"^\s*[-*]\s+(?P<name>[^:]+):")
_DATA_MARKER = re.compile(r"^\[data:([^#]+)#([^\]]+)\]$")
_X_MARKER = re.compile(r"^\[x:([^:\]]+):([^\]]+)\]$")
_F_MARKER = re.compile(r"^\[f:([^\]]+)\]$")
_LABELS = ("[desk assumption]", "[user input]", "[labelled example]")
_CLI_LINE = re.compile(
    r"^\s*(?:\$\s+(?:credit-review|python3|\./)|credit-review\s+(?:fetch|check|finish|audit)\b)"
)
_LITERALS = frozenset((
    "Agency ratings stated in the 10-K: no agency rating stated in the 10-K",
    "Model grades: not available on this device",
    "Model grades: not computed (no licensed price data for <date>)",
    "Model grades: not graded (missing: <names>)",
    "scores come from agency-rated companies; an unrated company may differ",
    # Fixed model-grade phrases (crmodel.infer, model_gate): percentile names, not figures.
    "input outside training 1st-99th percentile",
    "covariate outside rated training 1st-99th percentiles",
    "No 10-K found; only US 10-K filers are supported",
    "No SEC filer matches <input>.",
    "check.py already ran twice. Rows are final; checked.json is unchanged. Go to step 4.",
    "prior 10-K: only covenant rows allowed",
    "exceeds 6-risk cap",
    "not stated in filing",
    "no limit to compare",
    "not earnings-scaled",
    "in breach at 0%",
    "not tested (trigger not met)",
    "10-K older than 15 months",
    "later 10-Q and 8-K filings were not read",
    "adjusted EBITDA differs from GAAP EBITDA by >20%",
    "priced on full commitment; no CCF applied",
    "not computed (no amount)",
    "not computed (no grade)",
    "not computed (defaulted rating)",
    "not computed (PD table not filled)",
    "ROE at current rate: not computed (no single current rate)",
    "(floored at funding cost + expected loss)",
    "floating spread over desk base rate",
    "INSTALL SUMMARY",
    "input changed after FETCH",
))

def _decimal(value):
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _lookup(data, path):
    current = data
    for part in path.split("."):
        if isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                raise KeyError(path)
        elif isinstance(current, dict) and part in current:
            current = current[part]
        else:
            raise KeyError(path)
    return current


def _row_numbers(row):
    out = []
    if isinstance(row, dict):
        values = [v for k, v in row.items() if k != "id"]
    elif isinstance(row, list):
        values = row
    else:
        values = [row]
    for value in values:
        if isinstance(value, (dict, list)):
            out.extend(_row_numbers(value))
        elif isinstance(value, bool):
            continue
        elif isinstance(value, (int, float, Decimal)):
            out.append(Decimal(str(value)))
        elif isinstance(value, str):
            out.extend(common.numbers_in(value))
            for m in re.finditer(r"\(\s*(\d[\d,]*(?:\.\d+)?)\s*%\s*\)", value):
                num = _decimal(m.group(1).replace(",", ""))
                if num is not None:
                    out.append(num)
    return out


def _fact_value(facts, line_id, period):
    if not isinstance(facts, dict):
        return None
    year = period[:4]
    for key in (f"X_{line_id}_{year}", f"{line_id}_{year}"):
        if key in facts:
            return facts[key]
    node = facts.get(line_id)
    if isinstance(node, dict):
        if period in node:
            return node[period]
        if year in node:
            return node[year]
    rows = facts.get("rows")
    if isinstance(rows, list):
        for row in rows:
            if row.get("id") == line_id and row.get("period_end") == period:
                return row.get("value")
    return None


def _format_source(value, kind, places):
    amount = _decimal(value)
    if amount is None:
        return None
    if kind == "usd_m":
        amount /= Decimal(1000000)
    elif kind == "pct":
        amount *= Decimal(100)
    elif kind == "bps":
        amount *= Decimal(10000)
    quantum = Decimal(1).scaleb(-places)
    rounded = amount.quantize(quantum, rounding=ROUND_HALF_EVEN)
    formatted = f"{rounded:,.{places}f}"
    if kind == "pct":
        formatted += "%"
    elif kind == "x":
        formatted += "x"
    elif kind == "bps":
        formatted += " bps"
    return formatted


def _source_values(marker, ctx):
    if marker.startswith("[x:"):
        match = _X_MARKER.match(marker)
        value = _fact_value(ctx["facts"], match.group(1), match.group(2)) if match else None
        return [] if value is None else [value]
    if marker.startswith("[R"):
        rid = marker[1:-1]
        row = ctx["kept"].get(rid)
        if row is None:
            row = ctx["kept"].get(rid[1:])
        return _row_numbers(row) if row is not None else []
    if marker.startswith("[data:"):
        match = _DATA_MARKER.match(marker)
        obj = ctx["data"].get(match.group(1)) if match else None
        try:
            value = _lookup(obj, match.group(2)) if obj is not None else None
        except (KeyError, ValueError):
            value = None
        return [] if value is None else [value]
    if marker.startswith("[f:"):
        match = _F_MARKER.match(marker)
        value = ctx["derived"].get(match.group(1)) if match else None
        return [] if value is None else [value]
    return None


def _check_entry_source(marker, entry, values):
    formatted, kind, places = entry[1], entry[3], entry[4]
    for value in values:
        if _format_source(value, kind, places) == formatted:
            return []
    return [f"value {formatted} does not match source for {marker}"]



def _is_verbatim_quote_span(span: str, row: dict) -> bool:
    """True when span is a non-empty verbatim substring of the row's source quote(s)."""
    if not isinstance(row, dict):
        return False
    needle = common.norm_space(span).casefold()
    if not needle:
        return False
    for key in ("quote", "reported_quote"):
        quote = row.get(key)
        if isinstance(quote, str) and quote.strip() and needle in common.norm_space(quote).casefold():
            return True
    return False


def _try_consume_verbatim(line: str, seg_start: int, seg_end: int, masked: list[str],
                          marker_spans: list, ctx: dict, consumed: set) -> None:
    seg_markers = [mk for mk in marker_spans if seg_start <= mk[1] and mk[2] <= seg_end]
    if len(seg_markers) != 1 or not seg_markers[0][0].startswith("[R"):
        return
    mk_text, mk_start, mk_end = seg_markers[0]
    if line[mk_end:seg_end].strip():
        return
    span_text = line[seg_start:mk_start].strip()
    # Strip common bullet/field prefixes like "- ", "* ", "rate "
    for prefix in ("- ", "* ", "rate "):
        if span_text.startswith(prefix):
            span_text = span_text[len(prefix):].strip()
    rid = mk_text[1:-1]
    row = ctx["kept"].get(rid) or ctx["kept"].get(rid[1:])
    if row is None or not _is_verbatim_quote_span(span_text, row):
        return
    # A single bare figure is never masked: it is always checked against the ledger (L402).
    # A verbatim range such as a rate text (two or more numbers) stays a quote span (L406).
    is_bare_figure = len(common.numbers_in(span_text)) == 1 and re.fullmatch(
        r"[\$\s\-\+\(\)\d,\.]+(?:x|:1|%|\s+(?:dollars?|thousands?|millions?|billions?|bps))?",
        span_text,
        re.I,
    ) is not None
    if not is_bare_figure:
        for i in range(seg_start, seg_end):
            masked[i] = " "
        consumed.add(mk_start)


def _mask_verbatim_spans(line: str, masked: list[str], marker_spans: list, ctx: dict) -> list:
    """Mask table cells or bullet segments that are verbatim quote spans cited with [R#]."""
    consumed = set()
    if line.lstrip().startswith("|") and line.rstrip().endswith("|"):
        pos = 0
        while True:
            bar = line.find("|", pos)
            if bar == -1:
                break
            nxt = line.find("|", bar + 1)
            if nxt == -1:
                break
            _try_consume_verbatim(line, bar + 1, nxt, masked, marker_spans, ctx, consumed)
            pos = nxt
        return [mk for mk in marker_spans if mk[1] not in consumed]
    # Whole bullet line with single [R#]
    if len(marker_spans) == 1 and marker_spans[0][0].startswith("[R"):
        _try_consume_verbatim(line, 0, len(line), masked, marker_spans, ctx, consumed)
        if consumed:
            return [mk for mk in marker_spans if mk[1] not in consumed]
    # Semicolon/colon segments on bullet lines (e.g. termsheet facility bullets)
    if line.lstrip().startswith(("- ", "* ")):
        colon = line.find(": ")
        if colon != -1:
            _try_consume_verbatim(line, 0, colon, masked, marker_spans, ctx, consumed)
            pos = colon + 2
        else:
            pos = 0
        # Check "rate <verbatim> [R#]; maturity" first in case rate_text contains semicolons
        rate_at = line.find("; rate ", pos)
        mat_at = line.find("; maturity ", rate_at + 1) if rate_at != -1 else -1
        if rate_at != -1:
            _try_consume_verbatim(line, rate_at + 2, mat_at if mat_at != -1 else len(line), masked, marker_spans, ctx, consumed)
        while pos < len(line):
            semi = line.find(";", pos)
            seg_end = semi if semi != -1 else len(line)
            _try_consume_verbatim(line, pos, seg_end, masked, marker_spans, ctx, consumed)
            if semi == -1:
                break
            pos = semi + 1
    return [mk for mk in marker_spans if mk[1] not in consumed]

def _check_marker(marker, shown, line, ctx):
    if marker == "[model grade]":
        return []
    problems = []
    entries = ctx["ledger"].get(marker, [])
    index = ctx["ledger_seq"].get(marker, 0)
    has_entry = index < len(entries)
    if has_entry:
        ctx["ledger_seq"][marker] = index + 1
        formatted = entries[index][1]
        shown_numbers = common.numbers_in(formatted)
        if shown_numbers and shown != shown_numbers[0]:
            problems.append(f"value {shown} does not match ledger for {marker}")
    else:
        problems.append(f"no ledger entry for {marker}")

    if marker in _LABELS:
        match = _LABEL_LINE.match(line)
        name = match.group("name").strip() if match else None
        required = ctx["labels"].get(name)
        if required != marker:
            problems.append(f"label for {name!r} must be {required!r}, got {marker!r}")
        return problems

    values = _source_values(marker, ctx)
    if values is None:
        problems.append(f"unknown marker {marker}")
    elif not values:
        problems.append(f"source not found for {marker}")
    elif has_entry:
        problems.extend(_check_entry_source(marker, entries[index], values))
    return problems


def check(md: str, sources: dict) -> list[str]:
    ledger = {}
    for entry in sources.get("ledger") or []:
        ledger.setdefault(entry[0], []).append(entry)
    ctx = {
        "ledger": ledger,
        "ledger_seq": {},
        "facts": sources.get("facts") or {},
        "kept": sources.get("kept") or {},
        "derived": sources.get("derived") or {},
        "data": sources.get("data") or {},
        "labels": sources.get("labels") or {},
        "literals": set(sources.get("literals") or ()),
    }

    problems = []
    for line in (md or "").splitlines():
        stripped = line.lstrip()
        if (
            not stripped
            or stripped.startswith("#")
            or stripped.startswith("```")
            or _CLI_LINE.match(line)
            or line in _LITERALS
            or line in ctx["literals"]
        ):
            continue
        marker_spans = [(m.group(0), m.start(), m.end()) for m in _MARKER.finditer(line)]
        masked = list(line)
        for _, start, end in marker_spans:
            for i in range(start, end):
                masked[i] = " "
        marker_spans = _mask_verbatim_spans(line, masked, marker_spans, ctx)
        masked_text = "".join(masked)
        # Mask embedded literal phrases (e.g. 'in breach at 0%' inside a table cell)
        for literal in _LITERALS | ctx["literals"]:
            if not literal:
                continue
            start_at = 0
            while True:
                idx = masked_text.find(literal, start_at)
                if idx == -1:
                    break
                for i in range(idx, idx + len(literal)):
                    masked[i] = " "
                start_at = idx + len(literal)
        masked_text = "".join(masked)
        marker_starts = {start for _, start, _ in marker_spans}
        for match in _EXEMPT.finditer(masked_text):
            # Do not exempt a percentage that is explicitly followed by a citation marker
            tail_ws = match.end()
            while tail_ws < len(line) and line[tail_ws] == " ":
                tail_ws += 1
            if match.group(0).endswith("%") and tail_ws in marker_starts:
                continue
            for i in range(match.start(), match.end()):
                masked[i] = " "
        masked_text = "".join(masked)
        for match in common._GRADE_TOKEN.finditer(masked_text):
            for i in range(match.start(), match.end()):
                masked[i] = " "
        masked_text = "".join(masked)
        marker_by_end = {end: mk for mk, _, end in marker_spans}
        tokens = []
        for m in _NUM.finditer(masked_text):
            raw = m.group(0).strip()
            has_sign = bool(m.group("sign"))
            if has_sign and m.start("sign") in marker_by_end and tokens:
                prev_raw = tokens[-1][0]
                prev_num = re.search(r"\d[\d,]*(?:\.\d+)?", prev_raw)
                cur_num = m.group("num")
                mk_text = marker_by_end[m.start("sign")]
                row_id = mk_text[1:-1] if mk_text.startswith("[R") and mk_text.endswith("]") else ""
                row_obj = (ctx.get("kept") or {}).get(row_id) if isinstance(ctx, dict) else None
                quote_str = str((row_obj or {}).get("quote") or "") + " " + str((row_obj or {}).get("reported_quote") or "")
                if prev_num and re.search(
                    rf"{re.escape(prev_num.group(0))}\s*-\s*{re.escape(cur_num)}",
                    quote_str,
                ):
                    raw = raw.lstrip("-").strip()
                    has_sign = False
            tokens.append((
                raw, m.start("num"), m.end("num"),
                has_sign, bool(m.group("open") and m.group("close")),
            ))
        for index, (raw, start, end, sign, paren) in enumerate(tokens):
            next_start = tokens[index + 1][1] if index + 1 < len(tokens) else len(line)
            gap = [mk for mk in marker_spans if end <= mk[1] < next_start]
            shown = common.numbers_in(raw)[0]
            if paren and not sign:
                close_at = line.find(")", end)
                if close_at != -1 and any(end <= mk[1] <= close_at for mk in marker_spans):
                    shown = abs(shown)
            if not gap:
                problems.append(f"uncited number {raw!r}")
            else:
                for mk in gap:
                    problems.extend(_check_marker(mk[0], shown, line, ctx))
    return problems
