from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path

import common

DATA = common.SKILL / "data"
PASSAGE_CAP = 8000
TABLE_ROW_CAP = 100
TOTAL_CAP = 150000

BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "title", "center",
         "blockquote", "pre", "ul", "ol"}
_EXHIBIT_TABLE = re.compile(r"Row:\s*Exhibit\s*(?:No\.?|Number)\s*\|", re.I)


def _load(name: str) -> dict:
    try:
        value = json.loads((DATA / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


INJECTION = _load("injection.json").get("patterns", [])
EVENT_PHRASES = _load("event_phrases.json")

_INJECTION = [re.compile(p, re.I | re.M) for p in INJECTION if p]


def _words(*keys: str) -> list[str]:
    return [re.escape(word) for key in keys for word in EVENT_PHRASES.get(key, [])]


CATEGORY_KEYWORDS = {
    1: [r"\bauditor\b", r"\bgoing concern\b", r"substantial doubt", *_words("going_concern_paragraph", "payment_default")],
    2: [r"\bcovenants?\b", r"\bcompliance\b", r"not permitted to exceed", r"required to maintain",
        r"\binterest coverage ratio\b", r"\bleverage ratio\b", *_words("covenant_breach")],
    3: [r"\bfacilit(y|ies)\b", r"credit agreement", r"\bamend", r"\bterm loan\b", r"\brevolving credit\b",
        r"\bdebt note\b", *_words("waiver_or_amendment_for_relief")],
    4: [r"\bmaturit(y|ies)\b", r"\bmatures?\b", r"\bdue dates?\b", r"repay or refinance", r"\brefinanc"],
    5: [r"\bratings?\b", r"\brated\b", r"credit rating", r"\bagency\b", r"\boutlook\b"],
    6: [r"risk factors", r"\bdebt risk\b", r"refinancing risk", r"market risk", r"\brisks inherent\b"],
}


class _Blocks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.buf = []
        self.skip = 0
        self.tables = []
        self.start = None
        self.end = None

    def _mark(self):
        line = self.getpos()[0]
        if self.start is None:
            self.start = line
        self.end = line
        for table in self.tables:
            if not table.get("nested"):
                if table.get("line_start") is None:
                    table["line_start"] = line
                table["line_end"] = line

    def _emit(self, text: str, *, is_table: bool = False, rows: list | None = None,
              line_start: int | None = None, line_end: int | None = None):
        text = common.norm_space(text)
        if not text:
            return
        start = int(line_start or self.start or 1)
        self.out.append({
            "line_start": start,
            "line_end": int(line_end or self.end or start),
            "text": text,
            "is_table": is_table,
            "rows": rows or [],
        })

    def flush(self):
        text = common.norm_space("".join(self.buf))
        self.buf = []
        if text:
            self._emit(text, line_start=self.start, line_end=self.end)
        self.start = None
        self.end = None

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        style = (dict(attrs).get("style") or "").replace(" ", "").lower()
        if tag in ("script", "style", "ix:header") or (tag == "div" and "display:none" in style):
            self.skip += 1
            return
        if self.skip:
            return
        if tag == "table":
            if self.tables and self.tables[-1].get("cell") is not None:
                self.tables[-1]["nested"] = self.tables[-1].get("nested", 0) + 1
                return
            self.flush()
            self.tables.append({"rows": [], "row": None, "cell": None,
                                "line_start": None, "line_end": None})
        elif self.tables and not self.tables[-1].get("nested"):
            table = self.tables[-1]
            if tag == "tr":
                table["row"] = []
            elif tag in ("td", "th"):
                if table["row"] is None:
                    table["row"] = []
                table["cell"] = []
                try:
                    table["span"] = max(1, min(50, int(dict(attrs).get("colspan") or 1)))
                except ValueError:
                    table["span"] = 1
            elif tag in BLOCK and table["cell"] is not None:
                table["cell"].append(" ")
        elif tag in BLOCK:
            self.flush()

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("script", "style", "ix:header"):
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            if tag == "div":
                self.skip = max(0, self.skip - 1)
            return
        if not self.tables:
            if tag in BLOCK:
                self.flush()
            return
        table = self.tables[-1]
        if table.get("nested"):
            if tag == "table":
                table["nested"] -= 1
            elif tag in ("td", "th", "tr") and table["cell"] is not None:
                table["cell"].append(" ")
            return
        if tag in ("td", "th") and table["cell"] is not None:
            table["row"].append((common.norm_space("".join(table["cell"])), table.get("span", 1)))
            table["cell"] = None
        elif tag == "tr" and table["row"] is not None:
            if table["cell"] is not None:
                table["row"].append((common.norm_space("".join(table["cell"])), table.get("span", 1)))
                table["cell"] = None
            table["rows"].append(table["row"])
            table["row"] = None
        elif tag == "table":
            self.tables.pop()
            self.emit_table(table)

    def handle_data(self, data):
        if self.skip:
            return
        if self.tables and self.tables[-1]["cell"] is not None:
            self._mark()
            self.tables[-1]["cell"].append(data)
        elif self.tables and not self.tables[-1].get("nested"):
            return
        else:
            self._mark()
            self.buf.append(data)

    def emit_table(self, table: dict):
        placed = []
        for row in table["rows"]:
            at, cells = 0, []
            for cell in row:
                text, span = cell if isinstance(cell, tuple) else (cell, 1)
                if text and text not in ("$", "%", ")", "("):
                    cells.append(text)
                at += span
            if cells:
                placed.append(cells)
        line_start = int(table.get("line_start") or self.start or 1)
        line_end = int(table.get("line_end") or line_start)
        self.start = None
        self.end = None
        if not placed:
            return
        if max(len(cell) for row in placed for cell in row) > 1500:
            for row in placed:
                for cell in row:
                    self._emit(cell, line_start=line_start, line_end=line_end)
            return
        if len(placed) == 1:
            self._emit(" ".join(placed[0]), line_start=line_start, line_end=line_end)
            return
        text = "\n".join(["Table caption: (none)"] + ["Row: " + " | ".join(row) for row in placed])
        self._emit(text, is_table=True, rows=placed, line_start=line_start, line_end=line_end)

    def close(self):
        super().close()
        while self.tables:
            self.emit_table(self.tables.pop())
        self.flush()


def blocks(html: str) -> list[dict]:
    if isinstance(html, bytes):
        html = html.decode("utf-8", errors="replace")
    parser = _Blocks()
    parser.feed(html or "")
    parser.close()
    return parser.out


def _blocks_of(items) -> list[dict]:
    out = []
    for item in items or []:
        if isinstance(item, str):
            out.extend(blocks(item))
        elif isinstance(item, dict):
            if "html" in item:
                out.extend(blocks(item["html"]))
            elif "text" in item:
                start = int(item.get("line_start") or 1)
                out.append({
                    "line_start": start,
                    "line_end": int(item.get("line_end") or start),
                    "text": str(item.get("text") or ""),
                    "is_table": bool(item.get("is_table") or item.get("kind") == "table"),
                    "rows": item.get("rows") or [],
                })
    return out


def _compile(keywords: dict) -> dict:
    return {int(category): [re.compile(pattern, re.I | re.M) for pattern in patterns]
            for category, patterns in keywords.items()}


def _category(text: str, compiled: dict) -> int | None:
    for category in sorted(compiled):
        if any(rule.search(text) for rule in compiled[category]):
            return category
    return None


def _injected(text: str) -> bool:
    return any(rule.search(text) for rule in _INJECTION)


def _is_exhibit_table(block: dict) -> bool:
    return bool(block.get("is_table")) and bool(_EXHIBIT_TABLE.search(block.get("text") or ""))


def _stamp(meta: dict, filing: str) -> dict:
    part = meta.get(filing) if isinstance(meta.get(filing), dict) else {}
    return {
        "accn": str(part.get("accn", meta.get(f"{filing}_accn", meta.get("accn", "")))),
        "filed": str(part.get("filed", meta.get(f"{filing}_filed", meta.get("filed", "")))),
        "form": str(part.get("form", meta.get(f"{filing}_form", meta.get("form", "10-K")))),
    }


def _render_rows(rows: list) -> str:
    lines = ["Table caption: (none)"]
    for row in rows:
        lines.append("Row: " + " | ".join(str(cell) for cell in row))
    return "\n".join(lines)


def _omitted(block: dict, kept: int) -> tuple[int, int]:
    start = int(block.get("line_start") or 1)
    end = int(block.get("line_end") or start)
    total = len(block.get("text") or "")
    if total == 0 or end <= start:
        return start, end
    ratio = min(1.0, kept / total)
    return start + int((end - start) * ratio), end



MD_LINE_WIDTH = 1000


def _wrap_md_text(text: str, width: int = MD_LINE_WIDTH) -> str:
    """Wrap long prose lines at whitespace boundaries so grep/ripgrep JSON records stay small."""
    out = []
    for raw_line in text.splitlines():
        if len(raw_line) <= width:
            out.append(raw_line)
            continue
        marker_idx = raw_line.rfind("[TRUNCATED:")
        tail = ""
        body = raw_line
        if marker_idx != -1:
            tail = raw_line[marker_idx:]
            body = raw_line[:marker_idx]
        words = body.split(" ")
        cur = []
        cur_len = 0
        wrapped = []
        for w in words:
            add = len(w) + (1 if cur else 0)
            if cur and cur_len + add > width and cur_len >= width // 2:
                wrapped.append(" ".join(cur))
                cur = [w]
                cur_len = len(w)
            else:
                cur.append(w)
                cur_len += add
        if cur:
            wrapped.append(" ".join(cur))
        if tail:
            if wrapped:
                wrapped[-1] = wrapped[-1] + tail
            else:
                wrapped.append(tail)
        out.extend(wrapped)
    return "\n".join(out)


def cut(latest: list, prior: list | None, meta: dict | None = None, *,
        keywords: dict | None = None, total_cap: int = TOTAL_CAP,
        passage_cap: int = PASSAGE_CAP, max_rows: int = TABLE_ROW_CAP) -> dict:
    meta = meta or {}
    compiled = _compile(keywords if keywords is not None else CATEGORY_KEYWORDS)
    result = {"passages": [], "set_aside": [], "cut": []}
    prepared = []
    seen = set()

    for filing, items in (("latest", latest or []), ("prior", prior or [])):
        stamp = _stamp(meta, filing)
        for block in _blocks_of(items):
            text = block["text"]
            if not text:
                continue
            if _injected(text):
                result["set_aside"].append({
                    "line_start": block["line_start"],
                    "line_end": block["line_end"],
                    "text": text,
                    "reason": "injection",
                })
                continue
            category = _category(text, compiled)
            if category is None or filing == "prior" and category != 2:
                continue
            dedup_key = (filing, common.norm_space(text))
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            rows = block.get("rows") or []
            truncated_text = text
            omitted = None
            if _is_exhibit_table(block):
                truncated_text = "[OMITTED: exhibit index table]"
            elif block.get("is_table") and len(rows) > max_rows:
                rows = rows[:max_rows]
                truncated_text = _render_rows(rows)
                omitted = (block["line_start"], block["line_end"])
            prepared.append({
                "order": len(prepared),
                "filing": filing,
                "category": category,
                "line_start": block["line_start"],
                "line_end": block["line_end"],
                "text": truncated_text,
                "omitted": omitted,
                "block": block,
                **stamp,
            })

    prepared.sort(key=lambda item: (item["category"], item["order"]))
    md = ""
    for index, item in enumerate(prepared):
        pid = f"P{index + 1}"
        header = (f"{pid} | {item['filing']} | 10-K {item['accn']} filed {item['filed']} "
                  f"| lines {item['line_start']}-{item['line_end']}")
        room = passage_cap - len(header) - 2
        text = item["text"]
        omitted = item["omitted"]
        if omitted is None and len(text) > room:
            omitted = _omitted(item["block"], min(len(text), max(0, room)))
        if omitted is not None:
            marker = f"[TRUNCATED: omitted lines {omitted[0]}-{omitted[1]}]"
            inner = max(0, room - len(marker))
            text = text[:inner].rstrip() + marker
        part = header + "\n" + _wrap_md_text(text) + "\n"
        if len(md) + len(part) > total_cap:
            break
        md += part
        result["passages"].append({
            "id": pid,
            "filing": item["filing"],
            "form": item["form"],
            "accn": item["accn"],
            "filed": item["filed"],
            "line_start": item["line_start"],
            "line_end": item["line_end"],
            "category": item["category"],
            "text": text,
        })
        if omitted:
            result["cut"].append({
                "id": pid,
                "omitted_start": omitted[0],
                "omitted_end": omitted[1],
            })
    return {"md": md, "json": result}
