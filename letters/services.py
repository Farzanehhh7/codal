import logging

from django.db import transaction
from django.utils import timezone

from .excel_html import detect_unit, parse_html_excel
from .metrics import compute_snapshots
from .models import Letter, StatementLine, StatementTable
from .parsing import item_to_fields, parse_title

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


class UnsupportedFormat(Exception):
    pass


def parse_letter(letter) -> dict:
    """Parse letter.excel_file (Codal's HTML-Excel) into tables, lines and snapshots. Idempotent."""
    if not letter.excel_file:
        raise ValueError(f"letter {letter.tracing_no} has no excel_file")
    with letter.excel_file.open("rb") as f:
        raw = f.read()
    if raw[:2] == b"PK":
        raise UnsupportedFormat("real .xlsx file; this parser handles Codal's HTML-Excel only")
    text = raw.decode("utf-8", errors="replace")
    tables = parse_html_excel(text)

    unit_text, unit_rials = detect_unit(text)
    if unit_rials:
        unit_source = "file"
    elif any(t["kind"] in ("income", "balance", "cashflow") for t in tables):
        # Some files omit the note although the Codal page states it (seen for an insurer: «میلیون ریال»).
        unit_text, unit_rials, unit_source = "میلیون ریال", 1_000_000, "assumed"
    else:
        unit_source = ""

    n_lines = 0
    with transaction.atomic():
        letter.tables.all().delete()  # cascades to lines
        for t in tables:
            st = StatementTable.objects.create(
                letter=letter, order=t["order"], kind=t["kind"], heading=t["heading"][:300],
                is_consolidated=t["is_consolidated"], headers=t["headers"], audit=t["audit"], rows=t["rows"],
            )
            lines = [
                StatementLine(
                    table=st, letter=letter, kind=t["kind"], is_consolidated=t["is_consolidated"],
                    **{**ln, "label": ln["label"][:400], "label_key": ln["label_key"][:400], "section": ln["section"][:400]},
                )
                for ln in t["lines"]
            ]
            StatementLine.objects.bulk_create(lines)
            n_lines += len(lines)
        letter.parsed_at = timezone.now()
        letter.unit_text, letter.unit_rials, letter.unit_source = unit_text, unit_rials, unit_source
        meta = parse_title(letter.title)  # refresh title-derived fields (older rows may lack newer ones)
        for k, v in meta.items():
            setattr(letter, k, v)
        letter.save(update_fields=["parsed_at", "unit_text", "unit_rials", "unit_source", *meta])
        n_snap = compute_snapshots(letter)
    return {"tables": len(tables), "lines": n_lines, "unit": unit_text or None, "unit_source": unit_source, "snapshots": n_snap}
