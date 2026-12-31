from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from letters.audit import coverage_audit
from letters.excel_html import squash
from letters.models import FinancialSnapshot, Letter, StatementLine, StatementTable, SyncState


class CoverageAuditTests(TestCase):
    def setUp(self):
        letter = Letter.objects.create(
            tracing_no=1, symbol="نمونه", company_name="x", title="t", letter_code="ن-10",
            published_at="2026-12-29T10:00:00Z", raw={}, has_excel=True, parsed_at="2026-12-29T11:00:00Z",
        )
        letter.excel_file.name = "excel/1.html"
        letter.save(update_fields=["excel_file"])
        FinancialSnapshot.objects.create(
            letter=letter, symbol="نمونه", published_at=letter.published_at, period_months=12, is_consolidated=False,
            period_end_jalali="1405/06/31", entity_type="operating",
            revenue=Decimal(100), net_income=Decimal(10),
        )
        table = StatementTable.objects.create(letter=letter, order=0, kind="income", rows=[])
        StatementLine.objects.create(
            table=table, letter=letter, kind="income", order=0,
            label="برچسب ناشناخته", label_key=squash("برچسب ناشناخته"), v1=Decimal(1),
        )
        StatementLine.objects.create(
            table=table, letter=letter, kind="income", order=1,
            label="درآمدهای عملیاتی", label_key=squash("درآمدهای عملیاتی"), v1=Decimal(100),
        )

    def test_audit_counts(self):
        a = coverage_audit()
        self.assertEqual(a["letters_total"], 1)
        self.assertFalse(a["gap_pending"])
        self.assertEqual((a["selected_letters"], a["selected_downloaded"], a["selected_parsed"]), (1, 1, 1))
        self.assertEqual(a["snapshots_by_entity"]["operating"]["total"], 1)
        self.assertEqual(a["snapshots_by_entity"]["operating"]["equity_missing"], 1)
        self.assertEqual(a["latest_snapshot_missing"], [])
        self.assertEqual(a["unknown_income_labels"], [{"label": "برچسب ناشناخته", "count": 1}])

    def test_audit_reports_gap_state(self):
        SyncState.objects.create(id=1, gap_pending=True, resume_page=49)
        a = coverage_audit()
        self.assertTrue(a["gap_pending"])
        self.assertEqual(a["resume_page"], 49)

    def test_command_prints(self):
        out = StringIO()
        call_command("coverage_audit", stdout=out)
        self.assertIn("letters: 1", out.getvalue())
        self.assertIn("برچسب ناشناخته", out.getvalue())
