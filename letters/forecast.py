"""Pull the forecast out of the «گزارش تفسیری» tables (stored as kind='other'). Pure functions.

Looks for a table whose header row («شرح», then one column per period) has exactly one forecast column
(«برآورد دوره N ماهه منتهی به YYYY/MM/DD») and at least one actual column, and reads the rows «مبلغ فروش»
and «مبلغ بهای تمام شده» from it.

Two shapes occur in real files:
  * annual letter:   forecast column is a full year (N = 12);
  * interim letter:  forecast column covers only the REST of the fiscal year (N < 12), and the table also has
    an interim actual column (year-to-date). Every actual column is headed «سال مالی <date>», so a column is a
    completed fiscal year only if its date falls in the same month as the forecast's fiscal-year end.
"""
import re

from .excel_html import parse_number, squash

_DATE = re.compile(r"(\d{4}/\d{2}/\d{2})")
_MONTHS = re.compile(r"(\d+)ماهه")
_LABELS = {squash("مبلغ فروش"): "sales", squash("مبلغ بهای تمام شده"): "cogs"}


def extract_forecast(rows: list):
    """-> dict or None. Amounts are in the letter's unit; cost of sales keeps the file's sign (negative).

    period_end, months   the forecast column's end date and length in months (None if not printed)
    sales, cogs          the forecast column as printed (the rest of the year when months < 12)
    full_year_sales      12-month forecast: the column itself, or year-to-date actual + rest-of-year forecast
    last_full_year_*     the latest completed fiscal year in the table (growth base)
    """
    hi = next((i for i, r in enumerate(rows) if r and squash(r[0]) == "شرح"), None)
    if hi is None:
        return None
    cols = []  # (column index, date, is_forecast, squashed header)
    for j, cell in enumerate(rows[hi][1:], start=1):
        m = _DATE.search(cell or "")
        if m:
            key = squash(cell)
            cols.append((j, m.group(1), key.startswith("برآورد"), key))
    fc_cols = [c for c in cols if c[2]]
    act_cols = [c for c in cols if not c[2]]
    if len(fc_cols) != 1 or not act_cols:
        return None

    found = {}
    for r in rows[hi + 1:]:
        key = _LABELS.get(squash(r[0])) if r else None
        if key and key not in found:
            found[key] = {d: (parse_number(r[j]) if j < len(r) else None) for j, d, _, _ in cols}
    if "sales" not in found:
        return None

    fdate = fc_cols[0][1]
    sales = found["sales"].get(fdate)
    if sales is None:
        return None
    m = _MONTHS.search(fc_cols[0][3])
    months = int(m.group(1)) if m else None

    fmonth = fdate[5:7]
    before = sorted((d, found["sales"][d]) for _, d, _, _ in act_cols if d < fdate and found["sales"].get(d) is not None)
    full_years = [x for x in before if x[0][5:7] == fmonth]
    interim = [x for x in before if x[0][5:7] != fmonth]
    last_full = full_years[-1] if full_years else (None, None)

    if months == 12:
        full_year_sales = sales
    elif months and months < 12 and interim:
        full_year_sales = interim[-1][1] + sales      # year-to-date actual + forecast for the rest of the year
    else:
        full_year_sales = None
    return {
        "period_end": fdate,
        "months": months,
        "sales": sales,
        "cogs": found.get("cogs", {}).get(fdate),
        "full_year_sales": full_year_sales,
        "last_full_year_period_end": last_full[0],
        "last_full_year_sales": last_full[1],
    }
