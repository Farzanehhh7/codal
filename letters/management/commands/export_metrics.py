"""Export financial snapshots to an Excel workbook (Latest / All / ReadMe)."""
from datetime import date

from django.core.management.base import BaseCommand
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from letters.models import FinancialSnapshot
from letters.selectors import latest_per_key

FONT = "Arial"
MONEY = "#,##0;(#,##0);-"
PCT = "0.0%;(0.0%);-"
RATIO = "0.00;(0.00);-"
MARGIN_LIMIT = 5      # |margin| > 500 %   -> flag
GROWTH_LIMIT = 20     # |growth| > 2000 %  -> flag

# (header, getter, number_format, width)
COLUMNS = [
    ("Symbol", lambda s: s.symbol, None, 14),
    ("Codal filer (company_name)", lambda s: s.letter.company_name, None, 30),
    ("Statements of", lambda s: s.subject_company or s.letter.company_name, None, 34),
    ("Own statements", lambda s: "No" if s.subject_company else "Yes", None, 10),
    ("Scope", lambda s: "تلفیقی" if s.is_consolidated else "جداگانه", None, 10),
    ("Period end (Jalali)", lambda s: s.period_end_jalali, None, 14),
    ("Months", lambda s: s.period_months, "0", 8),
    ("Entity type", lambda s: s.entity_type, None, 11),
    ("Current col. audited", lambda s: {True: "Yes", False: "No"}.get(s.current_audited, "Unknown"), None, 12),
    ("Unit assumed", lambda s: "Yes" if s.unit_assumed else "No", None, 9),
    ("Flags", lambda s: "; ".join(flags(s)), None, 42),
    ("Revenue (M rial)", lambda s: s.revenue, MONEY, 17),
    ("Cost of sales (M rial)", lambda s: s.cogs, MONEY, 17),
    ("Gross profit (M rial)", lambda s: s.gross_profit, MONEY, 17),
    ("Operating profit (M rial)", lambda s: s.operating_profit, MONEY, 17),
    ("Finance cost (M rial)", lambda s: s.finance_cost, MONEY, 17),
    ("Net income (M rial)", lambda s: s.net_income, MONEY, 17),
    ("Total assets (M rial)", lambda s: s.total_assets, MONEY, 17),
    ("Current assets (M rial)", lambda s: s.current_assets, MONEY, 17),
    ("Total liabilities (M rial)", lambda s: s.total_liabilities, MONEY, 17),
    ("Current liabilities (M rial)", lambda s: s.current_liabilities, MONEY, 17),
    ("Equity (M rial)", lambda s: s.equity, MONEY, 17),
    ("Cash (M rial)", lambda s: s.cash, MONEY, 17),
    ("Revenue, same period last year (M rial)", lambda s: s.prev_revenue, MONEY, 20),
    ("Net income, same period last year (M rial)", lambda s: s.prev_net_income, MONEY, 20),
    ("Gross margin", lambda s: s.gross_margin, PCT, 11),
    ("Operating margin", lambda s: s.operating_margin, PCT, 11),
    ("Net margin", lambda s: s.net_margin, PCT, 11),
    ("Current ratio (x)", lambda s: s.current_ratio, RATIO, 11),
    ("Debt ratio (liabilities / assets)", lambda s: s.debt_ratio, PCT, 13),
    ("Equity ratio (equity / assets)", lambda s: s.equity_ratio, PCT, 13),
    ("Revenue growth vs same period last year", lambda s: s.revenue_growth, PCT, 14),
    ("Net income growth vs same period last year", lambda s: s.net_income_growth, PCT, 14),
    ("Tracing no.", lambda s: s.letter.tracing_no, "0", 11),
    ("Published (Tehran time)", lambda s: timezone.localtime(s.published_at).strftime("%Y-%m-%d %H:%M"), None, 17),
    ("Codal link", lambda s: "https://www.codal.ir" + s.letter.url, None, 40),
    ("Forecast period end (Jalali)", lambda s: s.forecast_period_end_jalali, None, 14),
    ("Forecast months", lambda s: s.forecast_months, "0", 9),
    ("Forecast revenue, forecast months only (M rial)", lambda s: s.forecast_revenue, MONEY, 20),
    ("Full-year forecast revenue (M rial)", lambda s: s.forecast_full_year_revenue, MONEY, 20),
    ("Forecast cost of sales (M rial)", lambda s: s.forecast_cogs, MONEY, 17),
    ("Forecast gross margin", lambda s: s.forecast_gross_margin, PCT, 11),
    ("Full-year forecast revenue growth vs last full year", lambda s: s.forecast_revenue_growth, PCT, 16),
]

README = [
    "راهنمای فایل (ReadMe)",
    "",
    "منبع: اطلاعیه‌های کدال (codal.ir)، نامه‌هایی که فایل «Excel» دارند (صورت‌های مالی ن-10). هر ردیف = یک نامه × یک دامنه (تلفیقی یا جداگانه).",
    "واحد پول: همهٔ مبالغ به «میلیون ریال» نرمال شده‌اند (M rial = million rials). اگر ستون «Unit assumed» برابر Yes باشد، یادداشت واحد در فایل نبود و میلیون ریال فرض شده است.",
    "درصدها و حاشیه‌ها به‌صورت کسر ذخیره و با قالب درصد نمایش داده می‌شوند (۰٫۴ = ۴۰٪). نسبت جاری به‌صورت عدد ساده (x) است.",
    "رشد = (دورهٔ جاری − همان دورهٔ سال قبل) / |همان دورهٔ سال قبل|؛ همان قرارداد ستون «درصد تغییر» کدال. برای پایهٔ بسیار کوچک ممکن است عددهای عجیب بدهد.",
    "داده‌های ۶ ماهه سالانه نشده‌اند؛ برای مقایسهٔ ROE/ROA یا سود بین دوره‌های مختلف، به ستون Months توجه کنید.",
    "",
    "برگه‌ها:",
    "Latest — برای هر ترکیب (نماد، پایان دوره، تعداد ماه، دامنه، شرکت موضوع صورت مالی) فقط جدیدترین نامه (تکراری‌ها و اصلاحیه‌ها حذف شده‌اند).",
    "All — همهٔ نامه‌های پردازش‌شده، بدون حذف تکراری.",
    "",
    "ستون‌های مهم:",
    "Own statements = No یعنی صورت مالی متعلق به شرکت دیگری است که زیر نماد این شرکت منتشر شده (عنوان نامه به «(شرکت ...)» ختم می‌شود)، مثلاً یک زیرمجموعه. ستون «Statements of» نام آن شرکت را نشان می‌دهد.",
    "Entity type: operating = درآمد عملیاتی و بهای تمام‌شدهٔ غیرصفر دارد؛ fund = صندوق سرمایه‌گذاری؛ other = هلدینگ، بانک، بیمه، سرمایه‌گذاری و موارد مشابه (حاشیهٔ ناخالص برایشان معنا ندارد).",
    "Current col. audited: وضعیتی که زیر ستون دورهٔ جاری در خود صورت چاپ شده («حسابرسی شده/نشده»)، نه عنوان نامه. در صورت‌های میان‌دوره‌ای «حسابرسی شده» معمولاً یعنی بررسی اجمالی.",
    "Flags: sub-company statements | unit assumed | current period unaudited | extreme ratio (حاشیه بالای ۵۰۰٪ یا رشد بالای ۲۰۰۰٪).",
    "",
    "محدودیت‌ها: پارسر فقط ردیف‌هایی را می‌شناسد که برچسبشان دقیقاً با فهرست داخل metrics.py جور باشد؛ خالی بودن یک ستون یعنی آن ردیف در صورت مالی نبوده (مثلاً شرکت‌های سرمایه‌گذاری ترازنامه ندارند) یا نامش فرق داشته است.",
]


def flags(s):
    out = []
    if s.subject_company:
        out.append("sub-company statements")
    if s.unit_assumed:
        out.append("unit assumed")
    if s.current_audited is False:
        out.append("current period unaudited")
    vals = [s.gross_margin, s.operating_margin, s.net_margin]
    if any(v is not None and abs(v) > MARGIN_LIMIT for v in vals) or (
        s.revenue_growth is not None and abs(s.revenue_growth) > GROWTH_LIMIT
    ):
        out.append("extreme ratio")
    return out


def _cell_value(v):
    return float(v) if hasattr(v, "as_tuple") else v


def _write_sheet(ws, snaps):
    head_font = Font(name=FONT, bold=True, color="FFFFFF", size=10)
    head_fill = PatternFill("solid", fgColor="1F4E78")
    for j, (title, _, _, width) in enumerate(COLUMNS, start=1):
        c = ws.cell(row=1, column=j, value=title)
        c.font, c.fill = head_font, head_fill
        c.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
        ws.column_dimensions[get_column_letter(j)].width = width
    ws.row_dimensions[1].height = 45
    body_font = Font(name=FONT, size=10)
    for i, s in enumerate(snaps, start=2):
        for j, (_, getter, fmt, _) in enumerate(COLUMNS, start=1):
            c = ws.cell(row=i, column=j, value=_cell_value(getter(s)))
            c.font = body_font
            if fmt:
                c.number_format = fmt
            if title_is_link(j):
                c.hyperlink = c.value
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}{max(len(snaps) + 1, 2)}"


def title_is_link(col_index):
    return COLUMNS[col_index - 1][0] == "Codal link"


def build_workbook(snaps_desc, only_own=False):
    latest = latest_per_key(snaps_desc)
    if only_own:
        latest = [s for s in latest if not s.subject_company]
    wb = Workbook()
    ws = wb.active
    ws.title = "Latest"
    _write_sheet(ws, latest)
    _write_sheet(wb.create_sheet("All"), snaps_desc)
    rd = wb.create_sheet("ReadMe")
    rd.sheet_view.rightToLeft = True
    rd.column_dimensions["A"].width = 150
    for i, line in enumerate(README, start=1):
        c = rd.cell(row=i, column=1, value=line)
        c.font = Font(name=FONT, size=11, bold=(i == 1 or line.endswith(":")))
        c.alignment = Alignment(wrap_text=True, vertical="top")
    n = len(README) + 2
    rd.cell(row=n, column=1, value=f"Generated {date.today().isoformat()} — {len(latest)} rows in Latest, {len(snaps_desc)} in All.").font = Font(name=FONT, size=10, italic=True)
    return wb, latest


class Command(BaseCommand):
    help = "Export financial snapshots (latest per company/period/scope + all) to an Excel file."

    def add_arguments(self, parser):
        parser.add_argument("--out", default="codal_metrics.xlsx")
        parser.add_argument("--only-own", action="store_true", help="drop statements of other companies (SUB) from the Latest sheet")

    def handle(self, *args, **o):
        snaps = list(FinancialSnapshot.objects.select_related("letter").order_by("-published_at", "symbol"))
        if not snaps:
            self.stderr.write("No snapshots yet. Run parse_excels first.")
            return
        wb, latest = build_workbook(snaps, only_own=o["only_own"])
        wb.save(o["out"])
        self.stdout.write(self.style.SUCCESS(f"wrote {o['out']}: Latest={len(latest)} rows, All={len(snaps)} rows"))
