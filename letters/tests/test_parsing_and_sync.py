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

    def test_title_non_consolidated_is_not_consolidated(self):
        r = parse_title("اطلاعات و صورت‌های مالی میاندوره‌ای غیرتلفیقی دوره ۶ ماهه منتهی به ۱۴۰۵/۰۶/۳۱ (حسابرسی نشده)")
        self.assertFalse(r["is_consolidated"])
        self.assertIs(r["is_audited"], False)

    def test_title_both_scopes_counts_as_consolidated(self):
        r = parse_title("اطلاعات و صورت‌های مالی تلفیقی و غیرتلفیقی دوره ۶ ماهه منتهی به ۱۴۰۵/۰۶/۳۱")
        self.assertTrue(r["is_consolidated"])

    def test_title_audited_zwnj_forms(self):
        self.assertIs(parse_title("صورت‌های مالی (حسابرسی‌شده)")["is_audited"], True)
        self.assertIs(parse_title("صورت‌های مالی (حسابرسی‌نشده)")["is_audited"], False)
        self.assertIs(parse_title("صورت‌های مالی (حسابرسی شده)")["is_audited"], True)
        self.assertIs(parse_title("صورت‌های مالی (حسابرسی نشده)")["is_audited"], False)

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
        self.assertEqual(store_items(items), {"new": 5, "updated": 0, "skipped": 0, "failed": 0})
        self.assertEqual(Letter.objects.count(), 5)
        # second run: no duplicates, nothing changed
        self.assertEqual(store_items(items), {"new": 0, "updated": 0, "skipped": 5, "failed": 0})
        self.assertEqual(Letter.objects.count(), 5)

    def test_existing_letter_is_updated_when_excel_appears(self):
        item = dict(load()["Letters"][2])              # board change, no Excel at first
        store_items([item])
        letter = Letter.objects.get(tracing_no=item["TracingNo"])
        letter.detail_status = letter.download_status = letter.parse_status = "skipped"
        letter.save()
        item = {**item, "HasExcel": True, "ExcelUrl": "https://excel.codal.ir/new", "Title": item["Title"] + " (اصلاحیه)"}
        self.assertEqual(store_items([item]), {"new": 0, "updated": 1, "skipped": 0, "failed": 0})
        letter.refresh_from_db()
        self.assertTrue(letter.has_excel)
        self.assertEqual(letter.excel_url, "https://excel.codal.ir/new")
        self.assertTrue(letter.is_amendment)
        # the new file must go through download+parse instead of staying skipped
        self.assertEqual(
            (letter.detail_status, letter.download_status, letter.parse_status),
            ("pending", "pending", "pending"),
        )

    def test_changed_excel_url_resets_a_done_letter(self):
        item = load()["Letters"][0]
        store_items([item])
        letter = Letter.objects.get(tracing_no=item["TracingNo"])
        letter.detail_status, letter.download_status, letter.parse_status = "done", "downloaded", "done"
        letter.save()
        counts = store_items([{**item, "ExcelUrl": "https://excel.codal.ir/changed"}])
        self.assertEqual(counts["updated"], 1)
        letter.refresh_from_db()
        self.assertEqual(letter.detail_status, "pending")
        self.assertEqual(letter.download_status, "pending")

    def test_title_only_update_keeps_done_status(self):
        item = load()["Letters"][0]
        store_items([item])
        letter = Letter.objects.get(tracing_no=item["TracingNo"])
        letter.detail_status, letter.download_status, letter.parse_status = "done", "downloaded", "done"
        letter.save()
        store_items([{**item, "Title": item["Title"].replace("تلفیقی", "غیرتلفیقی")}])
        letter.refresh_from_db()
        self.assertFalse(letter.is_consolidated)
        self.assertEqual(letter.detail_status, "done")

    def test_duplicate_in_batch_is_counted_once(self):
        item = load()["Letters"][0]
        counts = store_items([item, dict(item), {**item, "Title": item["Title"] + " (اصلاحیه)"}])
        self.assertEqual(counts, {"new": 1, "updated": 0, "skipped": 2, "failed": 0})
        self.assertEqual(Letter.objects.count(), 1)
        self.assertTrue(Letter.objects.get().is_amendment)   # last copy wins

    def test_bad_items_do_not_sink_the_batch(self):
        good = load()["Letters"][0]
        bad_date = {**load()["Letters"][1], "PublishDateTime": "not-a-date"}
        with self.assertLogs("letters.services", "ERROR"):
            counts = store_items([{"Symbol": "x"}, bad_date, good, "junk"])
        self.assertEqual(counts, {"new": 1, "updated": 0, "skipped": 0, "failed": 3})
        self.assertEqual(Letter.objects.count(), 1)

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
        self.assertEqual(result["skipped"], 10)
        self.assertEqual(c.calls, 3)  # page1 new, page2 empty, page3 empty -> stop
        self.assertTrue(result["caught_up"])
        self.assertFalse(result["gap_suspected"])

    def _page_client(self, n_pages):
        base = load()["Letters"][0]

        class FakeClient:
            calls = 0
            def fetch_page(self, page, **kw):
                self.calls += 1
                if page > n_pages:
                    return {"Letters": []}
                return {"Letters": [{**base, "TracingNo": 900000 + page}]}

        return FakeClient()

    def test_sync_extends_past_budget_to_close_gap(self):
        # 4 pages of new letters but a budget of 2: stopping at 2 would skip pages 3-4 forever.
        c = self._page_client(4)
        with self.assertLogs("letters.services", "WARNING"):
            result = sync_latest(c, max_pages=2, stop_after_empty_pages=2)
        self.assertEqual(result["new"], 4)
        self.assertTrue(result["caught_up"])
        self.assertFalse(result["gap_suspected"])
        self.assertEqual(Letter.objects.count(), 4)

    def test_sync_flags_gap_at_hard_cap(self):
        c = self._page_client(99)
        with self.assertLogs("letters.services", "ERROR"):
            result = sync_latest(c, max_pages=2, stop_after_empty_pages=2, hard_max_pages=3)
        self.assertEqual(result["pages"], 3)
        self.assertTrue(result["gap_suspected"])
        self.assertFalse(result["caught_up"])
        from letters.models import SyncState
        state = SyncState.objects.get(id=1)
        self.assertTrue(state.gap_pending)
        self.assertEqual(state.resume_page, 2)   # last page 3, resume with one page of overlap

    def test_sync_resumes_at_gap_page(self):
        from letters.models import SyncState
        SyncState.objects.create(id=1, gap_pending=True, resume_page=3)
        seen = []
        base = load()["Letters"][0]

        class FakeClient:
            def fetch_page(self, page, **kw):
                seen.append(page)
                if page > 4:
                    return {"Letters": []}
                return {"Letters": [{**base, "TracingNo": 910000 + page}]}

        with self.assertLogs("letters.services", "WARNING"):
            result = sync_latest(FakeClient(), max_pages=2, stop_after_empty_pages=2)
        self.assertEqual(seen[0], 3)   # resumes at the gap, not at the newest page
        self.assertTrue(result["caught_up"])
        state = SyncState.objects.get(id=1)
        self.assertFalse(state.gap_pending)
        self.assertEqual(state.resume_page, 1)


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
