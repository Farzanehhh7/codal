"""Coverage audit: how complete is the extracted Codal data, in numbers.

Answers "is it complete?" with counts instead of a feeling: sync freshness and
gap state, download/parse coverage for the selected letter codes, snapshot
field completeness by entity type, symbols whose latest own snapshot is
missing key figures, and the most common income-statement labels the metrics
mapping does not know yet (candidates for the next silent-empty bug).
"""
from django.conf import settings
from django.db.models import Count, Max

from .excel_html import squash
from .metrics import INCOME
from .models import FinancialSnapshot, Letter, StatementLine, SyncState

_KEY_FIELDS = ("revenue", "net_income", "equity", "debt_ratio", "operating_margin", "net_margin")


def _known_income_keys():
    keys = set()
    for label in INCOME.values():
        for alias in label if isinstance(label, tuple) else (label,):
            keys.add(squash(alias))
    return keys


def coverage_audit() -> dict:
    codes = list(settings.CODAL_EXCEL_LETTER_CODES)
    letters = Letter.objects.all()
    selected = letters.filter(letter_code__in=codes, has_excel=True)
    state = SyncState.objects.filter(id=1).first()

    snapshots = FinancialSnapshot.objects.all()
    by_entity = {}
    for entity in snapshots.values_list("entity_type", flat=True).distinct():
        qs = snapshots.filter(entity_type=entity)
        by_entity[entity] = {"total": qs.count(),
                             **{f"{f}_missing": qs.filter(**{f"{f}__isnull": True}).count() for f in _KEY_FIELDS}}

    # Latest own snapshot per symbol: the row analysis actually reads.
    latest_missing = []
    symbols = snapshots.filter(subject_company="").values_list("symbol", flat=True).distinct()
    for symbol in symbols:
        snap = (snapshots.filter(symbol=symbol, subject_company="")
                .order_by("-period_end_jalali", "-published_at").first())
        missing = [f for f in ("revenue", "net_income") if getattr(snap, f) is None]
        if missing:
            latest_missing.append({"symbol": symbol, "period_end": snap.period_end_jalali, "missing": missing})

    known = _known_income_keys()
    unknown_labels = [
        {"label": row["label"], "count": row["n"]}
        for row in (StatementLine.objects.filter(kind="income")
                    .exclude(label_key__in=known)
                    .exclude(label__contains="(ریال)")
                    .values("label").annotate(n=Count("id")).order_by("-n")[:15])
    ]

    return {
        "letters_total": letters.count(),
        "newest_letter_at": letters.aggregate(m=Max("published_at"))["m"],
        "gap_pending": bool(state and state.gap_pending),
        "resume_page": state.resume_page if state else 1,
        "selected_codes": codes,
        "selected_letters": selected.count(),
        "selected_downloaded": selected.exclude(excel_file="").count(),
        "selected_parsed": selected.filter(parsed_at__isnull=False).count(),
        "selected_detail_status": dict(
            selected.values_list("detail_status").annotate(n=Count("id")).values_list("detail_status", "n")
        ),
        "snapshots_total": snapshots.count(),
        "snapshots_by_entity": by_entity,
        "symbols_with_snapshots": len(symbols),
        "latest_snapshot_missing": latest_missing,
        "unknown_income_labels": unknown_labels,
    }
