"""Backfill Codal financial-statement letters (ن-10) per symbol, then download and parse their Excel files.

The search request was copied from codal.ir's advanced search (Network tab, 2026-12-18). Verified from that response:
`Symbol` filters by symbol; `ReportingType=1000003` does NOT restrict the letter type (the page held ن-20/26/30/45/51/55
too). Letter URLs show `let=6` for every ن-10, so `LetterType=6` is used for the statement filter (check with
`backfill_statements --dry-run`). Results are ALSO filtered here by symbol and letter code, so a filter Codal ignores
cannot pollute the database.
"""
import logging
from datetime import timedelta

from django.utils import timezone

from .client import CodalRateLimited, CodalUnavailable  # noqa: F401  (re-exported for callers/tests)
from .excel_html import squash
from .models import Letter
from .parsing import norm, parse_jalali_dt
from .services import download_and_parse_letter, parse_letter, store_items

log = logging.getLogger(__name__)

STATEMENT_CODE = "ن-10"
LETTER_TYPE = "6"        # «اطلاعات و صورت‌های مالی» (ن-10): seen as let=6 in the letters' own URLs
REPORTING_TYPE = ""      # 1000003 (from the UI) did not filter anything


def search_params(symbol, letter_type=LETTER_TYPE, reporting_type=REPORTING_TYPE):
    extra = {"Symbol": symbol}
    if letter_type:
        extra["LetterType"] = letter_type
    if reporting_type:
        extra["ReportingType"] = reporting_type
    return extra


def fetch_statement_items(client, symbol, since, letter_type=LETTER_TYPE, reporting_type=REPORTING_TYPE, max_pages=10,
                          code=STATEMENT_CODE):
    """Yield (page, kept_items, oldest_published) newest-first until a page reaches back past `since`."""
    want = squash(symbol)
    for page in range(1, max_pages + 1):
        items = client.fetch_page(page, **search_params(symbol, letter_type, reporting_type)).get("Letters", [])
        if not items:
            return
        oldest, kept = None, []
        for it in items:
            published = parse_jalali_dt(it["PublishDateTime"])
            oldest = published if oldest is None else min(oldest, published)
            if norm(it.get("LetterCode")) == code and squash(it.get("Symbol")) == want and published >= since:
                kept.append(it)
        yield page, kept, oldest
        if oldest < since:
            return


def backfill_symbol(client, symbol, since, letter_type=LETTER_TYPE, reporting_type=REPORTING_TYPE, max_pages=10) -> dict:
    totals = {"pages": 0, "found": 0, "new": 0, "updated": 0, "skipped": 0, "failed": 0}
    for page, kept, _ in fetch_statement_items(client, symbol, since, letter_type, reporting_type, max_pages):
        totals["pages"] += 1
        totals["found"] += len(kept)
        if kept:
            counts = store_items(kept)
            for key in ("new", "updated", "skipped", "failed"):
                totals[key] += counts[key]
    return totals


def _usable(letter) -> bool:
    """Downloaded AND parsed into at least one statement line. A newer filing of the same period can be an unreadable
    variant (seen: «مجموعه» filings with tables but no lines, amendments with empty files)."""
    return letter.parsed_at is not None and letter.lines.exists()


def _next_download(letters_newest_first):
    """The letter to download for one period: the newest retryable one that comes before any usable letter.

    Letters that failed but still have attempts left are retried; letters that
    exhausted their attempts (or were skipped) are passed over for older variants.
    """
    for l in letters_newest_first:
        if _usable(l):
            return None
        if l.detail_retryable:
            return l
    return None


def pending_letters(symbol, since, k):
    """Letters worth downloading for a symbol. Only the company's OWN statements count (a bank files dozens for its
    subsidiaries; those are stored but not needed). Letters are grouped per period (period end, months, scope), newest
    first. The newest `k` periods PLUS the newest annual statement are considered (banks need it for TTM); for each,
    the next letter to download is returned unless a usable one already exists."""
    groups = {}
    for l in Letter.objects.filter(symbol=symbol, letter_code=STATEMENT_CODE, has_excel=True, published_at__gte=since,
                                   subject_company="").order_by("-published_at"):
        groups.setdefault((l.period_end_jalali, l.period_months, l.is_consolidated), []).append(l)
    keys = sorted(groups, key=lambda key: (key[0], groups[key][0].published_at), reverse=True)
    chosen = keys[:k]
    annual = next((key for key in keys if key[1] == 12), None)
    if annual is not None and annual not in chosen:
        chosen.append(annual)
    picks = [_next_download(groups[key]) for key in chosen]
    return [l for l in picks if l is not None]


def download_and_parse(client, letter) -> bool:
    """Same steps as tasks.download_pending_excels for one letter.

    Transient errors (CodalRateLimited, CodalUnavailable) propagate with the
    letter left PENDING. Other download/parse errors are recorded on the
    letter and retried on a later run until its attempts run out; a statement
    letter counts as done only once it parsed into statement lines.
    """
    outcome = download_and_parse_letter(client, letter, parse_fn=parse_letter, require_lines=True)
    return outcome["parsed"]


def symbols_needing_statements(symbols, since, k):
    """Symbols with fewer than k USABLE (parsed, with statement lines) OWN statement letters in the window."""
    need = []
    for s in symbols:
        have = Letter.objects.filter(symbol=s, letter_code=STATEMENT_CODE, parsed_at__isnull=False, published_at__gte=since,
                                     subject_company="", lines__isnull=False).distinct().count()
        if have < k:
            need.append(s)
    return need


def since_days(days):
    return timezone.now() - timedelta(days=days)
