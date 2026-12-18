"""Valuation from Codal statements + TSETMC prices: trailing-12-month (TTM) earnings, EPS, P/E, P/B, market cap.

TTM of an interim report (3/6/9 months) = current period + last fiscal year - same period last year, i.e.
v1 + v3 - v2 of the statement's value columns, but ONLY when the column headers prove it: column 2 must be the
same period one year earlier and column 3 the fiscal year end exactly `period_months` before column 1 (fiscal years
end in different months: e.g. Tir for some companies, Esfand for most). Otherwise no value and a reason.

Two real-world variants are handled: headers WITHOUT dates (columns identified by their wording «سال مالی» /
«دوره»; a caveat is returned) and statements with only two value columns (banks): the last fiscal year then comes
from that company's parsed ANNUAL statement.
"""
import re
from decimal import Decimal

from .excel_html import clean_text, squash
from .market_models import SymbolMapping
from .models import FinancialSnapshot, StatementLine

_DATE = re.compile(r"(\d{4})/(\d{2})/(\d{2})")
NET_INCOME_KEY = squash("سود(زیان) خالص")
_MILLION = Decimal(1_000_000)
SCOPES = {"consolidated": True, "standalone": False}


def header_dates(headers) -> list:
    """(year, month, day) printed in each value-column header (the «درصد تغییر» column skipped), first three."""
    pct = next((j for j, c in enumerate(headers) if squash(c).startswith("درصدتغییر")), None)
    out = []
    for j in range(1, len(headers)):
        if j == pct:
            continue
        m = _DATE.search(clean_text(headers[j]))
        out.append(tuple(int(x) for x in m.groups()) if m else None)
    return out[:3]


def _months_between(later, earlier) -> int:
    return (later[0] - earlier[0]) * 12 + later[1] - earlier[1]


MISSING_COLUMN = "missing comparative column"
UNDATED = "headers undated: columns identified by wording"


def ttm_value(v1, v2, v3, period_months, dates, labels=()):
    """-> (value or None, note). Annual statements: v1. Interim: v1 + v3 - v2 if the headers prove the columns.
    A non-empty note next to a value is a caveat; next to None it is the reason."""
    if v1 is None:
        return None, "no current-period value"
    if period_months == 12:
        return v1, ""
    if period_months not in (3, 6, 9):
        return None, "unsupported period length"
    if v2 is None or v3 is None:
        return None, MISSING_COLUMN
    d1, d2, d3 = (list(dates) + [None] * 3)[:3]
    if not (d1 or d2 or d3):
        # no dates printed (seen for investment groups): fall back to the column wording
        k = [squash(x) for x in (list(labels) + ["", "", ""])[:3]]
        if "سالمالی" in k[2] and "دوره" in k[1] and "سالمالی" not in k[1]:
            return v1 + v3 - v2, UNDATED
        return None, "column headers carry no dates"
    if not (d1 and d2 and d3):
        return None, "column headers carry no dates"
    if not (d2[0] == d1[0] - 1 and d2[1] == d1[1]):
        return None, "column 2 is not the same period last year"
    if _months_between(d1, d3) != period_months:
        return None, "column 3 is not the last fiscal year end"
    return v1 + v3 - v2, ""


def prior_year_end(d1, period_months):
    """(year, month) of the fiscal year end that precedes a period ending d1 after `period_months` months."""
    y, m = d1[0], d1[1] - period_months
    if m <= 0:
        y, m = y - 1, m + 12
    return y, m


def _annual_snapshot(symbol, consolidated, d1, period_months):
    y, m = prior_year_end(d1, period_months)
    return (FinancialSnapshot.objects.filter(symbol=symbol, is_consolidated=consolidated, subject_company="", period_months=12,
                                             period_end_jalali__startswith=f"{y}/{m:02d}/", net_income__isnull=False)
            .select_related("letter").order_by("-published_at").first())


def latest_snapshot(symbol, consolidated):
    """Newest period of the company's OWN statements (3/6/9/12 months); ties -> newest letter."""
    return (
        FinancialSnapshot.objects.filter(symbol=symbol, is_consolidated=consolidated, subject_company="",
                                         period_months__in=(3, 6, 9, 12))
        .select_related("letter").order_by("-period_end_jalali", "-published_at").first()
    )


def valuation(symbol, consolidated):
    """Valuation dict for one Codal symbol and scope, or None when there is no snapshot or no mapped instrument.
    Money: million rials; eps / price: rials."""
    snap = latest_snapshot(symbol, consolidated)
    if snap is None:
        return None
    mapping = (SymbolMapping.objects.filter(symbol=clean_text(symbol), status__in=["matched", "manual"])
               .select_related("instrument").first())
    if mapping is None or mapping.instrument is None:
        return None
    inst, letter = mapping.instrument, snap.letter
    price = inst.prices.filter(trades__gt=0).order_by("-date").first()
    out = {
        "symbol": symbol, "scope": "consolidated" if consolidated else "standalone", "entity_type": snap.entity_type,
        "period_end": snap.period_end_jalali, "period_months": snap.period_months, "audited": snap.current_audited,
        "board": inst.board, "price_date": price.date if price else None, "close": price.close if price else None,
        "shares": inst.shares, "tsetmc_eps": inst.estimated_eps, "ttm_net_income": None, "eps": None, "pe": None,
        "pb": None, "market_cap": None, "eps_vs_tsetmc": None, "note": "",
    }
    notes = []
    if price and inst.shares:
        out["market_cap"] = price.close * inst.shares / _MILLION
    else:
        notes.append("no traded price" if not price else "shares unknown")
    line = (StatementLine.objects.filter(letter=letter, kind="income", is_consolidated=consolidated, label_key=NET_INCOME_KEY)
            .select_related("table").order_by("table_id", "order").first())
    if line is None:
        notes.append("no net income line")
    elif not letter.unit_rials:
        notes.append("unit unknown")
    else:
        dates = header_dates(line.table.headers)
        labels = [c for j, c in enumerate(line.table.headers) if j and not squash(c).startswith("درصدتغییر")]
        ttm, note = ttm_value(line.v1, line.v2, line.v3, snap.period_months, dates, labels)
        ttm_rials = None
        if ttm is not None:
            ttm_rials = ttm * letter.unit_rials
            if note:
                notes.append(note)
        elif note == MISSING_COLUMN and line.v3 is None and line.v2 is not None and dates[:2] and all(dates[:2]) \
                and dates[1][0] == dates[0][0] - 1 and dates[1][1] == dates[0][1]:
            ann = _annual_snapshot(symbol, consolidated, dates[0], snap.period_months)
            if ann is None:
                notes.append("no parsed annual statement for the last fiscal year")
            else:
                ttm_rials = (line.v1 - line.v2) * letter.unit_rials + ann.net_income * _MILLION
                notes.append(f"last fiscal year from annual letter {ann.letter.tracing_no}")
        else:
            notes.append(note)
        if ttm_rials is not None:
            out["ttm_net_income"] = ttm_rials / _MILLION
            if inst.shares:
                out["eps"] = ttm_rials / inst.shares
                if out["eps"] > 0 and price:
                    out["pe"] = price.close / out["eps"]
                elif out["eps"] <= 0:
                    notes.append("loss-making (no P/E)")
                if inst.estimated_eps:
                    out["eps_vs_tsetmc"] = out["eps"] / inst.estimated_eps
    if out["market_cap"] is not None and snap.equity and snap.equity > 0:
        out["pb"] = out["market_cap"] / snap.equity
    if snap.current_audited is False:
        notes.append("unaudited")
    out["note"] = "; ".join(notes)
    return out
