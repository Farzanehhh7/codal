from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from letters.content_report import build_content_report, fa_num
from letters.models import FinancialSnapshot, Letter

D = Decimal
_no = 0


def snap(symbol, revenue, net, margin, published_days_ago=0, rev_growth=None,
         net_growth=None, consolidated=False):
    global _no
    _no += 1
    published = timezone.now() - timezone.timedelta(days=published_days_ago)
    letter = Letter.objects.create(
        tracing_no=_no, symbol=symbol, company_name="x", title="t",
        published_at=published, raw={})
    return FinancialSnapshot.objects.create(
        letter=letter, is_consolidated=consolidated, symbol=symbol,
        published_at=published, period_months=6, period_end_jalali="1405/06/31",
        entity_type="operating", revenue=D(revenue), net_income=D(net),
        net_margin=D(margin), revenue_growth=rev_growth, net_income_growth=net_growth)


class ContentReportTests(TestCase):
    def setUp(self):
        snap("بزرگ", 5_000_000, 1_000_000, "0.2", published_days_ago=1,
             rev_growth=D("0.5"), net_growth=D("0.25"))
        snap("ریز", 10_000, 9_000, "0.9")                      # margin king, tiny revenue
        snap("بدون‌رشد", 2_000_000, 100_000, "0.05", published_days_ago=2)

    def test_header_coverage_and_disclaimer(self):
        text = build_content_report()
        self.assertIn("نه توصیه خرید یا فروش", text)
        self.assertIn("۳ نماد", text)
        self.assertIn("میلیون ریال", text)

    def test_recent_section_persian_numbers(self):
        text = build_content_report()
        self.assertIn("۵٬۰۰۰٬۰۰۰", text)
        self.assertIn("۲۰٫۰٪", text)

    def test_margin_ranking_excludes_tiny_revenue(self):
        text = build_content_report(min_revenue=D(1_000_000))
        section = text.split("بالاترین حاشیه سود خالص")[1].split("##")[0]
        self.assertIn("بزرگ", section)
        self.assertNotIn("ریز", section)
        # threshold is adjustable
        text2 = build_content_report(min_revenue=D(1))
        section2 = text2.split("بالاترین حاشیه سود خالص")[1].split("##")[0]
        self.assertIn("ریز", section2)

    def test_growth_and_missing_growth_is_explicit(self):
        text = build_content_report()
        self.assertIn("۵۰٫۰٪", text)
        self.assertIn("ناموجود است", text)
        self.assertIn("بدون‌رشد", text.split("ناموجود است")[1])

    def test_pe_section_flags_suspicious_and_skips_nonpositive(self):
        fake = {
            "بزرگ": {"pe": D("4.5"), "close": D(1000), "capital_changed": True,
                     "unverified": False, "non_operating_profit": False,
                     "profit_jump": False, "stale_statements": False,
                     "stale_price": False, "base_market": False, "audited": True},
            "ریز": {"pe": D("-2"), "close": D(10)},
            "بدون‌رشد": None,
        }
        with patch("letters.content_report.valuation",
                   side_effect=lambda sym, cons: fake.get(sym)):
            text = build_content_report()
        section = text.split("ارزان‌ترین‌ها از نظر P/E")[1].split("##")[0]
        self.assertIn("بزرگ", section)
        self.assertIn("⚠ سرمایه بعد از پایان دوره تغییر کرده", section)
        self.assertNotIn("ریز", section)

    def test_command_writes_file_and_prints_path(self):
        with TemporaryDirectory() as td:
            out = Path(td) / "sub" / "report.md"
            buf = StringIO()
            call_command("content_report", output=str(out), stdout=buf)
            self.assertTrue(out.is_file())
            self.assertIn(str(out.resolve()), buf.getvalue())
            self.assertIn("گزارش داده بورس", out.read_text(encoding="utf-8"))

    def test_fa_num(self):
        self.assertEqual(fa_num(D(1234567)), "۱٬۲۳۴٬۵۶۷")
        self.assertEqual(fa_num(None), "ناموجود")


class TransparentHeaderTests(TestCase):
    def test_header_and_sections_state_their_own_counts(self):
        from letters.content_report import build_content_report
        report = build_content_report()
        self.assertIn("نماد دارای اسنپ‌شات", report)
        self.assertIn("عدد پوشش بالا کل داده است", report)
        self.assertIn("شرط این بخش را دارند", report)
        self.assertIn("P/E مثبت قابل محاسبه دارند", report)
