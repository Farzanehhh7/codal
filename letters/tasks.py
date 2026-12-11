import logging

from celery import shared_task
from django.conf import settings
from django.core.files.base import ContentFile

from .client import CodalClient, CodalFlagged, CodalRateLimited, CodalUnavailable
from .models import Letter
from .services import parse_letter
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
        return _sync_latest(CodalClient(), max_pages=max_pages)
    except CodalFlagged:
        log.error("Codal flagged us (IsAttacker). Skipping this run; lower the rate.")
        return {"flagged": True}


@shared_task(
    autoretry_for=(CodalRateLimited, CodalUnavailable),
    retry_backoff=600,
    max_retries=3,
)
def download_pending_excels(limit=20):
    """Download the 'Excel' of selected letter codes and parse it (see CODAL_EXCEL_LETTER_CODES).

    NOTE: Codal serves an HTML document labelled as Excel, so we store it as .html.
    A timeout / 429 aborts the run but leaves the letter PENDING so it is retried next time.
    """
    client = CodalClient()
    qs = Letter.objects.filter(
        detail_status=Letter.DetailStatus.PENDING,
        has_excel=True,
        letter_code__in=settings.CODAL_EXCEL_LETTER_CODES,
    ).order_by("-published_at")[:limit]
    done = 0
    for letter in qs:
        try:
            content = client.download(letter.excel_url)
            ext = "xlsx" if content[:2] == b"PK" else "html"
            letter.excel_file.save(f"{letter.tracing_no}.{ext}", ContentFile(content), save=False)
            letter.detail_status = Letter.DetailStatus.DONE
            done += 1
        except (CodalRateLimited, CodalUnavailable):
            raise
        except Exception:
            log.exception("excel download failed for %s", letter.tracing_no)
            letter.detail_status = Letter.DetailStatus.FAILED
        letter.save()
        if letter.detail_status == Letter.DetailStatus.DONE:
            try:
                parse_letter(letter)
            except Exception:
                log.exception("parsing failed for %s", letter.tracing_no)
    # letters we never download details for
    Letter.objects.filter(detail_status=Letter.DetailStatus.PENDING).exclude(
        letter_code__in=settings.CODAL_EXCEL_LETTER_CODES
    ).update(detail_status=Letter.DetailStatus.SKIPPED)
    return {"downloaded": done}
