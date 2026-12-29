import os
import subprocess
import sys
from io import StringIO

from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework.test import APITestCase

from letters.models import StatementTable
from letters.privacy import REDACTED, redact_rows
from letters.tests.test_api import letter


class RedactRowsTests(TestCase):
    def test_bare_id_cells_anywhere(self):
        rows = [["نام", "شناسه"], ["علی", "1234567890"], ["شرکت", "10100835286"]]
        out, n = redact_rows(rows)
        self.assertEqual(n, 2)
        self.assertEqual(out[1][1], REDACTED)
        self.assertEqual(out[2][1], REDACTED)

    def test_persian_digits_and_split_ids(self):
        out, n = redact_rows([["الف", "۱۲۳۴۵۶۷۸۹۰"], ["ب", "123-456-7890"]])
        self.assertEqual(n, 2)
        self.assertTrue(all(r[1] == REDACTED for r in out))

    def test_id_header_column(self):
        rows = [["نام", "شمارۀ ثبت / کد ملی"], ["شرکت", "12345678"], ["شخص", "87654321"]]
        out, n = redact_rows(rows)
        self.assertEqual(n, 2)
        self.assertEqual(out[0][1], "شمارۀ ثبت / کد ملی")   # the header itself stays

    def test_money_with_separators_is_kept(self):
        rows = [["شرح", "دوره"], ["سرمایه", "3,382,000,000"], ["درآمد", "1,000"]]
        out, n = redact_rows(rows)
        self.assertEqual(n, 0)
        self.assertEqual(out, rows)


class ScrubCommandTests(TestCase):
    def test_scrub_dry_run_then_real(self):
        l = letter(401, "نمونه", "2026-12-01T10:00:00Z")
        t = StatementTable.objects.create(
            letter=l, order=0, kind="board", rows=[["نام", "کد ملی"], ["علی", "1234567890"]]
        )
        out = StringIO()
        call_command("scrub_personal_data", dry_run=True, stdout=out)
        self.assertIn("would redact 1", out.getvalue())
        t.refresh_from_db()
        self.assertEqual(t.rows[1][1], "1234567890")

        out = StringIO()
        call_command("scrub_personal_data", stdout=out)
        self.assertIn("redacted 1", out.getvalue())
        t.refresh_from_db()
        self.assertEqual(t.rows[1][1], REDACTED)


class ProductionSettingsTests(TestCase):
    def _import_settings(self, env):
        full = {**os.environ, **env}
        for k in ("DJANGO_SECRET_KEY", "DJANGO_ALLOWED_HOSTS", "CODAL_API_KEY"):
            full.pop(k, None)
        full.update(env)
        return subprocess.run(
            [sys.executable, "-c", "import config.settings"],
            capture_output=True, text=True, env=full, timeout=60,
        )

    def test_production_without_secrets_refuses_to_start(self):
        # Explicit empty/dev values so a developer's real .env cannot leak in.
        r = self._import_settings({
            "DJANGO_DEBUG": "0",
            "DJANGO_SECRET_KEY": "dev-only-insecure-key",
            "DJANGO_ALLOWED_HOSTS": "",
            "CODAL_API_KEY": "",
        })
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("DJANGO_SECRET_KEY", r.stderr)
        self.assertIn("CODAL_API_KEY", r.stderr)

    def test_production_with_secrets_starts(self):
        r = self._import_settings({
            "DJANGO_DEBUG": "0",
            "DJANGO_SECRET_KEY": "test-secret-key-for-production-check",
            "DJANGO_ALLOWED_HOSTS": "example.com",
            "CODAL_API_KEY": "test-api-key",
        })
        self.assertEqual(r.returncode, 0, r.stderr)


class ApiFailClosedTests(APITestCase):
    @override_settings(CODAL_API_ALLOW_OPEN=False, CODAL_API_KEY="")
    def test_no_key_in_production_denies_everything(self):
        self.assertEqual(self.client.get("/api/health/", format="json").status_code, 403)

    @override_settings(CODAL_API_ALLOW_OPEN=True, CODAL_API_KEY="")
    def test_no_key_in_debug_is_open(self):
        self.assertEqual(self.client.get("/api/health/", format="json").status_code, 200)
