import tempfile
from datetime import timedelta
from unittest import mock

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.utils import timezone

from letters import tasks
from letters.client import CodalUnavailable
from letters.models import Letter

HTML = b"<html><body><table><tr><td>x</td></tr></table></body></html>"
PARSED = {"tables": 1, "lines": 1, "unit": None, "unit_source": "", "snapshots": 0}


def make_letter(no, code="ن-10", **kw):
    return Letter.objects.create(
        tracing_no=no, symbol="x", company_name="x", title="t", letter_code=code,
        published_at="2026-12-03T10:00:00Z", raw={}, has_excel=True,
        excel_url=f"https://excel.codal.ir/{no}", **kw,
    )


class FakeClient:
    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.downloads = []

    def download(self, url):
        self.downloads.append(url)
        result = self.behaviour(url)
        if isinstance(result, Exception):
            raise result
        return result


@override_settings(CODAL_EXCEL_LETTER_CODES=["ن-10"])
class DownloadPendingTests(TestCase):
    def run_task(self, client, parse_result=PARSED):
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d), \
                mock.patch("letters.tasks.CodalClient", return_value=client), \
                mock.patch("letters.tasks.parse_letter", return_value=parse_result) as pl:
            return tasks.download_pending_excels.run(limit=20), pl

    def test_success_marks_done_only_after_parse(self):
        make_letter(1)
        result, _ = self.run_task(FakeClient(lambda url: HTML))
        self.assertEqual(result, {"downloaded": 1, "parsed": 1, "failed": 0})
        letter = Letter.objects.get(tracing_no=1)
        self.assertEqual(
            (letter.detail_status, letter.download_status, letter.parse_status),
            ("done", "downloaded", "done"),
        )

    def test_parse_failure_stays_retryable(self):
        make_letter(1)
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d), \
                mock.patch("letters.tasks.CodalClient", return_value=FakeClient(lambda url: HTML)), \
                mock.patch("letters.tasks.parse_letter", side_effect=ValueError("bad")), \
                self.assertLogs("letters.services", "ERROR"):
            result = tasks.download_pending_excels.run(limit=20)
        self.assertEqual(result, {"downloaded": 1, "parsed": 0, "failed": 1})
        letter = Letter.objects.get(tracing_no=1)
        self.assertEqual((letter.detail_status, letter.download_status, letter.parse_status),
                         ("pending", "downloaded", "failed"))
        self.assertEqual(letter.parse_attempts, 1)
        self.assertIsNotNone(letter.next_retry_at)

    def test_unavailable_propagates_and_letter_stays_pending(self):
        make_letter(1)
        client = FakeClient(lambda url: CodalUnavailable("timeout"))
        with mock.patch("letters.tasks.CodalClient", return_value=client):
            with self.assertRaises(CodalUnavailable):
                tasks.download_pending_excels.run(limit=20)
        letter = Letter.objects.get(tracing_no=1)
        self.assertEqual(letter.detail_status, "pending")
        self.assertEqual(letter.download_attempts, 0)

    def test_generic_download_failure_does_not_stop_other_letters(self):
        make_letter(1)
        make_letter(2)
        client = FakeClient(lambda url: ValueError("boom") if url.endswith("/1") else HTML)
        with self.assertLogs("letters.services", "ERROR"):
            result, _ = self.run_task(client)
        self.assertEqual(result, {"downloaded": 1, "parsed": 1, "failed": 1})
        self.assertEqual(Letter.objects.get(tracing_no=1).detail_status, "pending")
        self.assertEqual(Letter.objects.get(tracing_no=1).download_attempts, 1)
        self.assertEqual(Letter.objects.get(tracing_no=2).detail_status, "done")

    def test_due_parse_failure_is_redownloaded_and_retried(self):
        letter = make_letter(
            1, detail_status="pending", download_status="downloaded", parse_status="failed",
            parse_attempts=1, next_retry_at=timezone.now() - timedelta(minutes=1),
        )
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d):
            letter.excel_file.save("1.html", ContentFile(HTML), save=True)
        client = FakeClient(lambda url: HTML)
        result, _ = self.run_task(client)
        self.assertEqual(result["parsed"], 1)
        self.assertEqual(len(client.downloads), 1)   # fresh copy fetched for the retry
        letter.refresh_from_db()
        self.assertEqual(letter.detail_status, "done")

    def test_letter_in_backoff_is_not_selected(self):
        make_letter(1, download_status="failed", download_attempts=1,
                    next_retry_at=timezone.now() + timedelta(hours=1))
        client = FakeClient(lambda url: HTML)
        result, _ = self.run_task(client)
        self.assertEqual(result, {"downloaded": 0, "parsed": 0, "failed": 0})
        self.assertEqual(client.downloads, [])

    def test_other_letter_codes_are_skipped_with_stage_statuses(self):
        make_letter(1, code="ن-45")
        self.run_task(FakeClient(lambda url: HTML))
        letter = Letter.objects.get(tracing_no=1)
        self.assertEqual(
            (letter.detail_status, letter.download_status, letter.parse_status),
            ("skipped", "skipped", "skipped"),
        )
