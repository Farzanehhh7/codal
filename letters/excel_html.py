"""Parse the files Codal serves as 'Excel': they are HTML ('Excel Workbook Frameset'), not .xlsx.

Pure functions, no Django imports. Entry point: parse_html_excel(text).
"""
import re
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser

from .parsing import norm

_ZERO_WIDTH = "\u200c\u200b\u200d\u00ad\ufeff"
_SQUASH = re.compile(rf"[\s{_ZERO_WIDTH}]+")
_NUM_STRIP = re.compile(r"[,\u066c\s%]")
_BIDI = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069]")  # invisible direction marks
_MAX_ABS = Decimal(10) ** 24
AUDIT_MARKERS = {"حسابرسیشده", "حسابرسینشده"}


def clean_text(s) -> str:
    """Normalise digits/letters, drop soft hyphens, collapse whitespace (keeps ZWNJ)."""
    s = _BIDI.sub("", norm(s)).replace("ى", "ی").replace("\u00ad", "").replace("\ufeff", "")
    return re.sub(r"\s+", " ", s).strip()


def squash(s) -> str:
    """Matching key: cleaned text without any whitespace or zero-width characters."""
    return _SQUASH.sub("", clean_text(s))


def parse_number(s):
    """'(۲۱,۰۶۵,۶۱۲)' -> Decimal('-21065612'); '--' / '' -> None."""
    t = clean_text(s).replace("٫", ".").replace("\u2212", "-")
    t = _NUM_STRIP.sub("", t)
    if t in ("", "-", "--", "---"):
        return None
    neg = False
    if t.startswith("(") and t.endswith(")"):
        neg, t = True, t[1:-1]
    if t.startswith("-"):
        neg, t = True, t[1:]
    try:
        d = Decimal(t)
    except InvalidOperation:
        return None
    # Decimal happily parses 'Infinity', '-Infinity', 'NaN' (seen in real files for x/0 percentages)
    if not d.is_finite() or abs(d) >= _MAX_ABS:
        return None
    return -d if neg else d


def _attr_int(value, default=1, cap=50):
    """colspan / rowspan attribute -> int in 1..cap (bad, missing or 0 -> default)."""
    try:
        return min(cap, max(1, int(value or default)))
    except (TypeError, ValueError):
        return default


class _TableCollector(HTMLParser):
    HEADINGS = {"h1", "h2", "h3", "h4", "h5"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.stack = [], []
        self.heading, self._in_heading, self._hbuf = "", False, []
        self._skip = 0  # >0 while inside <style>/<script>

    def _fill(self, t):
        """Append empty cells for columns still covered by a rowspan cell of an earlier row."""
        row, occ = t["row"], t["occ"]
        while len(row) in occ:
            col = len(row)
            row.append("")
            occ[col] -= 1
            if occ[col] <= 0:
                del occ[col]

    def _close_cell(self):
        if not self.stack:
            return
        t = self.stack[-1]
        if t["cell"] is not None:
            text = clean_text("".join(t["cell"]))
            if t["row"] is not None:
                self._fill(t)
                pos = len(t["row"])
                t["row"].extend([text] + [""] * (t["span"] - 1))
                if t["rspan"] > 1:
                    for col in range(pos, pos + t["span"]):
                        t["occ"][col] = t["rspan"] - 1
            t["cell"] = None

    def _close_row(self):
        if not self.stack:
            return
        self._close_cell()
        t = self.stack[-1]
        if t["row"] is not None:
            self._fill(t)
            t["rows"].append(t["row"])
            t["row"] = None

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script"):
            self._skip += 1
            return
        if tag in self.HEADINGS:
            self._in_heading, self._hbuf = True, []
        elif tag == "table":
            t = {"heading": self.heading, "rows": [], "row": None, "cell": None, "span": 1, "rspan": 1, "occ": {}}
            self.heading = ""  # a heading belongs to the next table only
            self.tables.append(t)
            self.stack.append(t)
        elif tag == "tr" and self.stack:
            self._close_row()
            self.stack[-1]["row"] = []
        elif tag in ("td", "th") and self.stack:
            self._close_cell()
            t = self.stack[-1]
            if t["row"] is None:
                t["row"] = []
            a = dict(attrs)
            t["span"], t["rspan"], t["cell"] = _attr_int(a.get("colspan")), _attr_int(a.get("rowspan")), []
        elif tag == "br" and self.stack and self.stack[-1]["cell"] is not None:
            self.stack[-1]["cell"].append(" ")

    def handle_endtag(self, tag):
        if tag in ("style", "script"):
            self._skip = max(0, self._skip - 1)
            return
        if tag in self.HEADINGS:
            if self._in_heading:
                self.heading = clean_text("".join(self._hbuf))
                self._in_heading = False
        elif tag in ("td", "th"):
            self._close_cell()
        elif tag == "tr":
            self._close_row()
        elif tag == "table" and self.stack:
            self._close_row()
            self.stack.pop()

    def handle_data(self, data):
        if self._skip:
            return
        if self.stack and self.stack[-1]["cell"] is not None:
            self.stack[-1]["cell"].append(data)
        elif self._in_heading:
            self._hbuf.append(data)


def classify(heading: str, rows: list) -> str:
    h = squash(heading)
    if "سودوزیان" in h and "جامع" in h:
        return "comprehensive"
    if "سودوزیان" in h:
        return "income"
    if "ترازنامه" in h or "وضعیتمالی" in h:
        return "balance"
    if "خالصدارایی" in h and "گردش" not in h:
        return "balance"   # funds: «صورت خالص دارایی‌ها» is their balance sheet (verified آسام, 2026-12-30)
    if "جریان" in h and "نقد" in h:   # «جریان‌های نقدی» and «جریان وجوه نقد»
        return "cashflow"
    if "تغییراتدرحقوق" in h:
        return "equity"

    first_keys = [squash(c) for c in rows[0]] if rows else []
    if any("نامعضوحقیقی" in k for k in first_keys):
        return "board"
    if "نمادشرکت" in first_keys and "نامشرکت" in first_keys:
        return "subsidiaries"
    if "نوعگروهیامحصول" in first_keys:
        return "sales_stats"

    labels = [squash(r[0]) for r in rows if r and r[0]]
    header = next((r for r in rows if r and squash(r[0]) == "شرح"), [])
    header_keys = [squash(c) for c in header]
    if any(l.startswith("سایراقلامسودوزیانجامع") for l in labels):
        return "comprehensive"
    if any(l.startswith("داراییهایغیرجاری") for l in labels):
        return "balance"
    if any(l.startswith("جریانهاینقدیحاصلازفعالیت") for l in labels):
        return "cashflow"
    if "صرفسهام" in header_keys and "سرمایه" in header_keys:
        return "equity"
    if any(l.startswith("درآمدهایعملیاتی") for l in labels) or any(
        l.startswith(("سود(زیان)خالص", "سودهرسهم")) for l in labels
    ):
        return "income"
    # explanation tables hold one text per row (often stretched over all columns with colspan)
    if rows and max(sum(1 for c in r if c) for r in rows) <= 1:
        return "explanation"
    return "other"


def _pct(cell):
    d = parse_number(cell)
    return d if d is not None and abs(d) < Decimal(10) ** 11 else None  # fits DecimalField(16, 4)


_AUDIT_STATUS = {"حسابرسیشده": "audited", "حسابرسینشده": "unaudited"}


def extract_audit(rows: list) -> list:
    """Per value column audit status, from the row under the header (e.g. ['unaudited','audited','audited']).

    Codal prints «حسابرسی شده/نشده» under each column; the letter title can disagree with it.
    """
    hi = next((i for i, r in enumerate(rows) if r and squash(r[0]) == "شرح"), None)
    if hi is None:
        return []
    for r in rows[hi + 1: hi + 4]:
        cells = [c for c in r if c]
        if cells and all(squash(c) in _AUDIT_STATUS for c in cells):
            return [_AUDIT_STATUS[squash(c)] for c in cells]
    return []


def _two_sided_lines(rows: list) -> list[dict]:
    """Insurers print the balance sheet two-sided (verified on البرز, 2026-12-30):
    assets in columns 0-3 and liabilities/equity in columns 4-7 of the same rows,
    each side label + current + comparative + % change, with no 'شرح' header."""
    hi = next(
        (i for i, r in enumerate(rows)
         if len(r) >= 8 and r[0] and r[4]
         and squash(r[3]).startswith("درصدتغییر") and squash(r[7]).startswith("درصدتغییر")),
        None,
    )
    if hi is None:
        return []
    lines, sections = [], ["", ""]
    for r in rows[hi + 1:]:
        cells = list(r) + [""] * (8 - len(r))
        for side, off in enumerate((0, 4)):
            label = cells[off]
            if not label:
                continue
            if not any(cells[off + 1:off + 4]):   # label only -> section heading
                sections[side] = label
                continue
            lines.append(
                {
                    "order": len(lines),
                    "section": sections[side],
                    "label": label,
                    "label_key": squash(label),
                    "v1": parse_number(cells[off + 1]),
                    "v2": parse_number(cells[off + 2]),
                    "v3": None,
                    "pct_change": _pct(cells[off + 3]),
                }
            )
    return lines


def extract_lines(rows: list) -> list[dict]:
    """Rows after the 'شرح' header -> lines with up to 3 value columns + % change."""
    hi = next((i for i, r in enumerate(rows) if r and squash(r[0]) == "شرح"), None)
    if hi is None:
        return _two_sided_lines(rows)
    header = rows[hi]
    pct_idx = next((j for j, c in enumerate(header) if squash(c).startswith("درصدتغییر")), None)
    value_idx = [j for j in range(1, len(header)) if j != pct_idx]

    lines, section = [], ""
    for r in rows[hi + 1:]:
        cells = list(r) + [""] * (len(header) - len(r))
        label = cells[0]
        nonempty = [c for c in cells if c]
        if not nonempty:
            continue
        if all(squash(c) in AUDIT_MARKERS for c in nonempty):
            continue
        if not any(cells[1:]):          # label only -> section heading
            section = label
            continue
        if not label:
            continue
        vals = [parse_number(cells[j]) for j in value_idx][:3]
        vals += [None] * (3 - len(vals))
        lines.append(
            {
                "order": len(lines),
                "section": section,
                "label": label,
                "label_key": squash(label),
                "v1": vals[0], "v2": vals[1], "v3": vals[2],
                "pct_change": _pct(cells[pct_idx]) if pct_idx is not None else None,
            }
        )
    return lines


TYPED_KINDS = {"income", "comprehensive", "balance", "cashflow"}

_UNIT_RE = re.compile(r"مبالغ(?:\s+\S+){0,6}?\s+به\s+(میلیارد|میلیون|هزار)?\s*(ریال|تومان)")
_SCALE = {None: 1, "هزار": 10**3, "میلیون": 10**6, "میلیارد": 10**9}


def detect_unit(text: str):
    """Find the document-wide note «کلیه مبالغ درج شده به میلیون ریال می باشد».

    Returns (unit_text, rials_per_unit) or ("", None) when no note is found.
    """
    t = re.sub(r"<(style|script).*?</\1>", " ", text, flags=re.S | re.I)
    t = clean_text(re.sub(r"<[^>]+>", " ", t))
    m = _UNIT_RE.search(t)
    if not m:
        return "", None
    scale, currency = m.group(1), m.group(2)
    rials = _SCALE[scale] * (10 if currency == "تومان" else 1)
    return " ".join(x for x in (scale, currency) if x), rials


def parse_html_excel(text: str) -> list[dict]:
    p = _TableCollector()
    p.feed(text)
    out = []
    for t in p.tables:
        rows = [r for r in t["rows"] if any(r)]
        if not rows:
            continue
        kind = classify(t["heading"], rows)
        header = next((r for r in rows if r and squash(r[0]) == "شرح"), [])
        out.append(
            {
                "order": len(out),
                "heading": t["heading"],
                "kind": kind,
                "is_consolidated": "تلفیقی" in squash(t["heading"]),
                "headers": header,
                "rows": rows,
                "audit": extract_audit(rows) if kind in TYPED_KINDS else [],
                "lines": extract_lines(rows) if kind in TYPED_KINDS else [],
            }
        )
    # a header-only table (e.g. board members header) followed by its unlabeled body table
    for prev, cur in zip(out, out[1:]):
        if cur["kind"] == "other" and prev["kind"] in ("board", "subsidiaries", "sales_stats") and len(prev["rows"]) == 1:
            cur["kind"] = prev["kind"]
    return out
