from io import StringIO
from unittest import mock

import requests
from django.core.management import call_command
from django.test import TestCase

from letters.client import CodalClient, CodalRateLimited, CodalUnavailable


class FakeResponse:
    def __init__(self, status=200, payload=None):
        self.status_code = status
        self._payload = payload or {}
        self.content = b"x"

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


class ClientErrorTests(TestCase):
    def make_client(self, session):
        return CodalClient(session=session, min_delay=0)

    def test_timeout_becomes_unavailable(self):
        s = mock.Mock()
        s.headers = {}
        s.proxies = {}
        s.get.side_effect = requests.ReadTimeout("slow")
        with self.assertRaises(CodalUnavailable):
            self.make_client(s).fetch_page(1)

    def test_connection_error_becomes_unavailable(self):
        s = mock.Mock()
        s.headers = {}
        s.proxies = {}
        s.get.side_effect = requests.ConnectionError("down")
        with self.assertRaises(CodalUnavailable):
            self.make_client(s).download("https://example.com/x")

    def test_429_still_rate_limited(self):
        s = mock.Mock()
        s.headers = {}
        s.proxies = {}
        s.get.return_value = FakeResponse(429)
        with self.assertRaises(CodalRateLimited):
            self.make_client(s).fetch_page(1)


class PipelineUnavailableTest(TestCase):
    def test_run_pipeline_handles_timeout_without_traceback(self):
        class Boom:
            def fetch_page(self, page, **kw):
                raise CodalUnavailable("ReadTimeout: slow")

        err = StringIO()
        with mock.patch("letters.management.commands.run_pipeline.CodalClient", Boom):
            call_command("run_pipeline", stderr=err, stdout=StringIO())
        self.assertIn("did not respond", err.getvalue())


