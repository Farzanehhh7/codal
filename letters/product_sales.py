"""Structured reading of the interpretive report's «درآمدهای عملیاتی و بهای تمام شده» table (sales by product).

Pure functions. The table has two header rows (needs the rowspan-aware parser, so that the label columns line up):

    نوع کالا | واحد | ظرفیت عملی | مبانی ... | <period A> (2-6 cols) | <period B> ... | برآورد <period F> (4 cols)
             |      |            |           | تعداد فروش | مبلغ فروش | ...

followed by sections («فروش داخلی:», «فروش صادراتی:», «درآمد ارائه خدمات:»), product rows, «جمع ...» rows
and a final «جمع». Column groups are read from the headers, not from fixed positions.
"""
import re

from .excel_html import parse_number, squash

_DATE = re.compile(r"(\d{4}/\d{2}/\d{2})")
_MONTHS = re.compile(r"(\d+)ماهه")
_TITLES = {squash("نوع کالا"), squash("نوع گروه یا محصول")}
_FIELDS = {
    squash("تعداد تولید"): "quantity_produced",
    squash("تعداد فروش"): "quantity_sold",
    squash("نرخ فروش"): "rate",
    squash("مبلغ فروش"): "sales",
    squash("مبلغ بهای تمام شده"): "cogs",
    squash("سود ناخالص"): "gross_profit",
}
FIELD_NAMES = tuple(_FIELDS.values())
_CHANNELS = (("داخلی", "domestic"), ("صادراتی", "export"), ("خدمات", "services"))
_METRICS = ("sales", "cogs", "gross_profit")
RATE_RATIO_LIMITS = (0.2, 5)   # a forecast rate outside [0.2x, 5x] of the last actual rate is flagged


def is_product_sales_table(rows) -> bool:
    return (
        len(rows) >= 3
        and bool(rows[0])
        and squash(rows[0][0]) in _TITLES
        and any(squash(c) == squash("مبلغ فروش") for c in rows[1])
    )


def _period(label):
    key = squash(label)
    date = _DATE.search(label)
    months = _MONTHS.search(key)
    return {
        "label": label,
        "period_end": date.group(1) if date else "",
        "months": int(months.group(1)) if months else (12 if "سالمالی" in key else None),
        "is_forecast": key.startswith("برآورد"),
    }


def _channel_of(label):
    key = squash(label)
    for word, name in _CHANNELS:
        if word in key:
            return name
    return "other"


def extract_product_sales(rows):
    """-> {'periods': [...], 'rows': [...], 'checks': [...]} or None when `rows` is not this table.

    One output row per (table row, period) with the fields quantity_produced, quantity_sold, rate, sales, cogs,
    gross_profit (Decimal or None, in the letter's unit; cost of sales is negative as printed). `kind` is
    product / channel_total / grand_total / other. Forecast product rows also get rate_ratio_vs_last_actual and
    suspect_rate. `checks`: for every printed total (per channel and the grand total) and every period, the sum of
    its rows for sales, cogs and gross_profit; plus gross_profit == sales + cogs on the total itself.
    """
    if not is_product_sales_table(rows):
        return None
    width = max(len(rows[0]), len(rows[1]))
    head = list(rows[0]) + [""] * (width - len(rows[0]))
    sub = list(rows[1]) + [""] * (width - len(rows[1]))
    first = next((j for j in range(width) if squash(sub[j]) in _FIELDS), None)
    if first is None or not head[first]:
        return None
    labels = {squash(c): j for j, c in enumerate(head[:first]) if c}
    unit_col = labels.get(squash("واحد"))
    cap_col = labels.get(squash("ظرفیت عملی"))
    basis_col = labels.get(squash("مبانی و مرجع قیمت گذاری"))

    periods, cols, cur = [], {}, None
    for j in range(first, width):
        if head[j]:
            periods.append(_period(head[j]))
            cur = len(periods) - 1
        field = _FIELDS.get(squash(sub[j]))
        if field and cur is not None:
            cols[j] = (cur, field)

    out, channel = [], None
    for r in rows[2:]:
        r = list(r) + [""] * (width - len(r))
        label = r[0]
        if not label:
            continue
        values = {}
        for j, (g, field) in cols.items():
            v = parse_number(r[j])
            if v is not None:
                values.setdefault(g, {})[field] = v
        if not values:
            if not any(r[1:]):          # section heading such as «فروش داخلی:»
                channel = _channel_of(label)
            continue
        key = squash(label)
        if key.startswith("جمع"):
            kind, row_channel = ("grand_total", None) if key == "جمع" else ("channel_total", _channel_of(label))
        else:
            kind, row_channel = ("product", channel) if channel else ("other", None)
        for g, vals in values.items():
            p = periods[g]
            item = {
                "kind": kind,
                "channel": row_channel,
                "name": label,
                "unit": r[unit_col] if unit_col is not None else "",
                "capacity": parse_number(r[cap_col]) if cap_col is not None else None,
                "pricing_basis": r[basis_col] if basis_col is not None else "",
                "period_label": p["label"],
                "period_end": p["period_end"],
                "months": p["months"],
                "is_forecast": p["is_forecast"],
                **{f: vals.get(f) for f in FIELD_NAMES},
                "rate_ratio_vs_last_actual": None,
                "suspect_rate": False,
            }
            out.append(item)
        if kind == "channel_total":
            channel = None

    _flag_suspect_rates(out)
    return {"periods": periods, "rows": out, "checks": _checks(out)}


def _flag_suspect_rates(rows):
    low, high = RATE_RATIO_LIMITS
    for row in rows:
        if row["kind"] != "product" or not row["is_forecast"] or not row["rate"]:
            continue
        prev = [
            x for x in rows
            if x["kind"] == "product" and x["channel"] == row["channel"] and x["name"] == row["name"]
            and not x["is_forecast"] and x["rate"]
        ]
        if not prev:
            continue
        last = max(prev, key=lambda x: x["period_end"])
        ratio = float(row["rate"] / last["rate"])
        row["rate_ratio_vs_last_actual"] = round(ratio, 6)
        row["suspect_rate"] = ratio < low or ratio > high


def _checks(rows):
    """Printed totals vs the sum of the rows they cover (rounding tolerance: 1 per summed row).

    `metric` is sales, cogs or gross_profit (only when the total prints that figure) or gross_profit_identity:
    sales + cogs of the total itself against its printed gross profit. For the identity `sum_of_rows` holds
    sales + cogs. The grand total also covers the «سایر» rows, which can carry sales but no cost or gross profit.
    """
    checks = []
    keys = sorted({(x["period_label"], x["period_end"], x["months"], x["is_forecast"]) for x in rows})
    for label, end, months, fc in keys:
        here = [x for x in rows if x["period_label"] == label]
        base = {"period_end": end, "months": months, "is_forecast": fc}
        scopes = []
        for tot in (x for x in here if x["kind"] == "channel_total"):
            scopes.append((tot["channel"], tot, [x for x in here if x["kind"] == "product" and x["channel"] == tot["channel"]]))
        grand = next((x for x in here if x["kind"] == "grand_total"), None)
        if grand:
            scopes.append(("all", grand, [x for x in here if x["kind"] in ("channel_total", "other")]))
        for scope, tot, parts in scopes:
            for metric in _METRICS:
                if tot[metric] is not None:
                    checks.append({**base, "scope": scope, "metric": metric, **_compare(parts, tot, metric)})
            if all(tot[m] is not None for m in _METRICS):
                checks.append({**base, "scope": scope, "metric": "gross_profit_identity", **_identity(tot)})
    return checks


def _compare(parts, total, metric):
    got = sum((x[metric] or 0) for x in parts)
    reported = total[metric]
    return {"sum_of_rows": got, "reported_total": reported, "matches": abs(got - reported) <= max(1, len(parts))}


def _identity(total):
    got = total["sales"] + total["cogs"]
    return {"sum_of_rows": got, "reported_total": total["gross_profit"], "matches": abs(got - total["gross_profit"]) <= 1}
