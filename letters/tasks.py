import logging

from celery import shared_task
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from .client import CodalClient, CodalFlagged, CodalRateLimited, CodalUnavailable
from .models import Letter
from .services import download_and_parse_letter, parse_letter
from .services import sync_latest as _sync_latest

log = logging.getLogger(__name__)


@shared_task(
    autoretry_for=(CodalRateLimited, CodalUnavailable),
    retry_backoff=600,        # 10 min, then longer
    retry_backoff_max=3600,
    max_retries=3,
)
def sync_latest(max_pages=5):
    try:
        result = _sync_latest(CodalClient(), max_pages=max_pages)
        if result.get("gap_suspected"):
            log.error("sync gap suspected: %s", result)
        return result
    except CodalFlagged:
        log.error("Codal flagged us (IsAttacker). Skipping this run; lower the rate.")
        return {"flagged": True}


def _retryable_q(now):
    """Letters due for a download or parse attempt: not done/skipped, attempts left, backoff over."""
    return (
        Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=now)
    ) & Q(download_attempts__lt=Letter.MAX_DETAIL_ATTEMPTS) & Q(parse_attempts__lt=Letter.MAX_DETAIL_ATTEMPTS)


@shared_task(
    autoretry_for=(CodalRateLimited, CodalUnavailable),
    retry_backoff=600,
    max_retries=3,
)
def download_pending_excels(limit=20):
    """Download the 'Excel' of selected letter codes and parse it (see CODAL_EXCEL_LETTER_CODES).

    NOTE: Codal serves an HTML document labelled as Excel, so we store it as .html.
    A timeout / 429 aborts the run but leaves the letter PENDING so it is retried
    next time. Ordinary download/parse errors are recorded on the letter and
    retried with backoff up to Letter.MAX_DETAIL_ATTEMPTS times; a letter is
    DONE only after a successful parse.
    """
    client = CodalClient()
    qs = Letter.objects.filter(
        _retryable_q(timezone.now()),
        has_excel=True,
        letter_code__in=settings.CODAL_EXCEL_LETTER_CODES,
    ).exclude(
        detail_status__in=[Letter.DetailStatus.DONE, Letter.DetailStatus.SKIPPED]
    ).order_by("-published_at")[:limit]
    downloaded = parsed = failed = 0
    for letter in qs:
        # CodalRateLimited/CodalUnavailable propagate: Celery retries the task
        # and the letter stays PENDING (see download_and_parse_letter).
        outcome = download_and_parse_letter(client, letter, parse_fn=parse_letter)
        downloaded += outcome["downloaded"]
        parsed += outcome["parsed"]
        failed += outcome["failed"]
    # letters we never download details for
    Letter.objects.filter(
        detail_status=Letter.DetailStatus.PENDING, download_status=Letter.DownloadStatus.PENDING
    ).exclude(letter_code__in=settings.CODAL_EXCEL_LETTER_CODES).update(
        detail_status=Letter.DetailStatus.SKIPPED,
        download_status=Letter.DownloadStatus.SKIPPED,
        parse_status=Letter.ParseStatus.SKIPPED,
    )
    return {"downloaded": downloaded, "parsed": parsed, "failed": failed}
