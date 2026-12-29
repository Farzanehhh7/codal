"""Turn parsed StatementLines into one FinancialSnapshot per (letter, consolidated/standalone)."""
from decimal import Decimal

from .excel_html import squash
from .forecast import extract_forecast
from .models import FinancialSnapshot, StatementLine

INCOME = {
    # Banks print «درآمد عملیاتی» (وبملت, verified on its real statements) or
    # «جمع درآمدهای عملیاتی» (also investment holdings standalone, وخارزم);
    # insurers print «درآمدهای بیمه‌ای» (البرز, verified 2026-12-30); funds print
    # «جمع درآمدها» (آسام, verified 2026-12-30); operating companies print
    # «درآمدهای عملیاتی». All are revenue.
    "revenue": ("درآمدهای عملیاتی", "جمع درآمدهای عملیاتی", "درآمد عملیاتی", "درآمدهای بیمه‌ای", "جمع درآمدها"),
    "cogs": "بهای تمام شده درآمدهای عملیاتی",
    "gross_profit": ("سود(زیان) ناخالص", "سود (زیان) ناخالص فعالیتهای بیمه‌ای"),
    "operating_profit": ("سود(زیان) عملیاتی", "سود عملیاتی", "سود (زیان) قبل از هزینه‌های مالی"),
    "finance_cost": "هزینه‌های مالی",
    "net_income": ("سود(زیان) خالص", "سود خالص"),
}
BALANCE = {
    "total_assets": "جمع دارایی‌ها",
    "current_assets": "جمع دارایی‌های جاری",
    "total_liabilities": "جمع بدهی‌ها",
    "current_liabilities": "جمع بدهی‌های جاری",
    "equity": ("جمع حقوق مالکانه", "خالص دارایی‌ها"),   # funds: net assets are the equity
    "cash": "موجودی نقد",
}
_FUND_PREFIX = squash("خالص دارایی‌ها (واحدهای سرمایه‌گذاری)")
_MILLION = Decimal(1_000_000)
_LIMIT = Decimal(10) ** 11


def _first_values(letter, kind, consolidated, names):
    """{name: (v1, v2)} using the first line with that label (labels compared without spaces/ZWNJ)."""
    wanted = {}
    for name, label in names.items():
        for alias in (label if isinstance(label, tuple) else (label,)):
            wanted.setdefault(squash(alias), name)
    qs = StatementLine.objects.filter(
        letter=letter, kind=kind, is_consolidated=consolidated, label_key__in=list(wanted)
    ).order_by("table_id", "order")
    out = {}
    for ln in qs:
        out.setdefault(wanted[ln.label_key], (ln.v1, ln.v2))
    return out


def g_first(d, k):
    return (d.get(k) or (None, None))[0]


def ratio(a, b):
    if a is None or b is None or b == 0:
        return None
    r = a / b
    return r if abs(r) < _LIMIT else None


def growth(v1, v2):
    """(v1 - v2) / |v2| — the same convention as Codal's «درصد تغییر» (as a fraction, not %)."""
    if v1 is None or v2 in (None, 0):
        return None
    return ratio(v1 - v2, abs(v2))


def _current_audited(letter, consolidated):
    for t in letter.tables.filter(is_consolidated=consolidated, kind__in=["income", "balance"]).order_by("order"):
        if t.audit:
            return {"audited": True, "unaudited": False}.get(t.audit[0])
    return None


def compute_snapshots(letter) -> int:
    letter.snapshots.all().delete()
    factor = Decimal(letter.unit_rials) / _MILLION if letter.unit_rials else None

    def mm(x):  # normalise to million rials
        return None if x is None or factor is None else x * factor

    created = 0
    for consolidated in (True, False):
        if not letter.lines.filter(is_consolidated=consolidated, kind__in=["income", "balance"]).exists():
            continue
        inc = _first_values(letter, "income", consolidated, INCOME)
        bal = _first_values(letter, "balance", consolidated, BALANCE)

        is_fund = StatementLine.objects.filter(
            letter=letter, kind="income", is_consolidated=consolidated, label_key__startswith=_FUND_PREFIX
        ).exists()
        if is_fund:
            entity = "fund"
        elif "revenue" in inc and "gross_profit" in inc and g_first(inc, "cogs") not in (None, 0):
            entity = "operating"   # a real cost of sales exists; revenue-only holdings are «other»
        else:
            entity = "other"

        g = lambda d, k, i=0: (d.get(k) or (None, None))[i]  # noqa: E731
        rev, gp, op, ni = g(inc, "revenue"), g(inc, "gross_profit"), g(inc, "operating_profit"), g(inc, "net_income")
        ta, ca, tl, cl, eq = (g(bal, k) for k in ("total_assets", "current_assets", "total_liabilities", "current_liabilities", "equity"))

        fc = _forecast_fields(letter, consolidated, mm)

        FinancialSnapshot.objects.create(
            letter=letter, is_consolidated=consolidated, symbol=letter.symbol, published_at=letter.published_at,
            period_months=letter.period_months, period_end_jalali=letter.period_end_jalali,
            entity_type=entity, subject_company=letter.subject_company, unit_assumed=(letter.unit_source == "assumed"),
            current_audited=_current_audited(letter, consolidated),
            revenue=mm(rev), cogs=mm(g(inc, "cogs")), gross_profit=mm(gp), operating_profit=mm(op),
            finance_cost=mm(g(inc, "finance_cost")), net_income=mm(ni),
            total_assets=mm(ta), current_assets=mm(ca), total_liabilities=mm(tl),
            current_liabilities=mm(cl), equity=mm(eq), cash=mm(g(bal, "cash")),
            prev_revenue=mm(g(inc, "revenue", 1)), prev_net_income=mm(g(inc, "net_income", 1)),
            gross_margin=ratio(gp, rev), operating_margin=ratio(op, rev), net_margin=ratio(ni, rev),
            current_ratio=ratio(ca, cl), debt_ratio=ratio(tl, ta), equity_ratio=ratio(eq, ta),
            revenue_growth=growth(rev, g(inc, "revenue", 1)),
            net_income_growth=growth(ni, g(inc, "net_income", 1)),
            **fc,
        )
        created += 1
    return created


def _forecast_fields(letter, consolidated, mm):
    """Next-year forecast from the interpretive report; attached to the standalone snapshot only."""
    if consolidated:
        return {}
    for t in letter.tables.filter(kind="other").order_by("order"):
        fc = extract_forecast(t.rows)
        if fc:
            break
    else:
        return {}
    rev, cogs = fc["sales"], fc["cogs"]
    gross = rev + cogs if cogs is not None else None   # cost of sales is negative in the file
    return {
        "forecast_period_end_jalali": fc["period_end"],
        "forecast_months": fc["months"],                      # < 12: forecast covers only the rest of the fiscal year
        "forecast_revenue": mm(rev),                          # the forecast column as printed
        "forecast_cogs": mm(cogs),
        "forecast_gross_margin": ratio(gross, rev),           # margin of the forecast column
        "forecast_full_year_revenue": mm(fc["full_year_sales"]),   # year-to-date actual + forecast, or the 12-month column
        "forecast_revenue_growth": growth(fc["full_year_sales"], fc["last_full_year_sales"]),
    }
