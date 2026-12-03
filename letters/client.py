"""Polite HTTP client for Codal's search API.

The endpoint is undocumented: verify URL/params against your browser's Network tab.
"""
import logging
import time

import requests
from django.conf import settings

log = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
    "Origin": "https://www.codal.ir",
    "Referer": "https://www.codal.ir/",
}

# Default query params (as seen in the site's own requests). Check against your Network tab.
DEFAULT_PARAMS = {
    "Audited": "true", "AuditorRef": "-1", "Category": "-1", "Childs": "true",
    "CompanyState": "-1", "CompanyType": "-1", "Consolidatable": "true",
    "IsNotAudited": "false", "Length": "-1", "LetterType": "-1", "Mains": "true",
    "NotAudited": "true", "NotConsolidatable": "true", "Publisher": "false",
    "TracingNo": "-1", "search": "true",
}


class CodalFlagged(RuntimeError):
    """Codal marked us as an attacker/bot (IsAttacker=true) — stop and back off."""


class CodalRateLimited(RuntimeError):
    pass


class CodalClient:
    def __init__(self, session=None, min_delay=None):
        self.session = session or requests.Session()
        self.session.headers.update(HEADERS)
        if settings.CODAL_PROXY:
            self.session.proxies.update({"http": settings.CODAL_PROXY, "https": settings.CODAL_PROXY})
        self.min_delay = settings.CODAL_MIN_DELAY_SECONDS if min_delay is None else min_delay
        self._last = 0.0

    def _wait(self):
        gap = time.monotonic() - self._last
        if gap < self.min_delay:
            time.sleep(self.min_delay - gap)
        self._last = time.monotonic()

    def get_json(self, url, params=None):
        self._wait()
        r = self.session.get(url, params=params, timeout=30)
        if r.status_code == 429:
            raise CodalRateLimited("429 from Codal; wait before retrying")
        r.raise_for_status()
        return r.json()

    def fetch_page(self, page: int, **extra):
        params = {**DEFAULT_PARAMS, "PageNumber": page, **extra}
        data = self.get_json(settings.CODAL_SEARCH_URL, params)
        if data.get("IsAttacker"):
            raise CodalFlagged("IsAttacker=true")
        return data

    def download(self, url) -> bytes:
        self._wait()
        r = self.session.get(url, timeout=60)
        if r.status_code == 429:
            raise CodalRateLimited("429 from Codal")
        r.raise_for_status()
        return r.content
