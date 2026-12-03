import logging

from .models import Letter
from .parsing import item_to_fields

log = logging.getLogger(__name__)


def store_items(items: list[dict]) -> int:
    """Insert unseen letters. Returns number of NEW letters. Idempotent on tracing_no."""
    ids = [it["TracingNo"] for it in items]
    existing = set(Letter.objects.filter(tracing_no__in=ids).values_list("tracing_no", flat=True))
    new_objs = []
    for it in items:
        if it["TracingNo"] in existing:
            continue
        try:
            new_objs.append(Letter(**item_to_fields(it)))
        except Exception:
            log.exception("could not parse letter %s", it.get("TracingNo"))
    Letter.objects.bulk_create(new_objs, ignore_conflicts=True)
    return len(new_objs)


def sync_latest(client, max_pages=5, stop_after_empty_pages=2) -> dict:
    """Walk newest-first pages; stop after N consecutive pages with nothing new."""
    total_new = pages = empty_streak = 0
    for page in range(1, max_pages + 1):
        data = client.fetch_page(page)
        items = data.get("Letters", [])
        if not items:
            break
        pages += 1
        new = store_items(items)
        total_new += new
        empty_streak = 0 if new else empty_streak + 1
        if empty_streak >= stop_after_empty_pages:
            break
    return {"pages": pages, "new": total_new}
