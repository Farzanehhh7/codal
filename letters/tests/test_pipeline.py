import json
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.test import TestCase

from letters.models import Letter

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "sample_page.json"


class FakeClient:
    def fetch_page(self, page, **kw):
        return json.loads(FIXTURE.read_text(encoding="utf-8"))


class PipelineTests(TestCase):
    def test_run_pipeline_syncs_and_reports(self):
        out = StringIO()
        with mock.patch("letters.management.commands.run_pipeline.CodalClient", FakeClient), \
             mock.patch("letters.management.commands.run_pipeline.download_pending_excels", return_value={"downloaded": 0}):
            call_command("run_pipeline", "--pages", "2", stdout=out)
        self.assertEqual(Letter.objects.count(), 5)
        text = out.getvalue()
        self.assertIn("'new': 5", text)
        self.assertIn("download: {'downloaded': 0}", text)
        self.assertIn("ok=0 failed=0", text)
