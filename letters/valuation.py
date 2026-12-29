"""Valuation from Codal statements + TSETMC prices: trailing-12-month (TTM) earnings, EPS, P/E, P/B, market cap.

TTM of an interim report (3/6/9 months) = current period + last fiscal year - same period last year, i.e.
v1 + v3 - v2 of the statement's value columns, but ONLY when the column headers prove it: column 2 must be the
same period one year earlier and column 3 the fiscal year end exactly `period_months` before column 1 (fiscal years
end in different months: e.g. Tir for some companies, Esfand for most). Otherwise no value and a reason.

Two real-world variants are handled: headers WITHOUT dates (columns identified by their wording «سال مالی» /
«دوره»; a caveat is returned) and statements with only two value columns (banks): the last fiscal year then comes
from that company's parsed ANNUAL statement.

Share-count timing: EPS is TTM earnings over the CURRENT share count (restated, so it compares with today's
price and TSETMC's EPS; P/E is then market cap / TTM earnings either way). When the registered capital in the
statement (سرمایه / 1,000 rials nominal) differs from today's share count, capital changed after the period
end: that is flagged, EPS on the period-end share count is returned too, and P/B (today's market cap over the
statement's pre-increase equity) gets a `pb_if_cash_increase` variant that adds the increase to equity, since a
cash-funded increase raises equity while a bonus issue does not. Verified on real data 2026-12-30: 8 of 64
mapped symbols had changed capital since their latest period end (e.g. البرز 1.65x).
"""
import re
from decimal import Decimal

import jdatetime
from django.db.models import Max

from .excel_html import clean_text, squash
from .market_models import DailyPrice, SymbolMapping
from .metrics import INCOME
from .models import FinancialSnapshot, StatementLine

_DATE = re.compile(r"(\d{4})/(\d{2})/(\d{2})")
NET_INCOME_KEY = squash("سود(زیان) خالص")
CAPITAL_KEYS = (squash("سرمایه"), squash("سرمایه ثبت شده"))
NOMINAL_RIALS = Decimal(1000)   # nominal value of one share for listed Iranian companies
_MILLION = Decimal(1_000_000)
SCOPES = {"consolidated": True, "standalone": False}
BASE_MARKET_WORDS = ("پایه", "توافقی")   # base market and negotiated market: thin, high-risk boards
STALE_PRICE_DAYS = 7          # last traded price older than this (vs the newest price in the database)
STALE_STATEMENT_MONTHS = 5    # latest statement period ended more than this many months ago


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
UNVERIFIED = "UNVERIFIED: column 2 does not read as the same period last year (filer typo?)"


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
    if _months_between(d1, d3) != period_months:
        return None, "column 3 is not the last fiscal year end"
    if not (d2[0] == d1[0] - 1 and d2[1] == d1[1]):
        # Some filers print wrong dates in column 2 (seen: کگل, «1403/09/30» for a period ending 1405/06/31) while the
        # numbers are right. The fiscal-year column is proven, so give the number but mark it unverified.
        return v1 + v3 - v2, UNVERIFIED
    return v1 + v3 - v2, ""


def prior_year_end(d1, period_months):
    """(year, month) of the fiscal year end that precedes a period ending d1 after `period_months` months."""
    y, m = d1[0], d1[1] - period_months
    if m <= 0:
        y, m = y - 1, m + 12
    return y, m


def _annual_for(symbol, consolidated, snap):
    """The company's annual statement of the fiscal year preceding snapshot `snap` (None if not parsed)."""
    m = _DATE.search(snap.period_end_jalali or "")
    if not m or snap.period_months not in (3, 6, 9):
        return None
    return _annual_snapshot(symbol, consolidated, tuple(int(x) for x in m.groups()), snap.period_months)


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


def period_age_months(period_end, today=None):
    """Whole Jalali months between a period end like '1405/06/31' and today (default: today)."""
    m = _DATE.search(period_end or "")
    if not m:
        return None
    today = today or jdatetime.date.today()
    return (today.year * 12 + today.month) - (int(m.group(1)) * 12 + int(m.group(2)))


def _ttm_from_line(line, symbol, consolidated, snap, letter, field):
    """-> (ttm in rials or None, notes). `field`: the FinancialSnapshot attribute holding the same item for annual statements."""
    notes, unit = [], letter.unit_rials
    dates = header_dates(line.table.headers)
    labels = [c for j, c in enumerate(line.table.headers) if j and not squash(c).startswith("درصدتغییر")]
    ttm, note = ttm_value(line.v1, line.v2, line.v3, snap.period_months, dates, labels)
    rials = None
    if ttm is not None:
        rials = ttm * unit
        if note:
            notes.append(note)
        # The fiscal-year column of an interim letter is the figure as printed THEN. If the audited annual
        # statement of that year came out later, it supersedes it (e.g. a year that went from 38.3 to 12.4 million).
        fy = _annual_for(symbol, consolidated, snap)
        if fy is not None and fy.published_at > snap.published_at and getattr(fy, field) is not None:
            rials = (line.v1 - line.v2) * unit + getattr(fy, field) * _MILLION
            notes.append(f"last fiscal year from the newer annual letter {fy.letter.tracing_no}")
    elif note == MISSING_COLUMN and line.v3 is None and line.v2 is not None and dates[:2] and all(dates[:2]) \
            and dates[1][0] == dates[0][0] - 1 and dates[1][1] == dates[0][1]:
        ann = _annual_snapshot(symbol, consolidated, dates[0], snap.period_months)
        if ann is None or getattr(ann, field) is None:
            notes.append("no parsed annual statement for the last fiscal year")
        else:
            rials = (line.v1 - line.v2) * unit + getattr(ann, field) * _MILLION
            notes.append(f"last fiscal year from annual letter {ann.letter.tracing_no}")
    else:
        notes.append(note)
    return rials, notes


def _earnings_quality(out, symbol, consolidated, snap, letter, notes):
    """Fills ttm_revenue, ttm_operating_profit, net_margin, core_share and two flags:
    non_operating_profit (net income > 2x operating profit, or profit despite an operating loss) and
    profit_jump (profit up > 300% on the same period last year while revenue grew < 50%). None = cannot tell."""
    for name, label, field in (("ttm_operating_profit", INCOME["operating_profit"], "operating_profit"),
                               ("ttm_revenue", INCOME["revenue"], "revenue")):
        aliases = label if isinstance(label, tuple) else (label,)
        line = next((ln for alias in aliases
                     if (ln := _line(letter, consolidated, squash(alias))) is not None), None)
        if line is not None:
            rials, _ = _ttm_from_line(line, symbol, consolidated, snap, letter, field)
            out[name] = None if rials is None else rials / _MILLION
    ni, op, rev = out["ttm_net_income"], out["ttm_operating_profit"], out["ttm_revenue"]
    if ni is not None and rev and rev > 0:
        out["net_margin"] = ni / rev
    if ni is not None and ni > 0 and op is not None:
        out["core_share"] = op / ni
        out["non_operating_profit"] = op <= 0 or ni > 2 * op
        if out["non_operating_profit"]:
            notes.append("net income is more than 2x operating profit (non-operating gains?)" if op > 0
                         else "profit despite an operating loss (non-operating gains?)")
    out["net_income_growth"], out["revenue_growth"] = snap.net_income_growth, snap.revenue_growth
    ng, rg = snap.net_income_growth, snap.revenue_growth
    if ng is not None and rg is not None:        # without a revenue line (holdings, banks) a "jump vs revenue" says nothing
        out["profit_jump"] = ng > 3 and rg < Decimal("0.5")
        if out["profit_jump"]:
            notes.append(f"profit up {ng * 100:.0f}% on last year's same period while revenue grew only {rg * 100:.0f}%")
    if out["net_margin"] is not None and out["net_margin"] > 1:
        notes.append("net income exceeds revenue (investment-type income, or the revenue line is incomplete)")


def _line(letter, consolidated, key):
    return (StatementLine.objects.filter(letter=letter, kind="income", is_consolidated=consolidated, label_key=key)
            .select_related("table").order_by("table_id", "order").first())


def _capital_timing(out, letter, consolidated, snap, inst, notes):
    """Compare today's share count with the statement's registered capital.

    Fills shares_at_period_end and, when capital changed after the period end,
    capital_changed + eps_period_shares + pb_if_cash_increase (see module docstring).
    """
    if not inst.shares or not letter.unit_rials:
        return
    line = (StatementLine.objects.filter(letter=letter, kind="balance", is_consolidated=consolidated,
                                         label_key__in=CAPITAL_KEYS)
            .order_by("table_id", "order").first())
    if line is None or not line.v1 or line.v1 <= 0:
        return
    shares_period = line.v1 * letter.unit_rials / NOMINAL_RIALS
    out["shares_at_period_end"] = int(shares_period.to_integral_value())
    ratio = Decimal(inst.shares) / shares_period
    if abs(ratio - 1) <= Decimal("0.01"):
        return
    if not (Decimal("0.5") <= ratio <= Decimal(10)):
        # e.g. a different nominal value, or a years-old statement: do not guess.
        notes.append("share count does not match statement capital (different nominal value or stale statement?)")
        return
    out["capital_changed"] = True
    notes.append(f"capital changed since period end (shares {ratio:.2f}x the statement's); "
                 "EPS restated on current shares, P/B uses pre-increase equity")
    if out["ttm_net_income"] is not None:
        out["eps_period_shares"] = out["ttm_net_income"] * _MILLION / shares_period
    if ratio > 1 and out["market_cap"] is not None and snap.equity and snap.equity > 0:
        increase_million = (Decimal(inst.shares) - shares_period) * NOMINAL_RIALS / _MILLION
        out["pb_if_cash_increase"] = out["market_cap"] / (snap.equity + increase_million)


def valuation(symbol, consolidated, market_date=None, today=None):
    """Valuation dict for one Codal symbol and scope, or None when there is no snapshot or no mapped instrument.
    Money: million rials; eps / price: rials. `market_date` = newest price date in the database (for staleness);
    `today` = a jdatetime.date (tests)."""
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
        "sector_pe": inst.sector_pe, "pe_vs_sector": None, "avg_value_20d": None, "price_age_days": None,
        "period_age_months": period_age_months(snap.period_end_jalali, today), "base_market": any(w in (inst.board or "") for w in BASE_MARKET_WORDS),
        "stale_price": False, "stale_statements": False, "unverified": False,
        "ttm_revenue": None, "ttm_operating_profit": None, "net_margin": None, "core_share": None,
        "non_operating_profit": None, "profit_jump": None, "net_income_growth": None, "revenue_growth": None,
        "shares_at_period_end": None, "capital_changed": False, "eps_period_shares": None,
        "pb_if_cash_increase": None,
    }
    notes = []
    if market_date is None:
        market_date = DailyPrice.objects.aggregate(m=Max("date"))["m"]
    if price and market_date:
        out["price_age_days"] = (market_date - price.date).days
        out["stale_price"] = out["price_age_days"] > STALE_PRICE_DAYS
    values = list(inst.prices.filter(trades__gt=0).order_by("-date").values_list("value", flat=True)[:20])
    if values:
        out["avg_value_20d"] = Decimal(sum(values)) / len(values) / _MILLION      # million rials per traded day
    if price and inst.shares:
        out["market_cap"] = price.close * inst.shares / _MILLION
    else:
        notes.append("no traded price" if not price else "shares unknown")
    line = _line(letter, consolidated, NET_INCOME_KEY)
    if line is None:
        notes.append("no net income line")
    elif not letter.unit_rials:
        notes.append("unit unknown")
    else:
        ttm_rials, line_notes = _ttm_from_line(line, symbol, consolidated, snap, letter, "net_income")
        notes.extend(line_notes)
        out["unverified"] = UNVERIFIED in line_notes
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
            _earnings_quality(out, symbol, consolidated, snap, letter, notes)
    if out["market_cap"] is not None and snap.equity and snap.equity > 0:
        out["pb"] = out["market_cap"] / snap.equity
    _capital_timing(out, letter, consolidated, snap, inst, notes)
    if out["pe"] is not None and inst.sector_pe and inst.sector_pe > 0 and snap.entity_type != "fund":
        out["pe_vs_sector"] = out["pe"] / inst.sector_pe       # a negative sector P/E (loss-making group) or a fund's is meaningless
    age = out["period_age_months"]
    out["stale_statements"] = age is not None and age > STALE_STATEMENT_MONTHS
    if out["stale_statements"]:
        notes.append(f"stale statements (period ended {age} months ago)")
    if out["stale_price"]:
        notes.append(f"stale price ({out['price_age_days']} days behind the market)")
    if out["base_market"]:
        notes.append("base/negotiated market (high risk)")
    if snap.current_audited is False:
        notes.append("unaudited")
    out["note"] = "; ".join(notes)
    return out
