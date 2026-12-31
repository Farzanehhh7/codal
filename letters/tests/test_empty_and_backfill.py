import tempfile
from unittest import mock

from django.test import TestCase, override_settings

from letters import tasks
from letters.client import CodalRateLimited
from letters.coverage import coverage_audit
from letters.models import Letter
from letters.services import download_and_parse_letter, is_empty_from_source

HTML = b"<html><body><table><tr><td>x</td></tr></table></body></html>"
EMPTY_SMALL = b"<html><body>" + b" " * 1500 + b"</body></html>"          # ~1.5KB, no table
EMPTY_BIG = b"<html><body>" + b"x" * 6000 + b"</body></html>"            # >4KB, no table
PARSED = {"tables": 1, "lines": 1, "unit": None, "unit_source": "", "snapshots": 0}


def make_letter(no, symbol="x", published="2026-12-03T10:00:00Z", **kw):
    return Letter.objects.create(
        tracing_no=no, symbol=symbol, company_name="x", title="t", letter_code="ن-10",
        published_at=published, raw={}, has_excel=True,
        excel_url=f"https://excel.codal.ir/{no}", **kw)


class FakeClient:
    def __init__(self, behaviour):
        self.behaviour, self.downloads = behaviour, []

    def download(self, url):
        self.downloads.append(url)
        result = self.behaviour(url)
        if isinstance(result, Exception):
            raise result
        return result


class EmptyFromSourceTests(TestCase):
    def test_detection_bounds(self):
        self.assertTrue(is_empty_from_source(EMPTY_SMALL))
        self.assertFalse(is_empty_from_source(EMPTY_BIG))
        self.assertFalse(is_empty_from_source(HTML))
        self.assertFalse(is_empty_from_source(b""))

    def test_small_tableless_file_is_terminal_empty_from_source(self):
        letter = make_letter(1)
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d):
            outcome = download_and_parse_letter(FakeClient(lambda url: EMPTY_SMALL), letter)
        letter.refresh_from_db()
        self.assertTrue(outcome["empty_from_source"])
        self.assertFalse(outcome["failed"])
        self.assertEqual(
            (letter.detail_status, letter.download_status, letter.parse_status),
            ("empty_from_source", "downloaded", "empty_from_source"))
        self.assertFalse(letter.detail_retryable)
        self.assertIsNone(letter.next_retry_at)

    def test_big_tableless_file_stays_ordinary_failure(self):
        letter = make_letter(1)
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d), \
                self.assertLogs("letters.services", "ERROR"):
            outcome = download_and_parse_letter(FakeClient(lambda url: EMPTY_BIG), letter)
        letter.refresh_from_db()
        self.assertTrue(outcome["failed"])
        self.assertFalse(outcome["empty_from_source"])
        self.assertEqual(letter.detail_status, "pending")   # retryable, not hidden
        self.assertEqual(letter.parse_attempts, 1)

    @override_settings(CODAL_EXCEL_LETTER_CODES=["ن-10"])
    def test_coverage_counts_empty_separately(self):
        make_letter(1, detail_status="done")
        make_letter(2, detail_status="empty_from_source")
        make_letter(3)
        audit = coverage_audit()
        self.assertEqual((audit["total"], audit["parsed"], audit["empty_from_source"],
                          audit["pending"]), (3, 1, 1, 1))
        self.assertEqual(audit["parsed_pct_of_nonempty"], 50.0)


@override_settings(CODAL_EXCEL_LETTER_CODES=["ن-10"])
class BackfillRoundTests(TestCase):
    def run_task(self, client, limit=20):
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d), \
                mock.patch("letters.tasks.CodalClient", return_value=client), \
                mock.patch("letters.tasks.parse_letter", return_value=PARSED):
            return tasks.download_pending_excels.run(limit=limit)

    def test_429_stops_round_immediately_and_reports_remaining(self):
        make_letter(1, published="2026-12-03T10:00:00Z")
        make_letter(2, published="2026-12-02T10:00:00Z")
        client = FakeClient(lambda url: CodalRateLimited("429"))
        result = self.run_task(client)
        self.assertTrue(result["rate_limited"])
        self.assertEqual(len(client.downloads), 1)       # second letter never attempted
        self.assertEqual(result["remaining"], 2)

    def test_newest_per_symbol_first(self):
        make_letter(1, symbol="a", published="2026-12-03T10:00:00Z")
        make_letter(2, symbol="a", published="2026-12-02T10:00:00Z")
        make_letter(3, symbol="b", published="2026-12-01T10:00:00Z")
        client = FakeClient(lambda url: HTML)
        result = self.run_task(client, limit=2)
        # a's newest and b's newest before a's older history
        self.assertEqual([u.rsplit("/", 1)[1] for u in client.downloads], ["1", "3"])
        self.assertEqual(result["remaining"], 1)

    def test_empty_from_source_not_retried_next_round(self):
        make_letter(1)
        client = FakeClient(lambda url: EMPTY_SMALL)
        first = self.run_task(client)
        second = self.run_task(client)
        self.assertEqual(first["empty_from_source"], 1)
        self.assertEqual(second["batch"], 0)
        self.assertEqual(len(client.downloads), 1)
