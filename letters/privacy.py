"""Redact personal identifiers (national / registration codes) from stored table rows.

Codal filings print board members' and signatories' national codes in some tables.
Those codes are never needed for financial analysis, so they are removed at parse
time (and scrubbed from older rows by the scrub_personal_data command) instead of
relying only on the API withholding whole tables.
"""
import re

from .excel_html import squash

REDACTED = "•••"

_ID_HINTS = tuple(squash(h) for h in ("کد ملی", "شماره ثبت", "شمارۀ ثبت", "شناسه ملی"))
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
# A bare 10-11 digit number, optionally split by spaces/dashes. Money in Codal
# files always carries thousands separators, so a bare long number is an ID.
_BARE_ID = re.compile(r"^\d(?:[ -]?\d){9,10}$")


def _is_id_cell(cell) -> bool:
    if not cell:
        return False
    return bool(_BARE_ID.match(str(cell).strip().translate(_DIGITS)))


def _id_columns(rows) -> set:
    """Column indexes whose header (in the first 3 rows) names an ID code."""
    cols = set()
    for row in rows[:3]:
        for j, cell in enumerate(row):
            key = squash(cell or "")
            if any(h in key for h in _ID_HINTS):
                cols.add(j)
    return cols


def redact_rows(rows):
    """Return (rows, n_redacted) with ID cells replaced by REDACTED.

    A cell is redacted when it is a bare 10-11 digit number anywhere, or when it
    sits under an ID header column and holds a digit string of 8+ digits.
    """
    cols = _id_columns(rows)
    out, n = [], 0
    for i, row in enumerate(rows):
        new_row = []
        for j, cell in enumerate(row):
            digits = str(cell or "").strip().translate(_DIGITS).replace(" ", "").replace("-", "")
            if _is_id_cell(cell) or (i >= 1 and j in cols and digits.isdigit() and len(digits) >= 8):
                new_row.append(REDACTED)
                n += 1
            else:
                new_row.append(cell)
        out.append(new_row)
    return out, n
