import os
import tempfile
from decimal import Decimal

from django.core.management import call_command
from django.test import TestCase
from openpyxl import load_workbook

from letters.models import FinancialSnapshot, Letter


def mk(no, symbol="شنمونه", published="2026-12-03T10:00:00Z", **kw):
    l = Letter.objects.create(
        tracing_no=no, symbol=symbol, company_name="شرکت نمونه", title="t", published_at=published,
        raw={}, url=f"/Reports/Decision.aspx?LetterSerial=abc{no}", subject_company=kw.get("subject_company", ""),
    )
    defaults = dict(
        letter=l, is_consolidated=True, symbol=symbol, published_at=published, period_months=6,
        period_end_jalali="1405/06/31", entity_type="operating", revenue=Decimal(1000), net_income=Decimal(100),
        gross_margin=Decimal("0.4"), current_audited=True,
    )
    defaults.update(kw)
    return FinancialSnapshot.objects.create(**defaults)


class ExportTests(TestCase):
    def run_export(self, *args):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "out.xlsx")
        call_command("export_metrics", "--out", path, *args)
        return load_workbook(path)

    def test_sheets_and_dedup(self):
        mk(1, published="2026-12-01T10:00:00Z")
        mk(2, published="2026-12-03T10:00:00Z")      # newer duplicate of the same key
        mk(3, symbol="دیگر")
        wb = self.run_export()
        self.assertEqual(wb.sheetnames, ["Latest", "All", "ReadMe"])
        self.assertEqual(wb["Latest"].max_row, 1 + 2)   # header + 2 unique keys
        self.assertEqual(wb["All"].max_row, 1 + 3)
        tracing = [r[0].value for r in wb["Latest"].iter_rows(min_row=2, min_col=34, max_col=34)]
        self.assertIn(2, tracing)
        self.assertNotIn(1, tracing)

    def test_values_formats_and_flags(self):
        mk(4, subject_company="شرکت زیرمجموعه", unit_assumed=True, current_audited=False, net_margin=Decimal("9"))
        ws = self.run_export()["Latest"]
        header = [c.value for c in ws[1]]
        row = {h: c for h, c in zip(header, ws[2])}
        self.assertEqual(row["Own statements"].value, "No")
        self.assertEqual(row["Statements of"].value, "شرکت زیرمجموعه")
        self.assertEqual(row["Current col. audited"].value, "No")
        self.assertEqual(row["Revenue (M rial)"].value, 1000.0)
        self.assertEqual(row["Gross margin"].number_format, "0.0%;(0.0%);-")
        self.assertEqual(row["Gross margin"].value, 0.4)
        self.assertEqual(row["Scope"].value, "تلفیقی")
        for f in ("sub-company statements", "unit assumed", "current period unaudited", "extreme ratio"):
            self.assertIn(f, row["Flags"].value)
        self.assertEqual(row["Revenue (M rial)"].font.name, "Arial")

    def test_only_own_filter(self):
        mk(5)
        mk(6, symbol="زیر", subject_company="شرکت الف")
        ws = self.run_export("--only-own")["Latest"]
        self.assertEqual(ws.max_row, 2)

    def test_empty_database_is_handled(self):
        d = tempfile.mkdtemp()
        call_command("export_metrics", "--out", os.path.join(d, "x.xlsx"))
        self.assertFalse(os.path.exists(os.path.join(d, "x.xlsx")))
