import logging

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from .client import CodalRateLimited, CodalUnavailable
from .excel_binary import is_ole2, is_zip, parse_excel_bytes, tables_text
from .excel_html import detect_unit, parse_html_excel
from .metrics import compute_snapshots
from .models import Letter, StatementLine, StatementTable, SyncState
from .parsing import item_to_fields, parse_title
from .privacy import redact_rows

log = logging.getLogger(__name__)

# Fields refreshed from Codal on every sync; anything else on the row (download/
# parse state, parsed tables, unit) is ours and is not overwritten by a re-sync.
_METADATA_FIELDS = [
    "serial", "symbol", "company_name", "title", "letter_code", "published_at",
    "has_html", "has_pdf", "has_excel", "has_attachment", "url", "pdf_url",
    "excel_url", "raw", "is_amendment", "is_consolidated", "is_audited",
    "period_months", "period_end_jalali", "subject_company",
]


def _tracing_no(item) -> int:
    if not isinstance(item, dict):
        raise ValueError(f"letter item is not an object: {type(item).__name__}")
    value = item.get("TracingNo")
    if isinstance(value, bool) or value is None:
        raise ValueError("letter item has no TracingNo")
    return int(value)  # raises for non-numeric values


def store_items(items: list[dict]) -> dict:
    """Store one page of Codal search items, upserting letters we already know.

    A known letter whose metadata changed (e.g. an Excel file appeared after we
    first saw it, or its url/title changed) is updated in place; if the Excel
    file itself is new/changed, its download/parse state is reset so the new
    file is fetched. One bad item never sinks the rest of the batch.

    Returns {"new": n, "updated": n, "skipped": n, "failed": n}, where skipped
    counts unchanged letters and duplicates inside the batch.
    """
    counts = {"new": 0, "updated": 0, "skipped": 0, "failed": 0}
    unique = {}
    for item in items or []:
        try:
            tracing_no = _tracing_no(item)
        except (TypeError, ValueError):
            counts["failed"] += 1
            log.exception("could not read TracingNo from letter item %r", item)
            continue
        if tracing_no in unique:
            counts["skipped"] += 1  # duplicate inside the batch; the last copy wins
        unique[tracing_no] = {**item, "TracingNo": tracing_no}

    existing = {l.tracing_no: l for l in Letter.objects.filter(tracing_no__in=unique)}
    for tracing_no, item in unique.items():
        try:
            fields = item_to_fields(item)
        except Exception:
            counts["failed"] += 1
            log.exception("could not parse letter %s", tracing_no)
            continue
        letter = existing.get(tracing_no)
        try:
            with transaction.atomic():
                if letter is None:
                    Letter.objects.create(**fields)
                    counts["new"] += 1
                elif _update_letter(letter, fields):
                    counts["updated"] += 1
                else:
                    counts["skipped"] += 1
        except Exception:
            counts["failed"] += 1
            log.exception("could not store letter %s", tracing_no)
    return counts


def _update_letter(letter, fields) -> bool:
    """Apply refreshed metadata to a known letter. True if anything changed."""
    changed = [f for f in _METADATA_FIELDS if getattr(letter, f) != fields[f]]
    if not changed:
        return False
    had_excel = letter.has_excel
    for f in changed:
        setattr(letter, f, fields[f])
    # A new/changed Excel file (or a letter we had skipped/failed that now has
    # one) must go through download+parse again instead of staying DONE/FAILED
    # on the strength of the old file.
    excel_changed = "excel_url" in changed or (not had_excel and letter.has_excel)
    revive = letter.detail_status in (Letter.DetailStatus.SKIPPED, Letter.DetailStatus.FAILED) and bool(
        {"has_excel", "excel_url", "letter_code"} & set(changed)
    )
    update_fields = list(changed)
    if excel_changed and letter.parsed_at is not None:
        letter.parsed_at = None
        update_fields.append("parsed_at")
    letter.save(update_fields=update_fields)
    if excel_changed or revive:
        letter.reset_detail_state()
    return True


def sync_latest(client, max_pages=5, stop_after_empty_pages=2, hard_max_pages=50) -> dict:
    """Walk newest-first pages; stop after N consecutive pages with nothing new or changed.

    Gap detection: if the normal page budget runs out while pages are still
    bringing new letters (downtime or a burst of filings), stopping there would
    silently skip every letter between the last sync and this run — the next
    run starts at the newest page and stops on empty pages before reaching the
    hole. So keep paging past `max_pages` until the empty streak, up to
    `hard_max_pages`; `gap_suspected` stays True only if even that cap is hit
    with new letters still coming, and `caught_up` says the walk reached
    already-known letters. A capped run records where it stopped in SyncState
    and the next run resumes there (newest letters are picked up by the run
    after the gap closes). Verified live 2026-12-30: 980 new letters in the
    first 50 pages, then Codal rate-limited (429) — resume is not optional.
    """
    totals = {"pages": 0, "new": 0, "updated": 0, "skipped": 0, "failed": 0,
              "gap_suspected": False, "caught_up": False}
    state, _ = SyncState.objects.get_or_create(id=1)
    start_page = state.resume_page if state.gap_pending and state.resume_page > 1 else 1
    if start_page > 1:
        log.warning("resuming sync at page %d to close a previous gap", start_page)
    empty_streak = 0
    last_page = start_page - 1
    for page in range(start_page, start_page + hard_max_pages):
        last_page = page
        data = client.fetch_page(page)
        items = data.get("Letters", [])
        if not items:
            totals["caught_up"] = True
            break
        totals["pages"] += 1
        counts = store_items(items)
        for key in ("new", "updated", "skipped", "failed"):
            totals[key] += counts[key]
        empty_streak = 0 if (counts["new"] or counts["updated"] or counts["failed"]) else empty_streak + 1
        if empty_streak >= stop_after_empty_pages:
            totals["caught_up"] = True
            break
        if start_page == 1 and page == max_pages:
            log.warning(
                "sync still finding new letters after %d pages; continuing to close a possible gap", max_pages
            )
    else:
        totals["gap_suspected"] = True
        log.error(
            "sync hit the %d-page cap with new letters still coming; a gap may remain, next sync resumes at page %d",
            hard_max_pages, max(1, last_page - 1),
        )
    state.gap_pending = totals["gap_suspected"]
    state.resume_page = max(1, last_page - 1) if totals["gap_suspected"] else 1
    state.save(update_fields=["gap_pending", "resume_page", "updated_at"])
    return totals


class UnsupportedFormat(Exception):
    pass


class EmptyReportError(Exception):
    """The downloaded file held no usable report (empty, or no tables/lines)."""


# A table-less HTML file smaller than this is Codal serving an empty report
# (seen live: ~1.5KB), not a parser failure. Larger table-less files stay
# ordinary failures so a real parser gap is never hidden.
EMPTY_SOURCE_MAX_BYTES = 4096


def is_empty_from_source(content: bytes) -> bool:
    return (bool(content) and len(content) < EMPTY_SOURCE_MAX_BYTES
            and not is_ole2(content) and not is_zip(content)
            and b"<table" not in content.lower())


def parse_letter(letter) -> dict:
    """Parse letter.excel_file (Codal's HTML-Excel, or a real .xls/.xlsx) into tables, lines and snapshots. Idempotent.

    Raises EmptyReportError for an empty file or one with no tables, leaving any
    previously parsed tables untouched and parsed_at unset.
    """
    if not letter.excel_file:
        raise ValueError(f"letter {letter.tracing_no} has no excel_file")
    with letter.excel_file.open("rb") as f:
        raw = f.read()
    if not raw.strip():
        raise EmptyReportError(f"letter {letter.tracing_no}: downloaded file is empty")
    if is_ole2(raw) or is_zip(raw):
        # Some "Excel" downloads are real workbooks (legacy OLE2 .xls, or
        # .xlsx), not HTML. They parse into the same table structure.
        try:
            tables = parse_excel_bytes(raw)
        except ImportError as e:  # e.g. xlrd not installed
            raise UnsupportedFormat(f"real Excel workbook but a parser library is missing: {e}") from e
        except Exception as e:
            raise UnsupportedFormat(f"unreadable real Excel workbook: {e}") from e
        text = tables_text(tables)
    else:
        text = raw.decode("utf-8", errors="replace")
        tables = parse_html_excel(text)
    if not tables:
        raise EmptyReportError(f"letter {letter.tracing_no}: no tables in downloaded file")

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
            rows, headers = t["rows"], t["headers"]
            if t["kind"] not in ("income", "comprehensive", "balance", "cashflow"):
                # Board/signatory tables print national codes; never store them.
                # Typed financial tables keep their rows verbatim (money cells
                # carry separators) and the API withholds them if an ID slips in.
                rows, _ = redact_rows(rows)
                headers, _ = redact_rows([headers]) if headers else (headers, 0)
                headers = headers[0] if headers else headers
            st = StatementTable.objects.create(
                letter=letter, order=t["order"], kind=t["kind"], heading=t["heading"][:300],
                is_consolidated=t["is_consolidated"], headers=headers, audit=t["audit"], rows=rows,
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
        letter.mark_parsed()
    return {"tables": len(tables), "lines": n_lines, "unit": unit_text or None, "unit_source": unit_source, "snapshots": n_snap}


def download_and_parse_letter(client, letter, parse_fn=None, require_lines=False) -> dict:
    """Download (if needed) and parse one letter's Excel file, recording the outcome.

    Transient network errors (CodalRateLimited/CodalUnavailable) are re-raised
    with the letter left PENDING and no attempt consumed. Ordinary download or
    parse errors are recorded on the letter (see Letter.record_detail_failure)
    and reported as {"downloaded": bool, "parsed": False, "failed": True}; the
    letter stays retryable until its attempts run out. A letter whose parse
    failed is re-downloaded on the next attempt, in case Codal fixed the file.
    """
    parse_fn = parse_fn or parse_letter
    downloaded = False
    needs_download = (
        not letter.excel_file
        or letter.download_status != Letter.DownloadStatus.DOWNLOADED
        or letter.parse_status == Letter.ParseStatus.FAILED
    )
    if needs_download:
        try:
            content = client.download(letter.excel_url)
            if not content or not content.strip():
                raise EmptyReportError(f"letter {letter.tracing_no}: download returned an empty file")
        except (CodalRateLimited, CodalUnavailable) as e:
            letter.record_detail_failure("download", e, transient=True)
            raise
        except Exception as e:
            log.exception("excel download failed for %s", letter.tracing_no)
            letter.record_detail_failure("download", e)
            return {"downloaded": False, "parsed": False, "failed": True, "empty_from_source": False}
        ext = "xlsx" if is_zip(content) else "xls" if is_ole2(content) else "html"
        letter.excel_file.save(f"{letter.tracing_no}.{ext}", ContentFile(content), save=False)
        downloaded = True
        if is_empty_from_source(content):
            letter.mark_empty_from_source(f"{len(content)} bytes, no table")
            return {"downloaded": True, "parsed": False, "failed": False,
                    "empty_from_source": True}
        letter.mark_downloaded()
    try:
        result = parse_fn(letter)
        if isinstance(result, dict):
            if not result.get("tables"):
                raise EmptyReportError(f"letter {letter.tracing_no}: no tables in downloaded file")
            if require_lines and not result.get("lines"):
                raise EmptyReportError(f"letter {letter.tracing_no}: no statement lines in downloaded file")
    except EmptyReportError as e:
        content = b""
        if letter.excel_file:
            with letter.excel_file.open("rb") as f:
                content = f.read()
        if is_empty_from_source(content):
            letter.mark_empty_from_source(f"{len(content)} bytes, no table")
            return {"downloaded": downloaded, "parsed": False, "failed": False,
                    "empty_from_source": True}
        log.exception("parsing failed for %s", letter.tracing_no)
        letter.record_detail_failure("parse", e)
        return {"downloaded": downloaded, "parsed": False, "failed": True,
                "empty_from_source": False}
    except Exception as e:
        log.exception("parsing failed for %s", letter.tracing_no)
        letter.record_detail_failure("parse", e)
        return {"downloaded": downloaded, "parsed": False, "failed": True,
                "empty_from_source": False}
    letter.mark_parsed()
    return {"downloaded": downloaded, "parsed": True, "failed": False,
            "empty_from_source": False}
