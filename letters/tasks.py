import logging

from celery import shared_task
from django.conf import settings
from django.core.files.base import ContentFile

from .client import CodalClient, CodalFlagged, CodalRateLimited
from .models import Letter
from .services import sync_latest as _sync_latest

log = logging.getLogger(__name__)


@shared_task(
    autoretry_for=(CodalRateLimited,),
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


@shared_task(autoretry_for=(CodalRateLimited,), retry_backoff=600, max_retries=3)
def download_pending_excels(limit=20):
    """Download Excel files for selected letter codes (see CODAL_EXCEL_LETTER_CODES)."""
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
            letter.excel_file.save(f"{letter.tracing_no}.xlsx", ContentFile(content), save=False)
            letter.detail_status = Letter.DetailStatus.DONE
            done += 1
        except CodalRateLimited:
            raise
        except Exception:
            log.exception("excel download failed for %s", letter.tracing_no)
            letter.detail_status = Letter.DetailStatus.FAILED
        letter.save()
    # letters we never download details for
    Letter.objects.filter(detail_status=Letter.DetailStatus.PENDING).exclude(
        letter_code__in=settings.CODAL_EXCEL_LETTER_CODES
    ).update(detail_status=Letter.DetailStatus.SKIPPED)
    return {"downloaded": done}
