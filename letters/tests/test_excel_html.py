"""Tests use a SYNTHETIC html reproducing the structure printed from a real ن-10 file
(Arabic ي letters, Persian digits, parentheses for negatives, '--', ZWNJ/soft hyphens, colspan rows).
Real files may differ in details; parse_excels --show on real files is the real check.
"""
import tempfile
from decimal import Decimal

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings

from letters.excel_html import classify, detect_unit, parse_html_excel, parse_number, squash
from letters.models import Letter, StatementLine, StatementTable
from letters.services import EmptyReportError, parse_letter

HEAD = '<tr><th>شرح</th><th>دوره منتهي به ۱۴۰۵/۰۶/۳۱</th><th>تجديد ارائه شده دوره منتهي به ۱۴۰۴/۰۶/۳۱</th><th>تجديد ارائه شده دوره منتهي به ۱۴۰۴/۱۲/۲۹</th><th>درصد تغيير</th></tr>'
AUD = '<tr><td></td><td>حسابرسی شده</td><td>حسابرسی شده</td><td>حسابرسی شده</td><td></td></tr>'

HTML = f"""
<html xmlns:x="urn:schemas-microsoft-com:office:excel"><head><meta name="Excel Workbook Frameset"></head><body>
<html><body><div>
<h3>صورت سود و زيان</h3>
<table>{HEAD}{AUD}
<tr><td colspan="5">عمليات در حال تداوم:</td></tr>
<tr><td>درآمدهاي عملياتي</td><td>۳۸,۲۳۱,۱۳۳</td><td>۳۶,۲۵۹,۵۸۸</td><td>۱۰۳,۰۹۸,۷۰۵</td><td>۵</td></tr>
<tr><td>بهاى تمام شده درآمدهاي عملياتي</td><td>(۲۱,۰۶۵,۶۱۲)</td><td>(۳۳,۶۶۱,۰۷۲)</td><td>(۸۸,۶۴۷,۷۵۰)</td><td>۳۷</td></tr>
</table>
<table><tr><td>دلايل تغييرات اطلاعات واقعي دو</td></tr><tr><td>رشد بالای ۳۰ درصد سود عملیاتی</td></tr></table>
<table>{HEAD}{AUD}
<tr><td>سود(زيان) خالص</td><td>۲۶۵,۳۶۴</td><td>(۳۲۰,۱۲۶)</td><td>۳,۰۳۴,۸۷۹</td><td>--</td></tr>
<tr><td colspan="5">ساير اقلام سود و زيان جامع که بعدا به سود و زيان تجديد طبقه بندي نمي‌شود</td></tr>
<tr><td>مازاد تجديد ارزيابي دارايي‌هاي</td><td>۰</td><td>۰</td><td>۰</td><td></td></tr>
</table>
<table>
<tr><th>شرح</th><th>به تاريخ ۱۴۰۵/۰۶/۳۱</th><th>تجديد ارائه شده به تاريخ ۱۴۰۴/۱۲/۲۹</th><th>تجديد ارائه شده به تاريخ ۱۴۰۴/۰۱/۰۱</th><th>درصد تغيير</th></tr>{AUD}
<tr><td colspan="5">دارايي‌ها</td></tr>
<tr><td colspan="5">دارايي‌هاي غيرجاري</td></tr>
<tr><td>دارايي‌هاي ثابت مشهود</td><td>۵۹,۲۸۹,۳۷۱</td><td>۵۹,۲۵۴,۶۶۰</td><td>۵۸,۶۶۸,۴۸۵</td><td>۰</td></tr>
</table>
<table>{HEAD}{AUD}
<tr><td colspan="5">جريان\u00adهاي نقدي حاصل از فعاليت\u200cهاي عملياتي:</td></tr>
<tr><td>نقد حاصل از عمليات</td><td>(۸,۰۵۲,۴۴۳)</td><td>(۱۳,۰۹۱,۹۷۰)</td><td>(۳۳,۰۹۸,۲۷۹)</td><td>۳۸</td></tr>
<tr><td>پرداخت\u200cهاي نقدي بابت ماليات بر درآمد</td><td>(۲۲,۷۲۷)</td><td>۰</td><td>(۲۷۲,۷۸۴)</td><td>--</td></tr>
</table>
<table>
<tr><th>شرح</th><th>سرمايه</th><th>افزايش سرمايه در جريان</th><th>صرف سهام</th></tr>
<tr><td>مانده در ۱۴۰۴/۰۱/۰۱</td><td>۵۵,۷۲۷,۹۷۲</td><td>۰</td><td>۰</td></tr>
</table>
</div></body></html></body></html>
"""

EMPTY_REPORT = "<html><head></head><body><div><hr><h3>گزارش فعالیت ماهانه</h3><hr><br><head></head><body></body></div></body></html>"


class NumberTests(TestCase):
    def test_numbers(self):
        self.assertEqual(parse_number("۳۸,۲۳۱,۱۳۳"), Decimal("38231133"))
        self.assertEqual(parse_number("(۲۱,۰۶۵,۶۱۲)"), Decimal("-21065612"))
        self.assertEqual(parse_number("۰"), Decimal("0"))
        self.assertEqual(parse_number("۱۲٫۵"), Decimal("12.5"))
        self.assertIsNone(parse_number("--"))
        self.assertIsNone(parse_number(""))
        self.assertIsNone(parse_number("abc"))

    def test_squash_ignores_zwnj_and_soft_hyphen(self):
        self.assertEqual(squash("جريان\u00adهاي نقدي"), squash("جریان‌های نقدی"))


class ParseHtmlTests(TestCase):
    def setUp(self):
        self.tables = parse_html_excel(HTML)

    def test_kinds_in_order(self):
        self.assertEqual(
            [t["kind"] for t in self.tables],
            ["income", "explanation", "comprehensive", "balance", "cashflow", "equity"],
        )

    def test_income_lines(self):
        lines = self.tables[0]["lines"]
        self.assertEqual(len(lines), 2)           # section row and audit row are not lines
        a, b = lines
        self.assertEqual(a["label_key"], squash("درآمدهای عملیاتی"))
        self.assertEqual((a["v1"], a["v2"], a["v3"], a["pct_change"]), (Decimal("38231133"), Decimal("36259588"), Decimal("103098705"), Decimal("5")))
        self.assertEqual(a["section"], "عملیات در حال تداوم:")
        self.assertEqual(b["v1"], Decimal("-21065612"))

    def test_comprehensive_detected_by_content(self):
        t = self.tables[2]
        self.assertEqual(t["heading"], "")
        self.assertIsNone(t["lines"][0]["pct_change"])  # '--'

    def test_balance_and_cashflow(self):
        bal = self.tables[3]["lines"][0]
        self.assertEqual(squash(bal["section"]), squash("دارایی‌های غیرجاری"))
        self.assertEqual(bal["v3"], Decimal("58668485"))
        cf = self.tables[4]["lines"]
        self.assertEqual(cf[0]["v1"], Decimal("-8052443"))
        self.assertIsNone(cf[1]["pct_change"])

    def test_equity_kept_raw_only(self):
        t = self.tables[5]
        self.assertEqual(t["lines"], [])
        self.assertEqual(len(t["rows"]), 2)

    def test_empty_report_has_no_tables(self):
        self.assertEqual(parse_html_excel(EMPTY_REPORT), [])

    def test_classify_by_heading(self):
        self.assertEqual(classify("ترازنامه", [["x"]]), "balance")


class ParseLetterTests(TestCase):
    def make_letter(self, content: bytes):
        l = Letter.objects.create(
            tracing_no=1, symbol="x", company_name="x", title="t", published_at="2026-12-03T10:00:00Z", raw={}
        )
        l.excel_file.save("1.html", ContentFile(content), save=True)
        return l

    def test_parse_letter_idempotent(self):
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d):
            l = self.make_letter(HTML.encode("utf-8"))
            r = parse_letter(l)
            self.assertEqual(r["tables"], 6)
            self.assertEqual(r["lines"], 2 + 2 + 1 + 2)  # income, comprehensive(1 line + section), balance, cashflow
            r2 = parse_letter(l)
            self.assertEqual(StatementTable.objects.count(), 6)
            self.assertEqual(StatementLine.objects.count(), r2["lines"])
            l.refresh_from_db()
            self.assertIsNotNone(l.parsed_at)

    def test_empty_report_is_not_marked_parsed(self):
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d):
            l = self.make_letter(EMPTY_REPORT.encode("utf-8"))
            with self.assertRaises(EmptyReportError):
                parse_letter(l)
            l.refresh_from_db()
            self.assertIsNone(l.parsed_at)
            self.assertNotEqual(l.detail_status, "done")

    def test_empty_file_is_not_marked_parsed(self):
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d):
            l = self.make_letter(b"")
            with self.assertRaises(EmptyReportError):
                parse_letter(l)
            l.refresh_from_db()
            self.assertIsNone(l.parsed_at)


class RealWorldQuirksTests(TestCase):
    """Quirks seen in real files: explanation rows stretched with colspan, invisible RTL marks,
    consolidated + standalone statements in one file."""

    def test_explanation_with_colspan_is_explanation(self):
        html = '<table><tr><td colspan="5">دلایل تغییرات اطلاعات واقعی</td></tr><tr><td colspan="5">رشد سود</td></tr></table>'
        self.assertEqual(parse_html_excel(html)[0]["kind"], "explanation")

    def test_bidi_marks_do_not_change_key(self):
        self.assertEqual(squash("هزینه\u200f های فروش"), squash("هزینه های\u200e فروش").replace("هزینههایفروش", "هزینههایفروش"))
        self.assertEqual(squash("هزینه\u200f های فروش"), "هزینههایفروش")

    def test_consolidated_flag_from_heading(self):
        html = f"<h3>صورت سود و زيان تلفیقی</h3><table>{HEAD}{AUD}<tr><td>درآمدهاي عملياتي</td><td>۱</td><td>۲</td><td>۳</td><td>۴</td></tr></table>" \
               f"<h3>صورت سود و زيان</h3><table>{HEAD}{AUD}<tr><td>درآمدهاي عملياتي</td><td>۵</td><td>۶</td><td>۷</td><td>۸</td></tr></table>"
        a, b = parse_html_excel(html)
        self.assertTrue(a["is_consolidated"])
        self.assertFalse(b["is_consolidated"])
        self.assertEqual(a["lines"][0]["v1"], Decimal("1"))
        self.assertEqual(b["lines"][0]["v1"], Decimal("5"))


class MoreKindsTests(TestCase):
    def test_style_text_is_ignored(self):
        html = "<table><tr><td><style>.label { font-size: 8pt; }</style>اطلاعات نمای</td></tr></table>"
        self.assertEqual(parse_html_excel(html)[0]["rows"], [["اطلاعات نمای"]])

    def test_board_subsidiaries_sales_kinds(self):
        board = "<table><tr><td>نام عضو حقیقی یا حقوقی قدیم هیئت مدیره</td><td>سمت</td></tr><tr><td>الف</td><td>رئیس</td></tr></table>"
        subs = "<table><tr><td>نماد شرکت</td><td>نام شرکت</td></tr><tr><td>خکاوه1</td><td>خدمات فنی</td></tr></table>"
        sales = "<table><tr><td>نوع گروه یا محصول</td><td>واحد</td><td>واقعی</td></tr><tr><td>کامیونت</td><td>دستگاه</td><td>118</td></tr></table>"
        kinds = [t["kind"] for t in parse_html_excel(board + subs + sales)]
        self.assertEqual(kinds, ["board", "subsidiaries", "sales_stats"])


class UnitTests(TestCase):
    def test_detect_million_rials(self):
        html = "<div>x</div><td>کلیه مبالغ درج شده به میلیون ریال می باشد</td><td>واحد</td><td>میلیون ریال</td>"
        self.assertEqual(detect_unit(html), ("میلیون ریال", 1_000_000))

    def test_detect_plain_rials_and_toman(self):
        self.assertEqual(detect_unit("<p>کلیه مبالغ به ریال است</p>"), ("ریال", 1))
        self.assertEqual(detect_unit("<p>کلیه مبالغ به هزار تومان است</p>"), ("هزار تومان", 10_000))

    def test_sales_unit_column_is_not_the_statement_unit(self):
        self.assertEqual(detect_unit("<td>کامیونت</td><td>میلیون ریال</td><td>15,520,874</td>"), ("", None))

    def test_header_only_board_table_continues(self):
        head = "<table><tr><td>نام عضو حقیقی یا حقوقی قدیم هیئت مدیره</td><td>سمت</td></tr></table>"
        body = "<table><tr><td>الف</td><td>رئیس</td></tr></table>"
        self.assertEqual([t["kind"] for t in parse_html_excel(head + body)], ["board", "board"])

    def test_parse_letter_stores_unit(self):
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d):
            l = Letter.objects.create(tracing_no=2, symbol="x", company_name="x", title="t", published_at="2026-12-03T10:00:00Z", raw={})
            l.excel_file.save("2.html", ContentFile((HTML + "<td>کلیه مبالغ درج شده به میلیون ریال می باشد</td>").encode()), save=True)
            self.assertEqual(parse_letter(l)["unit"], "میلیون ریال")
            l.refresh_from_db()
            self.assertEqual(l.unit_rials, 1_000_000)


class NonFiniteTests(TestCase):
    def test_infinity_and_nan_are_none(self):
        for bad in ("Infinity", "-Infinity", "NaN", "inf", "(Infinity)", "1" + "0" * 30):
            self.assertIsNone(parse_number(bad), bad)

    def test_line_with_infinity_pct_is_kept(self):
        html = f"<h3>صورت سود و زيان</h3><table>{HEAD}<tr><td>درآمدهاي عملياتي</td><td>۱۰</td><td>۰</td><td>۵</td><td>-Infinity</td></tr></table>"
        line = parse_html_excel(html)[0]["lines"][0]
        self.assertEqual(line["v1"], Decimal("10"))
        self.assertIsNone(line["pct_change"])


class LabelStatsCommandTests(TestCase):
    def test_runs_and_counts_letters(self):
        from io import StringIO

        from django.core.management import call_command

        from letters.models import StatementTable

        for no in (11, 12):
            l = Letter.objects.create(tracing_no=no, symbol="x", company_name="x", title="t", published_at="2026-12-03T10:00:00Z", raw={})
            t = StatementTable.objects.create(letter=l, order=0, kind="income", rows=[])
            StatementLine.objects.create(table=t, letter=l, kind="income", order=0, label="درآمدهای عملیاتی", label_key="درآمدهایعملیاتی")
        out = StringIO()
        call_command("label_stats", "--kind", "income", stdout=out)
        self.assertIn("2/2", out.getvalue())


class AuditStatusTests(TestCase):
    def test_audit_status_per_column(self):
        aud = "<tr><td>حسابرسی نشده</td><td>حسابرسی شده</td><td>حسابرسی شده</td></tr>"  # header 'شرح' spans two rows
        html = f"<h3>صورت سود و زيان تلفیقی</h3><table>{HEAD}{aud}<tr><td>درآمدهاي عملياتي</td><td>۱</td><td>۲</td><td>۳</td><td>۴</td></tr></table>"
        t = parse_html_excel(html)[0]
        self.assertEqual(t["audit"], ["unaudited", "audited", "audited"])
        self.assertEqual(len(t["lines"]), 1)

    def test_audit_status_with_blank_label_cell(self):
        t = parse_html_excel(f"<table>{HEAD}{AUD}<tr><td>درآمدهاي عملياتي</td><td>۱</td><td>۲</td><td>۳</td><td>۴</td></tr></table>")[0]
        self.assertEqual(t["audit"], ["audited"] * 3)

    def test_no_audit_row(self):
        t = parse_html_excel(f"<table>{HEAD}<tr><td>درآمدهاي عملياتي</td><td>۱</td><td>۲</td><td>۳</td><td>۴</td></tr></table>")[0]
        self.assertEqual(t["audit"], [])


class TwoSidedBalanceTests(TestCase):
    def test_insurer_two_sided_balance_sheet(self):
        # Shape of البرز's real balance sheet (verified 2026-12-30): assets in
        # columns 0-3, liabilities/equity in columns 4-7, no 'شرح' header.
        html = """<h3>ترازنامه</h3><table>
        <tr><th>دارایی‌ها</th><th>پایان عملکرد واقعی منتهی به 1404/12/29</th><th>1403/12/30</th><th>درصد تغییرات</th>
            <th>بدهی‌ها و حقوق مالکانه</th><th>پایان عملکرد واقعی منتهی به 1404/12/29</th><th>1403/12/30</th><th>درصد تغییرات</th></tr>
        <tr><td>دارایی‌ها</td><td></td><td></td><td></td><td>بدهی‌ها</td><td></td><td></td><td></td></tr>
        <tr><td>موجودی نقد</td><td>42,269,588</td><td>11,816,332</td><td>258</td>
            <td>جمع بدهی ها</td><td>518,432,546</td><td>292,085,172</td><td>77</td></tr>
        <tr><td></td><td></td><td></td><td></td><td>حقوق مالکانه</td><td></td><td></td><td></td></tr>
        <tr><td>جمع دارایی‌ها</td><td>696,473,672</td><td>422,135,822</td><td>65</td>
            <td>جمع حقوق مالکانه</td><td>178,041,126</td><td>130,050,650</td><td>37</td></tr>
        </table>"""
        t = parse_html_excel(html)[0]
        self.assertEqual(t["kind"], "balance")
        by_key = {ln["label_key"]: ln for ln in t["lines"]}
        self.assertEqual(by_key["موجودینقد"]["v1"], Decimal("42269588"))
        self.assertEqual(by_key["جمعداراییها"]["v1"], Decimal("696473672"))
        self.assertEqual(by_key["جمعبدهیها"]["v1"], Decimal("518432546"))
        self.assertEqual(by_key["جمعحقوقمالکانه"]["v2"], Decimal("130050650"))
        self.assertNotIn("داراییها", by_key)   # section headings are not lines
        self.assertNotIn("حقوقمالکانه", by_key)


class FundHeadingTests(TestCase):
    def test_fund_net_assets_statement_is_balance(self):
        self.assertEqual(classify("صورت خالص دارایی ها", [["شرح"]]), "balance")
        self.assertNotEqual(classify("صورت گردش خالص دارایی‌ها", [["شرح"]]), "balance")


class CashflowHeadingTests(TestCase):
    def test_both_cashflow_headings(self):
        self.assertEqual(classify("جریان وجوه نقد", [["x"]]), "cashflow")
        self.assertEqual(classify("صورت جریان های نقدی تلفیقی", [["x"]]), "cashflow")

    def test_portfolio_headings_are_not_cashflow(self):
        self.assertEqual(classify("درآمد سود سهام محقق شده", [["x", "y"]]), "other")
