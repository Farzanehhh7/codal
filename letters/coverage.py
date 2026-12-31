"""Coverage audit over the selected letter codes.

empty_from_source is counted separately: those reports are empty at Codal
itself, so they are neither parsed coverage nor missing/failed work.
"""
from django.conf import settings
from django.db.models import Count

from .models import Letter


def coverage_audit(codes=None) -> dict:
    codes = list(codes or settings.CODAL_EXCEL_LETTER_CODES)
    qs = Letter.objects.filter(has_excel=True, letter_code__in=codes)
    by_status = {row["detail_status"]: row["n"] for row in
                 qs.values("detail_status").annotate(n=Count("id"))}
    total = sum(by_status.values())
    parsed = by_status.get(Letter.DetailStatus.DONE, 0)
    empty = by_status.get(Letter.DetailStatus.EMPTY_FROM_SOURCE, 0)
    return {
        "codes": codes,
        "total": total,
        "parsed": parsed,
        "empty_from_source": empty,
        "pending": by_status.get(Letter.DetailStatus.PENDING, 0),
        "failed": by_status.get(Letter.DetailStatus.FAILED, 0),
        "skipped": by_status.get(Letter.DetailStatus.SKIPPED, 0),
        # Coverage of what Codal actually published with content.
        "parsed_pct": round(100 * parsed / total, 1) if total else 0.0,
        "parsed_pct_of_nonempty": (
            round(100 * parsed / (total - empty), 1) if total - empty else 0.0),
    }
