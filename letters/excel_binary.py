"""Parse real Excel workbooks Codal sometimes serves instead of HTML-Excel.

Two binary flavours are seen in the wild:

* legacy OLE2/BIFF ``.xls`` (signature ``D0CF11E0``), read with xlrd;
* OOXML ``.xlsx`` (a ZIP, signature ``PK``), read with openpyxl.

The output is exactly the table structure :func:`letters.excel_html.parse_html_excel`
returns -- a list of dicts with order/heading/kind/is_consolidated/headers/rows/
audit/lines -- so the rest of the pipeline (lines, snapshots, metrics and the
personal-data redaction in services) works unchanged.

Pure functions, no Django imports. Entry point: parse_excel_bytes(raw).
"""
import io
import re
from datetime import date, datetime
from decimal import Decimal

from .excel_html import (
    TYPED_KINDS,
    classify,
    clean_text,
    extract_audit,
    extract_lines,
    parse_number,
    squash,
)

OLE2_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ZIP_SIGNATURE = b"PK\x03\x04"

_GENERIC_SHEET = re.compile(r"^(sheet|worksheet)\s*\d*$", re.I)
_HEADING_MARKERS = (
    "سودوزیان",
    "ترازنامه",
    "وضعیتمالی",
    "جریانهاینقدی",
    "جریانوجوهنقد",
    "تغییراتدرحقوق",
    "خالصدارایی",
)


def is_ole2(raw: bytes) -> bool:
    return raw[: len(OLE2_SIGNATURE)] == OLE2_SIGNATURE


def is_zip(raw: bytes) -> bool:
    return raw[:2] == b"PK"


def _number_text(value, number_format="") -> str:
    """Excel numeric cell -> the string the HTML parser would have seen.

    A cell formatted as a percentage stores a fraction (0.25 for 25%); the
    HTML files print percentage points (25), and pct_change is stored in
    points, so scale those back up.
    """
    d = Decimal(str(value))
    if "%" in (number_format or ""):
        d *= 100
    if d == d.to_integral_value() and abs(d) < Decimal(10) ** 15:
        return str(int(d))
    return format(d.normalize(), "f")


def _cell_text(value, number_format="") -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return clean_text(str(value))
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y/%m/%d")
    if isinstance(value, (int, float, Decimal)):
        return _number_text(value, number_format)
    return clean_text(value)


def _trim(rows: list) -> list:
    """Drop blank edge rows/columns and pad every row to the same width."""
    rows = [list(r) for r in rows]
    while rows and not any(rows[0]):
        rows.pop(0)
    while rows and not any(rows[-1]):
        rows.pop()
    if not rows:
        return []
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    while width and not any(r[0] for r in rows):
        rows = [r[1:] for r in rows]
        width -= 1
    while width and not any(r[-1] for r in rows):
        rows = [r[:-1] for r in rows]
        width -= 1
    return rows


def _is_reversed(rows: list) -> bool:
    """True when the sheet is stored physically right-to-left.

    Codal's real .xls exports sometimes store the visual RTL layout in the
    cells themselves: the label column is last and value columns run
    percent/comparative/current towards it. Reversing such a row restores
    the label/current/comparative/percent order the HTML parser expects --
    including the two-sided balance sheet, whose two halves swap back into
    assets-then-liabilities order.

    A workbook that merely displays right-to-left but stores logical column
    order must not be reversed, so this needs positive evidence: a «شرح»
    header in the last column, the two-sided percent headers in columns
    0 and 4, or a strong pattern of text labels in the last column with
    numbers before them.
    """
    for r in rows:
        keys = [squash(c) for c in r]
        nonempty = [k for k in keys if k]
        if not nonempty:
            continue
        if nonempty[-1] == "شرح" and nonempty[0] != "شرح":
            return True
        if (
            len(r) >= 8
            and keys[0].startswith("درصدتغییر")
            and keys[4].startswith("درصدتغییر")
            and r[3]
            and r[7]
            and parse_number(r[3]) is None
            and parse_number(r[7]) is None
        ):
            return True

    labelled = numeric_first = 0
    for r in rows:
        if len(r) < 2 or not r[-1] or parse_number(r[-1]) is not None:
            continue
        if any(parse_number(c) is not None for c in r[:-1]):
            labelled += 1
            if not r[0] or parse_number(r[0]) is not None:
                numeric_first += 1
    return labelled >= 3 and numeric_first >= labelled * 0.7


def _is_title_row(row: list) -> bool:
    """A statement-title row, e.g. «صورت سود وزیان» on its own row.

    The real balance-sheet header also contains «ترازنامه» in its first
    cell, alongside dates and «شرح»; that is a header, not a title, so a
    title row must not carry a «شرح» cell or several filled cells.
    """
    cells = [c for c in row if c]
    if not cells or len(cells) > 2:
        return False
    if any(squash(c) == "شرح" for c in cells):
        return False
    key = squash(" ".join(cells))
    return any(marker in key for marker in _HEADING_MARKERS)


def _is_header_row(row: list) -> bool:
    """«شرح» anywhere in the row, or the real two-sided balance header.

    Verified on نامه 1654692: the balance header is
    ['ترازنامه', '1404/06/31', '1403/12/30', 'درصد تغییر', 'شرح',
     'در تاریخ', '1404/06/31', 'در تاریخ']
    -- «شرح» sits in column 4, not column 0.
    """
    return any(squash(c) == "شرح" for c in row if c)


def _heading_of(rows: list, sheet_name: str) -> str:
    """Statement title from the rows above the header, else the sheet name."""
    for r in rows:
        cells = [c for c in r if c]
        if not cells:
            continue
        if _is_title_row(r):
            return next(c for c in cells if any(m in squash(c) for m in _HEADING_MARKERS))
        if _is_header_row(r):
            # Balance header carries its title in the first cell.
            if cells and any(m in squash(cells[0]) for m in _HEADING_MARKERS):
                return cells[0]
            break
        joined = " ".join(cells)
        if any(marker in squash(joined) for marker in _HEADING_MARKERS):
            return joined
    name = clean_text(sheet_name)
    return "" if _GENERIC_SHEET.match(name) else name


def _split_blocks(rows: list) -> list:
    """Split a sheet holding several statements into one block per statement.

    A new block starts at a statement-title row only when the current block
    already has a «شرح» header, so title/unit rows above the first statement
    stay with it.
    """
    blocks, current, seen_header, seen_title = [], [], False, False
    for r in rows:
        # A new statement starts a new block when the current block is
        # already a statement: it either showed a «شرح» header or began
        # with a statement title. The real income block (نامه 1654692)
        # has no «شرح» row at all -- its header is a row of dates -- so
        # requiring «شرح» merged cashflow into income. Preamble rows
        # before the first statement have neither, so they stay attached.
        if _is_title_row(r) and (seen_header or seen_title) and current:
            blocks.append(current)
            current, seen_header, seen_title = [], False, False
        current.append(r)
        if _is_header_row(r):
            seen_header = True
        if _is_title_row(r):
            seen_title = True
    if current:
        blocks.append(current)
    return blocks


def _real_two_sided_lines(rows: list) -> list:
    """Two-sided balance sheet as stored in the real .xls (نامه 1654692).

    Header: ['ترازنامه', current-date, comparative-date, 'درصد تغییر',
             'شرح', 'در تاریخ', current-date, 'در تاریخ']
    Data:   [label, current, comparative, pct,
             label, current, comparative, pct]
    The right half's header cells are merged-date labels, not
    'درصد تغییر', so the HTML two-sided detector cannot see it; the data
    columns are nevertheless label/current/comparative/percent per side.
    """
    hi = next(
        (i for i, r in enumerate(rows)
         if len(r) >= 8 and squash(r[3]).startswith("درصدتغییر")
         and squash(r[4]) == "شرح"),
        None,
    )
    if hi is None:
        return []
    lines, sections = [], ["", ""]
    for r in rows[hi + 1:]:
        cells = list(r) + [""] * (8 - len(r))
        for side, off in enumerate((0, 4)):
            label = cells[off]
            if not label or parse_number(label) is not None:
                continue
            if not any(cells[off + 1:off + 4]):
                sections[side] = label
                continue
            pct = parse_number(cells[off + 3])
            lines.append(
                {
                    "order": len(lines),
                    "section": sections[side],
                    "label": label,
                    "label_key": squash(label),
                    "v1": parse_number(cells[off + 1]),
                    "v2": parse_number(cells[off + 2]),
                    "v3": None,
                    "pct_change": pct if pct is not None and abs(pct) < Decimal(10) ** 11 else None,
                }
            )
    return lines


def _extract_lines(rows: list) -> list:
    lines = extract_lines(rows) or _real_two_sided_lines(rows)
    if lines:
        return lines
    # Real income block has no «شرح» header row, only a row of dates.
    # Synthesize the canonical header before the first data row (text
    # label plus numeric values) so the shared extractor can run.
    for i, r in enumerate(rows):
        if not r or not r[0] or parse_number(r[0]) is not None:
            continue
        if _is_title_row(r):
            continue
        numeric = sum(1 for c in r[1:] if c and (parse_number(c) is not None or c == "--"))
        if numeric >= 2:
            return extract_lines([["شرح", "", "", "درصد تغییر"]] + rows[i:])
    return []


def _normalize_wide_block(rows: list) -> list:
    """Compact a wide, sparse, physically RTL block (real .xls layout).

    Verified on نامه 1654692: the sheet is 31 columns wide, merged/empty
    cells separate every value, and labels sit on the right. Removing
    globally-empty columns is not enough -- header and data anchors differ
    by a column or two (merged cells), so fixed indices never line up.
    What does line up is the order of the non-empty cells: reversing each
    row's non-empty cells restores label/current/comparative/percent,
    including both halves of the two-sided balance sheet.

    Known limitation: a row with a genuinely blank value compacts one
    cell short, so later values shift one position. Section rows (two
    text labels, no values) are padded back to the two label columns.
    """
    out = []
    for r in rows:
        cells = [c for c in r if c]
        out.append(list(reversed(cells)))
    two_sided = any(
        len(r) >= 5 and squash(r[3]).startswith("درصدتغییر") and squash(r[4]) == "شرح"
        for r in out
    )
    fixed = []
    for r in out:
        if two_sided and len(r) == 2 and all(parse_number(c) is None for c in r):
            r = [r[0], "", "", "", r[1], "", "", ""]
        elif r and squash(r[0]) == "شرح":
            # Header compacted to e.g. ['شرح', 'درصد تغییر']; put the
            # percent header where the data percent column lands (index 3).
            pct = next((c for c in r[1:] if squash(c).startswith("درصدتغییر")), None)
            if pct is not None and len(r) < 4:
                r = [r[0], "", "", pct]
        fixed.append(r)
    return fixed


def _tables_from_sheets(sheets: list) -> list:
    """[(sheet_name, rows-of-strings)] -> parse_html_excel-shaped tables."""
    out = []
    for sheet_name, raw_rows in sheets:
        rows = _trim(raw_rows)
        if not rows:
            continue
        wide = max(len(r) for r in rows) > 12
        if not wide and _is_reversed(rows):
            rows = _trim([list(reversed(r)) for r in rows])
        for block in _split_blocks(rows):
            if wide:
                block = _normalize_wide_block(block)
            block = _trim(block)
            if not block:
                continue
            # A lone title/unit line is not a report; never fake success on it.
            if not any(sum(1 for c in r if c) >= 2 for r in block) and len(block) < 2:
                continue
            heading = _heading_of(block, sheet_name)
            kind = classify(heading, block)
            header = next((r for r in block if _is_header_row(r)), [])
            out.append(
                {
                    "order": len(out),
                    "heading": heading,
                    "kind": kind,
                    "is_consolidated": "تلفیقی" in squash(heading),
                    "headers": header,
                    "rows": block,
                    "audit": extract_audit(block) if kind in TYPED_KINDS else [],
                    "lines": _extract_lines(block) if kind in TYPED_KINDS else [],
                }
            )
    # Same follow-up rule as parse_html_excel: a header-only table (e.g. board
    # members) labels the unlabeled body table after it.
    for prev, cur in zip(out, out[1:]):
        if cur["kind"] == "other" and prev["kind"] in ("board", "subsidiaries", "sales_stats") and len(prev["rows"]) == 1:
            cur["kind"] = prev["kind"]
    return out


def _xls_sheets(raw: bytes) -> list:
    import xlrd  # local import: only needed for legacy .xls files

    try:
        book = xlrd.open_workbook(file_contents=raw, formatting_info=True)
    except Exception:
        # Formatting info is only used for percentage cells; some files have
        # broken format tables but perfectly readable values.
        book = xlrd.open_workbook(file_contents=raw, formatting_info=False)

    def number_format(cell):
        try:
            fmt = book.format_map.get(book.xf_list[cell.xf_index].format_key)
            return fmt.format_str if fmt else ""
        except Exception:
            return ""

    sheets = []
    for sheet in book.sheets():
        if getattr(sheet, "visibility", 0):  # hidden / very hidden
            continue
        rows = []
        for r in range(sheet.nrows):
            row = []
            for c in range(sheet.ncols):
                cell = sheet.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        value = xlrd.xldate_as_datetime(cell.value, book.datemode)
                    except Exception:
                        value = cell.value
                    row.append(_cell_text(value))
                elif cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
                    row.append("")
                else:
                    row.append(_cell_text(cell.value, number_format(cell)))
            rows.append(row)
        sheets.append((sheet.name, rows))
    return sheets


def _xlsx_sheets(raw: bytes) -> list:
    from openpyxl import load_workbook  # already a project dependency

    book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        sheets = []
        for sheet in book.worksheets:
            if sheet.sheet_state != "visible":
                continue
            rows = [
                [_cell_text(cell.value, cell.number_format) for cell in row]
                for row in sheet.iter_rows()
            ]
            sheets.append((sheet.title, rows))
        return sheets
    finally:
        book.close()


def parse_excel_bytes(raw: bytes) -> list:
    """Parse a real .xls/.xlsx workbook into parse_html_excel-shaped tables.

    Raises ValueError for bytes that are neither, or a corrupt workbook.
    Returns [] when the workbook holds no usable table.
    """
    if is_ole2(raw):
        sheets = _xls_sheets(raw)
    elif is_zip(raw):
        sheets = _xlsx_sheets(raw)
    else:
        raise ValueError("not a real Excel workbook (no OLE2/ZIP signature)")
    return _tables_from_sheets(sheets)


def tables_text(tables: list) -> str:
    """All cell text of parsed tables, for unit detection (detect_unit)."""
    parts = []
    for t in tables:
        if t.get("heading"):
            parts.append(t["heading"])
        for r in t.get("rows", []):
            parts.extend(c for c in r if c)
    return " ".join(parts)
