from decimal import Decimal

from django.test import TestCase

from letters.excel_html import parse_html_excel


class RowspanTests(TestCase):
    def test_spanning_header_cells_leave_placeholders_below(self):
        # real shape: 4 label columns span two header rows, the groups below them carry the sub-headers
        html = (
            '<table><tr><td rowspan="2">نوع کالا</td><td rowspan="2">واحد</td><td colspan="2">گروه</td></tr>'
            "<tr><td>تعداد</td><td>مبلغ</td></tr>"
            "<tr><td>الف</td><td>عدد</td><td>1</td><td>2</td></tr></table>"
        )
        rows = parse_html_excel(html)[0]["rows"]
        self.assertEqual(rows[0], ["نوع کالا", "واحد", "گروه", ""])
        self.assertEqual(rows[1], ["", "", "تعداد", "مبلغ"])
        self.assertEqual([len(r) for r in rows], [4, 4, 4])

    def test_trailing_rowspan_column_is_padded(self):
        html = '<table><tr><th rowspan="2">شرح</th><th>دوره</th><th rowspan="2">درصد تغییر</th></tr><tr><td>حسابرسی شده</td></tr></table>'
        rows = parse_html_excel(html)[0]["rows"]
        self.assertEqual(rows[1], ["", "حسابرسی شده", ""])

    def test_rowspan_three_rows(self):
        html = '<table><tr><td rowspan="3">x</td><td>a</td></tr><tr><td>b</td></tr><tr><td>c</td></tr><tr><td>d</td></tr></table>'
        rows = parse_html_excel(html)[0]["rows"]
        self.assertEqual(rows, [["x", "a"], ["", "b"], ["", "c"], ["d"]])

    def test_bad_or_zero_rowspan_is_ignored(self):
        html = '<table><tr><td rowspan="0">x</td><td rowspan="abc">y</td></tr><tr><td>z</td></tr></table>'
        self.assertEqual(parse_html_excel(html)[0]["rows"], [["x", "y"], ["z"]])

    def test_statement_with_spanning_headers_still_parses_audit_and_lines(self):
        # real income-statement shape: «شرح» and «درصد تغییر» span the header and the audit-status row
        html = (
            "<h3>صورت سود و زيان</h3><table>"
            '<tr><th rowspan="2">شرح</th><th>دوره منتهي به ۱۴۰۵/۰۶/۳۱</th><th>تجديد ارائه شده دوره منتهي به ۱۴۰۴/۰۶/۳۱</th>'
            '<th>تجديد ارائه شده دوره منتهي به ۱۴۰۴/۱۲/۲۹</th><th rowspan="2">درصد تغيير</th></tr>'
            "<tr><td>حسابرسی شده</td><td>حسابرسی شده</td><td>حسابرسی نشده</td></tr>"
            "<tr><td>درآمدهاي عملياتي</td><td>۱۰۰</td><td>۵۰</td><td>۸۰</td><td>۱۰۰</td></tr></table>"
        )
        t = parse_html_excel(html)[0]
        self.assertEqual(t["kind"], "income")
        self.assertEqual(t["audit"], ["audited", "audited", "unaudited"])
        self.assertEqual(len(t["lines"]), 1)
        line = t["lines"][0]
        self.assertEqual((line["v1"], line["v2"], line["v3"], line["pct_change"]), (Decimal(100), Decimal(50), Decimal(80), Decimal(100)))
