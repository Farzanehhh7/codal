import json
import tempfile
from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from letters import backfill
from letters.client import CodalRateLimited, CodalUnavailable
from letters.market_models import Instrument, SymbolMapping
from letters.models import Letter, StatementLine, StatementTable

FIX = Path(__file__).resolve().parent.parent / "fixtures" / "backfill_page.json"


class FakeCodal:
    """Returns the fixture page for page 1 and nothing after; IGNORES the Symbol filter on purpose (a filter Codal
    does not honour must not pollute our database)."""

    def __init__(self):
        self.calls, self.downloads = [], []

    def fetch_page(self, page, **extra):
        self.calls.append((page, extra))
        data = json.loads(FIX.read_text(encoding="utf-8"))
        if page > 1:
            data["Letters"] = []
        return data

    def download(self, url):
        self.downloads.append(url)
        return b"<html><body><table><tr><td>x</td></tr></table></body></html>"  # not empty_from_source


def add_line(letter):
    t = StatementTable.objects.create(letter=letter, order=0, kind="income", rows=[])
    StatementLine.objects.create(table=t, letter=letter, kind="income", order=0, label="x", label_key="x")


def since_all():
    return timezone.now() - timedelta(days=2000)


class BackfillSymbolTests(TestCase):
    def test_keeps_only_statement_letters_of_that_symbol(self):
        c = FakeCodal()
        res = backfill.backfill_symbol(c, "خکاوه", since_all())
        self.assertEqual(res, {"pages": 1, "found": 2, "new": 2, "updated": 0, "skipped": 0, "failed": 0})
        self.assertEqual(set(Letter.objects.values_list("tracing_no", flat=True)), {1649919, 1640001})
        self.assertEqual(c.calls[0], (1, {"Symbol": "خکاوه", "LetterType": "6"}))
        self.assertEqual(backfill.backfill_symbol(c, "خکاوه", since_all())["new"], 0)        # idempotent

    def test_filters_can_be_dropped_or_added(self):
        c = FakeCodal()
        backfill.backfill_symbol(c, "خکاوه", since_all(), letter_type="")
        self.assertEqual(c.calls[0][1], {"Symbol": "خکاوه"})
        backfill.backfill_symbol(c, "خکاوه", since_all(), reporting_type="1000003")
        self.assertEqual(c.calls[2][1], {"Symbol": "خکاوه", "LetterType": "6", "ReportingType": "1000003"})   # calls 0-1 were page 1 and the empty page 2

    def test_stops_once_a_page_reaches_back_past_the_cutoff(self):
        c = FakeCodal()
        res = backfill.backfill_symbol(c, "خکاوه", timezone.now() + timedelta(days=1))
        self.assertEqual((res["found"], res["new"], len(c.calls)), (0, 0, 1))

    def test_old_letters_outside_the_window_are_not_stored(self):
        c = FakeCodal()
        since = timezone.now() - timedelta(days=100)       # the 1405/02/10 letter (2026-04-30) is older than that, the 1405/09/12 one is not
        backfill.backfill_symbol(c, "خکاوه", since)
        self.assertEqual(set(Letter.objects.values_list("tracing_no", flat=True)), {1649919})


class DownloadTests(TestCase):
    def setUp(self):
        backfill.backfill_symbol(FakeCodal(), "خکاوه", since_all())

    def test_pending_letters_are_the_newest_periods_plus_the_newest_annual(self):
        self.assertEqual([l.tracing_no for l in backfill.pending_letters("خکاوه", since_all(), 1)], [1649919, 1640001])
        self.assertEqual([l.tracing_no for l in backfill.pending_letters("خکاوه", since_all(), 5)], [1649919, 1640001])

    def test_downloaded_periods_are_not_returned_again(self):
        Letter.objects.filter(tracing_no=1649919).update(detail_status="done")
        self.assertEqual([l.tracing_no for l in backfill.pending_letters("خکاوه", since_all(), 1)], [1640001])

    def test_download_and_parse(self):
        c = FakeCodal()
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d), mock.patch("letters.backfill.parse_letter") as pl:
            ok = backfill.download_and_parse(c, Letter.objects.get(tracing_no=1649919))
        self.assertTrue(ok)
        pl.assert_called_once()
        letter = Letter.objects.get(tracing_no=1649919)
        self.assertEqual(
            (letter.detail_status, letter.download_status, letter.parse_status),
            ("done", "downloaded", "done"),
        )

    def test_rate_limit_propagates_and_letter_stays_pending(self):
        class Limited(FakeCodal):
            def download(self, url):
                raise CodalRateLimited("429")
        with self.assertRaises(CodalRateLimited):
            backfill.download_and_parse(Limited(), Letter.objects.get(tracing_no=1649919))
        letter = Letter.objects.get(tracing_no=1649919)
        self.assertEqual(letter.detail_status, "pending")
        self.assertEqual(letter.download_attempts, 0)   # transient errors consume no attempt

    def test_unavailable_propagates_and_letter_stays_pending(self):
        class Down(FakeCodal):
            def download(self, url):
                raise CodalUnavailable("timeout")
        with self.assertRaises(CodalUnavailable):
            backfill.download_and_parse(Down(), Letter.objects.get(tracing_no=1649919))
        letter = Letter.objects.get(tracing_no=1649919)
        self.assertEqual((letter.detail_status, letter.download_status), ("pending", "pending"))
        self.assertEqual(letter.download_attempts, 0)
        self.assertIn("CodalUnavailable", letter.last_error)

    def test_failed_parse_is_retryable_not_done(self):
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d), self.assertLogs("letters.services", "ERROR"), \
                mock.patch("letters.backfill.parse_letter", side_effect=ValueError("bad")):
            self.assertFalse(backfill.download_and_parse(FakeCodal(), Letter.objects.get(tracing_no=1649919)))
        letter = Letter.objects.get(tracing_no=1649919)
        self.assertEqual(letter.detail_status, "pending")        # not DONE: it will be retried
        self.assertEqual(letter.download_status, "downloaded")   # the file did arrive
        self.assertEqual(letter.parse_status, "failed")
        self.assertEqual(letter.parse_attempts, 1)
        self.assertIsNotNone(letter.next_retry_at)
        self.assertIn("bad", letter.last_error)

    def test_empty_download_is_retryable_not_done(self):
        class Empty(FakeCodal):
            def download(self, url):
                return b""
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d), self.assertLogs("letters.services", "ERROR"):
            self.assertFalse(backfill.download_and_parse(Empty(), Letter.objects.get(tracing_no=1649919)))
        letter = Letter.objects.get(tracing_no=1649919)
        self.assertEqual((letter.detail_status, letter.download_status), ("pending", "failed"))
        self.assertEqual(letter.download_attempts, 1)

    def test_parse_without_statement_lines_is_not_done(self):
        result = {"tables": 2, "lines": 0, "unit": None, "unit_source": "", "snapshots": 0}
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d), self.assertLogs("letters.services", "ERROR"), \
                mock.patch("letters.backfill.parse_letter", return_value=result):
            self.assertFalse(backfill.download_and_parse(FakeCodal(), Letter.objects.get(tracing_no=1649919)))
        letter = Letter.objects.get(tracing_no=1649919)
        self.assertEqual((letter.detail_status, letter.parse_status), ("pending", "failed"))

    def test_attempts_eventually_exhaust(self):
        class Broken(FakeCodal):
            def download(self, url):
                raise ValueError("boom")
        letter = Letter.objects.get(tracing_no=1649919)
        for _ in range(Letter.MAX_DETAIL_ATTEMPTS):
            with self.assertLogs("letters.services", "ERROR"):
                self.assertFalse(backfill.download_and_parse(Broken(), letter))
            letter.refresh_from_db()
        self.assertEqual(letter.detail_status, "failed")
        self.assertEqual(letter.download_attempts, Letter.MAX_DETAIL_ATTEMPTS)
        self.assertIsNone(letter.next_retry_at)
        self.assertFalse(letter.detail_retryable)


class CommandTests(TestCase):
    def mapped(self, symbol="خکاوه"):
        inst = Instrument.objects.create(ins_code=symbol, symbol=symbol)
        SymbolMapping.objects.create(symbol=symbol, instrument=inst, status="matched")

    def run_cmd(self, *args):
        out, err = StringIO(), StringIO()
        fake = FakeCodal()
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d), \
                mock.patch("letters.management.commands.backfill_statements.CodalClient", return_value=fake), \
                mock.patch("letters.backfill.parse_letter"):
            call_command("backfill_statements", *args, stdout=out, stderr=err)
        return out.getvalue(), err.getvalue(), fake

    def test_dry_run_writes_nothing_and_shows_what_came_back(self):
        self.mapped()
        out, _, fake = self.run_cmd("--dry-run", "--symbol", "خکاوه")
        self.assertEqual(Letter.objects.count(), 0)
        self.assertEqual(fake.downloads, [])
        self.assertIn("page 1 holds 4", out)
        self.assertIn("'ن-10': 3", out)
        self.assertIn("'ن-30': 1", out)
        self.assertIn("FILTER NOT RESTRICTING", out)      # the fake ignores LetterType, like Codal might

    def test_full_run(self):
        self.mapped()
        out, _, fake = self.run_cmd("--since-days", "2000")
        self.assertIn("خکاوه: pages=1 found=2 new=2 downloaded=2 parsed=2", out)
        self.assertEqual(len(fake.downloads), 2)

    def test_per_symbol_limits_downloads(self):
        self.mapped()
        out, _, fake = self.run_cmd("--since-days", "2000", "--per-symbol", "1")
        self.assertIn("downloaded=2", out)      # the newest period + the newest annual statement

    def test_symbols_with_enough_parsed_statements_are_skipped(self):
        self.mapped()
        self.run_cmd("--since-days", "2000")
        Letter.objects.update(parsed_at=timezone.now())
        for l in Letter.objects.all():
            add_line(l)
        out, _, _ = self.run_cmd("--since-days", "2000", "--per-symbol", "2")
        self.assertIn("nothing to do", out)
        out, _, _ = self.run_cmd("--since-days", "2000", "--per-symbol", "2", "--all")
        self.assertIn("خکاوه: pages=", out)

    def test_no_download_flag(self):
        self.mapped()
        out, _, fake = self.run_cmd("--since-days", "2000", "--no-download")
        self.assertIn("downloaded=0", out)
        self.assertEqual(fake.downloads, [])

    def test_unavailable_symbol_does_not_stop_the_run(self):
        self.mapped()
        self.mapped("الف")

        class Flaky(FakeCodal):
            def fetch_page(self, page, **extra):
                if extra.get("Symbol") == "الف":
                    raise CodalUnavailable("timeout")
                return super().fetch_page(page, **extra)

        out, err = StringIO(), StringIO()
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d), \
                mock.patch("letters.management.commands.backfill_statements.CodalClient", return_value=Flaky()), \
                mock.patch("letters.backfill.parse_letter"):
            call_command("backfill_statements", "--since-days", "2000", "--all", stdout=out, stderr=err)
        self.assertIn("الف: Codal unavailable", err.getvalue())
        self.assertIn("خکاوه: pages=1 found=2 new=2 downloaded=2 parsed=2", out.getvalue())


class RealSamanPageTests(TestCase):
    """Shape of a real page: 6 of 20 letters of سامان (bank), including two statements of subsidiaries."""

    def test_only_statement_letters_are_stored_and_subsidiaries_are_marked(self):
        class SamanCodal(FakeCodal):
            def fetch_page(self, page, **extra):
                self.calls.append((page, extra))
                data = json.loads((FIX.parent / "saman_page.json").read_text(encoding="utf-8"))
                if page > 1:
                    data["Letters"] = []
                return data
        res = backfill.backfill_symbol(SamanCodal(), "سامان", since_all())
        self.assertEqual((res["found"], res["new"]), (3, 3))
        own = Letter.objects.get(tracing_no=1650329)
        self.assertEqual((own.subject_company, own.period_months, own.period_end_jalali, own.has_excel), ("", 6, "1405/06/31", True))
        self.assertEqual(Letter.objects.get(tracing_no=1642446).subject_company, "شرکت میزبان گستر حافظ سامان")
        self.assertFalse(Letter.objects.filter(letter_code="ن-30").exists())

    def test_dry_run_recognises_a_working_filter(self):
        class OnlyStatements(FakeCodal):
            def fetch_page(self, page, **extra):
                self.calls.append((page, extra))
                data = json.loads((FIX.parent / "saman_page.json").read_text(encoding="utf-8"))
                data["Letters"] = [i for i in data["Letters"] if i["LetterCode"] == "ن-۱۰"]
                return data
        out = StringIO()
        with mock.patch("letters.management.commands.backfill_statements.CodalClient", return_value=OnlyStatements()):
            call_command("backfill_statements", "--dry-run", "--symbol", "سامان", stdout=out)
        self.assertIn("FILTER OK", out.getvalue())
        self.assertIn("771 letters, 39 pages", out.getvalue())


class SubsidiaryCrowdingTests(TestCase):
    """Real situation (سامان): subsidiaries' statements must neither be downloaded nor count as 'enough statements'."""

    def setUp(self):
        class SamanCodal(FakeCodal):
            def fetch_page(self, page, **extra):
                self.calls.append((page, extra))
                data = json.loads((FIX.parent / "saman_page.json").read_text(encoding="utf-8"))
                if page > 1:
                    data["Letters"] = []
                return data
        backfill.backfill_symbol(SamanCodal(), "سامان", since_all())

    def test_only_the_banks_own_statement_is_pending(self):
        self.assertEqual([l.tracing_no for l in backfill.pending_letters("سامان", since_all(), 6)], [1650329])

    def test_subsidiary_statements_do_not_count_as_enough(self):
        Letter.objects.update(parsed_at=timezone.now())            # all three parsed: one own, two subsidiaries
        for l in Letter.objects.all():
            add_line(l)
        self.assertEqual(backfill.symbols_needing_statements(["سامان"], since_all(), 2), ["سامان"])
        self.assertEqual(backfill.symbols_needing_statements(["سامان"], since_all(), 1), [])

    def test_parsed_letters_without_lines_do_not_count(self):
        Letter.objects.update(parsed_at=timezone.now())
        self.assertEqual(backfill.symbols_needing_statements(["سامان"], since_all(), 1), ["سامان"])


class UnusableNewestLetterTests(TestCase):
    """Real case (بورس، درازک، سقاین): the newest filing of a period is a «مجموعه» variant with tables but no lines,
    while the older, normal filing of the same period was never downloaded."""

    def mk(self, no, day, status, lines=False, parsed=True):
        l = Letter.objects.create(
            tracing_no=no, symbol="ب", company_name="x", title="t", letter_code="ن-10", raw={}, has_excel=True,
            published_at=f"2026-12-{day:02d}T10:00:00Z", period_months=6, period_end_jalali="1405/06/31",
            detail_status=status, parsed_at=timezone.now() if parsed else None)
        if lines:
            t = StatementTable.objects.create(letter=l, order=0, kind="income", rows=[])
            StatementLine.objects.create(table=t, letter=l, kind="income", order=0, label="x", label_key="x")
        return l

    def numbers(self):
        return [l.tracing_no for l in backfill.pending_letters("ب", since_all(), 4)]

    def test_a_done_letter_without_lines_does_not_hide_the_older_pending_one(self):
        self.mk(2, 10, "done")                                  # newest: parsed, 0 lines
        self.mk(1, 5, "pending", parsed=False)
        self.assertEqual(self.numbers(), [1])

    def test_a_usable_letter_satisfies_the_period(self):
        self.mk(2, 10, "done", lines=True)
        self.mk(1, 5, "pending", parsed=False)
        self.assertEqual(self.numbers(), [])

    def test_a_pending_newest_letter_is_taken_first(self):
        self.mk(2, 10, "pending", parsed=False)
        self.mk(1, 5, "pending", parsed=False)
        self.assertEqual(self.numbers(), [2])

    def test_failed_letters_are_skipped_once_attempts_run_out(self):
        exhausted = self.mk(3, 12, "failed", parsed=False)
        exhausted.download_attempts = Letter.MAX_DETAIL_ATTEMPTS
        exhausted.save(update_fields=["download_attempts"])
        self.mk(2, 10, "pending", parsed=False)
        self.assertEqual(self.numbers(), [2])

    def test_failed_letter_with_attempts_left_is_retried_first(self):
        failed = self.mk(3, 12, "pending", parsed=False)
        failed.download_status, failed.download_attempts = "failed", 1
        failed.save(update_fields=["download_status", "download_attempts"])
        self.mk(2, 10, "pending", parsed=False)
        self.assertEqual(self.numbers(), [3])

    def test_nothing_left_when_every_variant_is_unusable(self):
        self.mk(2, 10, "done")
        self.mk(1, 5, "done")
        self.assertEqual(self.numbers(), [])
