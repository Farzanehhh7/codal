"""گزارش فارسی آماده تولید محتوای بورس از اسنپ‌شات‌های موجود.

مستقل از letters/reports.py و letters/screening.py روی سیستم فرزانه ساخته شده؛
اگر آن‌ها خروجی مشابهی می‌سازند، این ماژول فقط لایه گزارش محتواست و داده‌ای را تغییر نمی‌دهد.
بدون سابقه کامل هم کار می‌کند: هر بخش فقط از آخرین اسنپ‌شات هر نماد و valuation موجود استفاده می‌کند
و هرجا داده نیست صریح «ناموجود» می‌نویسد.
"""
from decimal import Decimal

from django.utils import timezone

from .models import FinancialSnapshot
from .valuation import valuation

FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
DEFAULT_MIN_REVENUE = Decimal(1_000_000)  # میلیون ریال = یک تریلیون ریال


def fa_num(value, decimals=0):
    if value is None:
        return "ناموجود"
    text = f"{Decimal(value):,.{decimals}f}"
    return text.translate(FA_DIGITS).replace(",", "٬").replace(".", "٫").replace("-", "−")


def fa_pct(ratio):
    if ratio is None:
        return "ناموجود"
    return fa_num(Decimal(ratio) * 100, 1) + "٪"


def fa_date(value):
    if value is None:
        return "ناموجود"
    return str(value).translate(FA_DIGITS)


def _scope(snap):
    return "تلفیقی" if snap.is_consolidated else "اصلی"


def _period(snap):
    months = f"{fa_num(snap.period_months)}ماهه " if snap.period_months else ""
    return f"{months}منتهی به {fa_date(snap.period_end_jalali or 'ناموجود')}"


def latest_per_symbol():
    """آخرین اسنپ‌شات صورت‌های خود هر نماد؛ در تساوی دوره، تلفیقی و بعد تازه‌ترین نامه."""
    snaps = (FinancialSnapshot.objects.filter(subject_company="")
             .select_related("letter")
             .order_by("symbol", "-period_end_jalali", "-is_consolidated", "-published_at"))
    latest = {}
    for snap in snaps:
        latest.setdefault(snap.symbol, snap)
    return latest


def _table(headers, rows):
    if not rows:
        return ["_داده‌ای برای این بخش موجود نیست._", ""]
    lines = ["| " + " | ".join(headers) + " |",
             "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    lines.append("")
    return lines


def build_content_report(limit=15, min_revenue=DEFAULT_MIN_REVENUE, now=None):
    now = now or timezone.now()
    latest = latest_per_symbol()
    total_snaps = FinancialSnapshot.objects.filter(subject_company="").count()
    newest_data = max((s.published_at for s in latest.values()), default=None)

    lines = [
        "# گزارش داده بورس برای تولید محتوا",
        "",
        f"- تاریخ تهیه گزارش: {fa_date(now.date().isoformat())}",
        f"- تازه‌ترین داده صورت مالی: {fa_date(newest_data.date().isoformat()) if newest_data else 'ناموجود'}",
        f"- پوشش داده: {fa_num(len(latest))} نماد دارای اسنپ‌شات، "
        f"{fa_num(total_snaps)} اسنپ‌شات در کل",
        "- نماد واردشده به هر بخش در سربرگ همان بخش نوشته شده است؛ "
        "عدد پوشش بالا کل داده است، نه تعداد نمادهای هر جدول",
        "- واحد مبالغ: میلیون ریال",
        "",
        "> هشدار: این خروجی برای تولید محتواست، نه توصیه خرید یا فروش. "
        "قبل از انتشار، عددها را با صورت مالی اصلی چک کنید.",
        "",
    ]

    # ۱) تازه‌ترین صورت‌های منتشرشده
    lines += ["## تازه‌ترین صورت‌های مالی منتشرشده", ""]
    recent_count = min(limit, len(latest))
    recent = sorted(latest.values(), key=lambda s: s.published_at, reverse=True)[:limit]
    lines += [f"از {fa_num(len(latest))} نماد دارای اسنپ‌شات، "
              f"{fa_num(recent_count)} نماد تازه‌ترین صورت در این بخش آمده است.", ""]
    lines += _table(
        ["نماد", "دوره", "نوع", "درآمد", "سود خالص", "حاشیه سود خالص"],
        [[s.symbol, _period(s), _scope(s), fa_num(s.revenue), fa_num(s.net_income),
          fa_pct(s.net_margin)] for s in recent])

    # ۲) بالاترین حاشیه سود خالص با حداقل درآمد معنادار
    lines += ["## بالاترین حاشیه سود خالص", "",
              f"فقط نمادهایی با درآمد دست‌کم {fa_num(min_revenue)} میلیون ریال در آخرین دوره.",
              ""]
    margin_eligible = [s for s in latest.values()
                       if s.net_margin is not None and s.revenue is not None
                       and s.revenue >= min_revenue]
    ranked = sorted(
        (s for s in latest.values()
         if s.net_margin is not None and s.revenue is not None and s.revenue >= min_revenue),
        key=lambda s: s.net_margin, reverse=True)[:limit]
    lines += [f"از {fa_num(len(latest))} نماد دارای اسنپ‌شات، "
              f"{fa_num(len(margin_eligible))} نماد شرط این بخش را دارند و "
              f"{fa_num(len(ranked))} نماد در جدول آمده است.", ""]
    lines += _table(
        ["نماد", "دوره", "درآمد", "سود خالص", "حاشیه سود خالص"],
        [[s.symbol, _period(s), fa_num(s.revenue), fa_num(s.net_income),
          fa_pct(s.net_margin)] for s in ranked])

    # ۳) ارزان‌ترین‌ها از نظر P/E
    lines += ["## ارزان‌ترین‌ها از نظر P/E", "",
              "فقط P/E مثبت با داده کامل؛ موارد مشکوک با ⚠ علامت خورده‌اند و پنهان نشده‌اند.",
              ""]
    pe_rows = []
    for symbol, snap in latest.items():
        v = valuation(symbol, snap.is_consolidated)
        if not v or v.get("pe") is None or v["pe"] <= 0:
            continue
        flags = []
        if v.get("capital_changed"):
            flags.append("⚠ سرمایه بعد از پایان دوره تغییر کرده")
        if v.get("unverified"):
            flags.append("⚠ ستون مقایسه‌ای تأیید نشده")
        if v.get("non_operating_profit"):
            flags.append("⚠ سود عمدتاً غیرعملیاتی")
        if v.get("profit_jump"):
            flags.append("⚠ جهش سود بدون رشد متناسب درآمد")
        if v.get("stale_statements"):
            flags.append("⚠ صورت مالی قدیمی")
        if v.get("stale_price"):
            flags.append("⚠ قیمت قدیمی")
        if v.get("base_market"):
            flags.append("⚠ بازار پایه/توافقی")
        if v.get("audited") is False:
            flags.append("⚠ حسابرسی‌نشده")
        pe_rows.append((v["pe"], symbol, snap, v, "؛ ".join(flags) or "—"))
    pe_rows.sort(key=lambda r: r[0])
    lines += [f"از {fa_num(len(latest))} نماد دارای اسنپ‌شات، "
              f"{fa_num(len(pe_rows))} نماد P/E مثبت قابل محاسبه دارند و "
              f"{fa_num(min(limit, len(pe_rows)))} نماد در جدول آمده است.", ""]
    lines += _table(
        ["نماد", "دوره", "P/E", "قیمت پایانی (ریال)", "هشدار"],
        [[symbol, _period(snap), fa_num(pe, 1), fa_num(v.get("close")), flags]
         for pe, symbol, snap, v, flags in pe_rows[:limit]])

    # ۴) رشد نسبت به دوره مقایسه‌ای همان صورت
    lines += ["## رشد درآمد و سود نسبت به دوره مشابه پارسال", ""]
    growth = sorted(
        (s for s in latest.values()
         if s.revenue_growth is not None or s.net_income_growth is not None),
        key=lambda s: (s.revenue_growth is not None, s.revenue_growth or Decimal(0)),
        reverse=True)[:limit]
    lines += _table(
        ["نماد", "دوره", "رشد درآمد", "رشد سود خالص"],
        [[s.symbol, _period(s), fa_pct(s.revenue_growth), fa_pct(s.net_income_growth)]
         for s in growth])
    lines += [f"از {fa_num(len(latest))} نماد دارای اسنپ‌شات، "
              f"{fa_num(len(growth))} نماد در جدول رشد آمده است.", ""]
    missing = [s.symbol for s in latest.values()
               if s.revenue_growth is None and s.net_income_growth is None]
    if missing:
        lines += [f"رشد برای {fa_num(len(missing))} نماد ناموجود است "
                  f"(دوره مقایسه‌ای در اسنپ‌شات نیست): {'، '.join(sorted(missing)[:30])}"
                  + (" و …" if len(missing) > 30 else ""), ""]

    return "\n".join(lines).rstrip() + "\n"
