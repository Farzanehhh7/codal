import json
from pathlib import Path

from django.test import TestCase

from letters.models import Letter
from letters.parsing import extract_serial, item_to_fields, norm, parse_jalali_dt, parse_title
from letters.services import store_items, sync_latest

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "sample_page.json"


def load():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


class ParsingTests(TestCase):
    def test_norm_digits_and_letter_code(self):
        self.assertEqual(norm("ن-۱۰"), "ن-10")

    def test_jalali_datetime(self):
        dt = parse_jalali_dt("۱۴۰۵/۰۹/۱۲ ۱۴:۱۲:۱۰")
        self.assertEqual((dt.year, dt.month, dt.day), (2026, 12, 3))  # 1405/09/12
        self.assertEqual((dt.hour, dt.minute, dt.second), (14, 12, 10))
        self.assertEqual(str(dt.tzinfo), "Asia/Tehran")

    def test_extract_serial(self):
        url = "/Reports/Decision.aspx?LetterSerial=JQIHg7XRyPJiQQQaQQQdvZD5ZLpw%3d%3d&rt=5&let=6"
        self.assertEqual(extract_serial(url), "JQIHg7XRyPJiQQQaQQQdvZD5ZLpw==")

    def test_title_audited_consolidated(self):
        r = parse_title("اطلاعات و صورت‌های مالی میاندوره‌ای تلفیقی دوره ۶ ماهه منتهی به  ۱۴۰۵/۰۶/۳۱ (حسابرسی شده)")
        self.assertTrue(r["is_consolidated"])
        self.assertIs(r["is_audited"], True)
        self.assertEqual(r["period_months"], 6)
        self.assertEqual(r["period_end_jalali"], "1405/06/31")

    def test_title_not_audited(self):
        r = parse_title("... دوره ۶ ماهه منتهی به ۱۴۰۵/۰۶/۳۱ (حسابرسی نشده)")
        self.assertIs(r["is_audited"], False)

    def test_title_amendment(self):
        r = parse_title("گزارش فعالیت ماهانه دوره ۱ ماهه منتهی به  ۱۴۰۵/۰۸/۳۰(اصلاحیه)")
        self.assertTrue(r["is_amendment"])
        self.assertEqual(r["period_months"], 1)

    def test_item_without_period(self):
        f = item_to_fields(load()["Letters"][2])  # board change
        self.assertIsNone(f["period_months"])
        self.assertEqual(f["letter_code"], "ن-45")


class StoreTests(TestCase):
    def test_store_and_idempotent(self):
        items = load()["Letters"]
        self.assertEqual(store_items(items), 5)
        self.assertEqual(Letter.objects.count(), 5)
        self.assertEqual(store_items(items), 0)       # second run: no duplicates
        self.assertEqual(Letter.objects.count(), 5)

    def test_fund_with_empty_code(self):
        store_items(load()["Letters"])
        fund = Letter.objects.get(tracing_no=1650634)
        self.assertEqual(fund.letter_code, "")

    def test_sync_stops_after_empty_pages(self):
        data = load()

        class FakeClient:
            calls = 0
            def fetch_page(self, page, **kw):
                self.calls += 1
                return data  # same page forever

        c = FakeClient()
        result = sync_latest(c, max_pages=10, stop_after_empty_pages=2)
        self.assertEqual(result["new"], 5)
        self.assertEqual(c.calls, 3)  # page1 new, page2 empty, page3 empty -> stop


class SubjectAndPeriodTests(TestCase):
    def test_subsidiary_statements_are_detected(self):
        r = parse_title("اطلاعات و صورت‌های مالی میاندوره‌ای  دوره ۶ ماهه منتهی به  ۱۴۰۵/۰۶/۳۱ (حسابرسی شده) (شرکت نوردولوله پروفیل سپاهان)")
        self.assertEqual(r["subject_company"], "شرکت نوردولوله پروفیل سپاهان")
        self.assertIs(r["is_audited"], True)

    def test_own_statements_have_no_subject(self):
        r = parse_title("اطلاعات و صورت‌های مالی میاندوره‌ای تلفیقی دوره ۶ ماهه منتهی به  ۱۴۰۵/۰۶/۳۱ (حسابرسی شده)")
        self.assertEqual(r["subject_company"], "")

    def test_non_statement_titles_never_get_a_subject(self):
        r = parse_title("افشای اطلاعات بااهمیت - (سایر اطلاعات بااهمیت - تعهدپذیره نویسی) منتهی به سال مالی ۱۴۰۵/۱۲/۲۹")
        self.assertEqual(r["subject_company"], "")

    def test_amendment_parenthesis_is_not_a_subject(self):
        self.assertEqual(parse_title("اطلاعات و صورت‌های مالی سالانه (اصلاحیه)")["subject_company"], "")

    def test_annual_title_gives_12_months(self):
        r = parse_title("اطلاعات و صورت‌های مالی سال مالی منتهی به ۱۴۰۵/۰۶/۳۱ (حسابرسی شده)")
        self.assertEqual((r["period_months"], r["period_end_jalali"]), (12, "1405/06/31"))


class AnnualSubjectTests(TestCase):
    def test_annual_title_of_subsidiary(self):
        r = parse_title("صورت‌های مالی سال مالی منتهی به ۱۴۰۵/۰۶/۳۱ (حسابرسی شده) (شرکت زیرمجموعه الف)")
        self.assertEqual(r["subject_company"], "شرکت زیرمجموعه الف")
        self.assertEqual(r["period_months"], 12)
