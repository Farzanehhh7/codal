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


def _pending_round_robin(limit):
    """Pending letters, newest per symbol first, then next-newest per symbol.

    History fills near-to-far for every symbol instead of one symbol's whole
    backlog eating the batch (Farina patch, merged 2026-12-31).
    """
    qs = Letter.objects.filter(
        _retryable_q(timezone.now()),
        has_excel=True,
        letter_code__in=settings.CODAL_EXCEL_LETTER_CODES,
    ).exclude(
        detail_status__in=[Letter.DetailStatus.DONE, Letter.DetailStatus.SKIPPED,
                           Letter.DetailStatus.EMPTY_FROM_SOURCE]
    ).order_by("-published_at")
    by_symbol = {}
    for letter in qs:
        by_symbol.setdefault(letter.symbol, []).append(letter)
    picked, depth = [], 0
    while len(picked) < limit:
        round_letters = [v[depth] for v in by_symbol.values() if depth < len(v)]
        if not round_letters:
            break
        round_letters.sort(key=lambda l: l.published_at, reverse=True)
        picked.extend(round_letters[: limit - len(picked)])
        depth += 1
    return picked, sum(len(v) for v in by_symbol.values())


@shared_task
def download_pending_excels(limit=20):
    """One bounded history-backfill round; safe to run repeatedly.

    A timeout defers only that letter; 429 stops the round immediately (no
    Celery autoretry hammering Codal); empty_from_source letters are never
    retried; result reports progress and remaining pending count.
    """
    client = CodalClient()
    batch, pending_total = _pending_round_robin(limit)
    result = {"downloaded": 0, "parsed": 0, "failed": 0, "deferred": 0,
              "empty_from_source": 0, "rate_limited": False,
              "batch": len(batch), "remaining": pending_total}
    for letter in batch:
        try:
            outcome = download_and_parse_letter(client, letter, parse_fn=parse_letter)
        except CodalRateLimited:
            result["rate_limited"] = True
            log.warning("Codal 429: stopping backfill round; %s pending remain",
                        result["remaining"])
            break
        except CodalUnavailable:
            result["deferred"] += 1
            continue
        result["downloaded"] += outcome["downloaded"]
        result["parsed"] += outcome["parsed"]
        result["failed"] += outcome["failed"]
        result["empty_from_source"] += outcome.get("empty_from_source", False)
        if outcome["parsed"] or outcome.get("empty_from_source"):
            result["remaining"] -= 1
    Letter.objects.filter(
        detail_status=Letter.DetailStatus.PENDING, download_status=Letter.DownloadStatus.PENDING
    ).exclude(letter_code__in=settings.CODAL_EXCEL_LETTER_CODES).update(
        detail_status=Letter.DetailStatus.SKIPPED,
        download_status=Letter.DownloadStatus.SKIPPED,
        parse_status=Letter.ParseStatus.SKIPPED,
    )
    log.info("backfill round: %s", result)
    return result

def latest_pending_letters(limit=50):
    """Newest selected letter per symbol that is not done yet, newest first.

    Analysis needs every symbol's latest statement before it needs deep
    history, so backfill goes breadth-first (user decision 2026-12-30).
    A symbol counts as covered only when its newest selected letter is done;
    an older done letter does not cover a newer pending one.
    """
    retryable = _retryable_q(timezone.now())
    qs = Letter.objects.filter(
        has_excel=True,
        letter_code__in=settings.CODAL_EXCEL_LETTER_CODES,
    ).order_by("-published_at")
    picked, seen = [], set()
    for letter in qs:
        if letter.symbol in seen:
            continue
        seen.add(letter.symbol)
        if letter.detail_status in (Letter.DetailStatus.DONE, Letter.DetailStatus.SKIPPED,
                                   Letter.DetailStatus.EMPTY_FROM_SOURCE):
            continue
        if not Letter.objects.filter(retryable, pk=letter.pk).exists():
            continue
        picked.append(letter)
        if len(picked) >= limit:
            break
    return picked


@shared_task(autoretry_for=(CodalRateLimited,), retry_backoff=600, max_retries=3)
def download_latest_per_symbol(limit=50):
    """Download+parse the latest statement letter of up to `limit` symbols."""
    client = CodalClient()
    downloaded = parsed = failed = deferred = 0
    for letter in latest_pending_letters(limit=limit):
        try:
            outcome = download_and_parse_letter(client, letter, parse_fn=parse_letter)
        except CodalUnavailable:
            deferred += 1
            continue
        downloaded += outcome["downloaded"]
        parsed += outcome["parsed"]
        failed += outcome["failed"]
    return {"downloaded": downloaded, "parsed": parsed, "failed": failed, "deferred": deferred}
