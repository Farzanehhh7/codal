"""DB services for market data: Codal symbol -> TSETMC instrument mapping, info refresh, daily price sync."""
import logging

from django.db.models import Max
from django.utils import timezone

from .excel_html import clean_text
from .market_models import DailyPrice, Instrument, SymbolMapping
from .tsetmc import (adjustment_events, parse_daily, parse_info, parse_search,
                     search_variants, smart_candidates)

log = logging.getLogger(__name__)

INCREMENTAL_DAYS = 30
_PRICE_FIELDS = ["close", "last", "first", "high", "low", "prev", "trades", "volume", "value"]
_INFO_FIELDS = ["symbol", "name", "isin", "market", "board", "sector", "shares", "estimated_eps", "sector_pe"]


def upsert_instrument(ins_code, **fields) -> Instrument:
    inst, _ = Instrument.objects.update_or_create(ins_code=str(ins_code), defaults=fields)
    return inst


def map_symbol(client, symbol: str) -> SymbolMapping:
    """Map a Codal symbol to a TSETMC instrument, cautiously.

    Exact symbol first; if that fails and the symbol carries a fund suffix
    («ثابت»/«بازار»/...), one extra search on the stripped core. Debt/bond/
    filter candidates are rejected, fuzzy matches auto-map only when unique
    and near-identical, and everything else stays for human review with the
    candidates and the reason each was not auto-mapped. Manual mappings are
    kept and cost no request.
    """
    key = clean_text(symbol)
    existing = SymbolMapping.objects.filter(symbol=key).first()
    if existing and existing.status == SymbolMapping.Status.MANUAL:
        return existing
    found, result = [], {"auto": None, "review": []}
    for variant in search_variants(key):
        found += parse_search(client.search(variant))
        result = smart_candidates(key, found)
        if result["auto"]:
            break
    inst, status = None, SymbolMapping.Status.UNMATCHED
    if result["auto"]:
        # Conservative duplicate guard: if this insCode is already mapped to a
        # DIFFERENT Codal symbol, the core-stripped match may be a second fund
        # («اعتماد» vs «اعتماد بازار») rather than the same one. Wrong prices
        # are worse than a missing mapping, so it stays ambiguous for review
        # unless a human pins it with --set.
        clash = (SymbolMapping.objects
                 .filter(instrument__ins_code=result["auto"]["ins_code"],
                         status__in=[SymbolMapping.Status.MATCHED,
                                     SymbolMapping.Status.MANUAL])
                 .exclude(symbol=key).first())
        if clash:
            result = {"auto": None, "review": [
                {**result["auto"],
                 "reason": f"insCode already mapped to {clash.symbol}; "
                           "same fund or a second fund needs human review"}]}
            status = SymbolMapping.Status.AMBIGUOUS
    if result["auto"]:
        c = result["auto"]
        inst = upsert_instrument(c["ins_code"], symbol=c["symbol"], name=c["name"])
        status, shown = SymbolMapping.Status.MATCHED, [c]
    elif status == SymbolMapping.Status.AMBIGUOUS:
        shown = result["review"][:8]
    elif any(c.get("score", 0) >= 0.92 for c in result["review"]):
        status, shown = SymbolMapping.Status.AMBIGUOUS, result["review"][:8]
    else:
        shown = result["review"][:8]
    m, _ = SymbolMapping.objects.update_or_create(
        symbol=key, defaults={"instrument": inst, "status": status, "candidates": shown}
    )
    return m


def coverage_report() -> dict:
    """Mapping coverage: matched/manual, ambiguous, unmatched, and totals."""
    counts = {s: SymbolMapping.objects.filter(status=s).count()
              for s in SymbolMapping.Status.values}
    counts["total"] = sum(counts.values())
    counts["price_rows"] = DailyPrice.objects.count()
    counts["instruments_with_prices"] = (
        DailyPrice.objects.values("instrument").distinct().count())
    return counts


def resolve_ambiguous(client, mapping: SymbolMapping, window=10) -> SymbolMapping:
    """Several instruments share one symbol (typically the old listing on a previous board + the current one).
    Pick the candidate that traded most recently; a tie or no trades at all leaves the mapping ambiguous."""
    if mapping.status != SymbolMapping.Status.AMBIGUOUS:
        return mapping
    dated = []
    for c in mapping.candidates:
        rows = [r for r in parse_daily(client.daily_prices(c["ins_code"], window)) if r.trades > 0]
        if rows:
            dated.append((max(r.date for r in rows), c))
    if not dated:
        return mapping
    top = max(d for d, _ in dated)
    winners = [c for d, c in dated if d == top]
    if len(winners) != 1:
        return mapping
    c = winners[0]
    mapping.instrument = upsert_instrument(c["ins_code"], symbol=c["symbol"], name=c["name"])
    mapping.status = SymbolMapping.Status.MATCHED
    mapping.save()
    return mapping


def set_manual(client, symbol: str, ins_code: str) -> SymbolMapping:
    """Pin a Codal symbol to a TSETMC insCode (fetches the instrument's info first)."""
    info = parse_info(client.instrument_info(ins_code))
    if info["ins_code"] != str(ins_code):
        raise ValueError(f"TSETMC returned no instrument for insCode {ins_code}")
    inst = upsert_instrument(ins_code, **{k: info[k] for k in _INFO_FIELDS}, info_fetched_at=timezone.now())
    m, _ = SymbolMapping.objects.update_or_create(
        symbol=clean_text(symbol),
        defaults={"instrument": inst, "status": SymbolMapping.Status.MANUAL, "candidates": []},
    )
    return m


def refresh_info(client, inst: Instrument) -> Instrument:
    info = parse_info(client.instrument_info(inst.ins_code))
    if info["ins_code"] != inst.ins_code:
        log.warning("info for %s returned insCode %r", inst.ins_code, info["ins_code"])
        return inst
    for k in _INFO_FIELDS:
        setattr(inst, k, info[k] if info[k] is not None else getattr(inst, k))
    inst.info_fetched_at = timezone.now()
    inst.save()
    return inst


def _upsert_prices(inst: Instrument, rows) -> int:
    objs = [DailyPrice(instrument=inst, **r._asdict()) for r in rows]
    if objs:
        DailyPrice.objects.bulk_create(
            objs, batch_size=500, update_conflicts=True,
            unique_fields=["instrument", "date"], update_fields=_PRICE_FIELDS,
        )
    return len(objs)


def incremental_window(last_date, today=None) -> int:
    """Rows to request so the window just reaches the last stored date.

    The endpoint counts trading rows, not calendar days; ~5 trading days a
    week plus a buffer for halts, clamped to [INCREMENTAL_DAYS, 250]. A
    symbol synced yesterday asks for the minimum, one idle for months asks
    for enough to bridge the gap in ONE request instead of window+full.
    """
    if last_date is None:
        return 0
    today = today or timezone.localdate()
    gap_days = max(0, (today - last_date).days)
    return min(250, max(INCREMENTAL_DAYS, int(gap_days * 5 / 7) + 10))


def sync_prices_report(client, inst: Instrument, full=False) -> dict:
    """Idempotent price sync with a coverage report.

    First run (or full=True) pulls the whole history in one request; later
    runs pull only a window sized to the gap since the last stored date and
    fall back to full history only if that window still does not reach it.
    Stored rows are upserted, never duplicated; the report counts genuinely
    new dates separately from refreshed ones.
    """
    last = inst.prices.aggregate(m=Max("date"))["m"]
    days = 0 if (full or last is None) else incremental_window(last)
    requests_made = 1
    rows = parse_daily(client.daily_prices(inst.ins_code, days))
    if days and rows and min(r.date for r in rows) > last:
        rows = parse_daily(client.daily_prices(inst.ins_code, 0))
        requests_made += 1
    existing = set(inst.prices.filter(
        date__in=[r.date for r in rows]).values_list("date", flat=True)) if rows else set()
    n = _upsert_prices(inst, rows)
    inst.prices_synced_at = timezone.now()
    inst.save(update_fields=["prices_synced_at"])
    stored = list(inst.prices.order_by("date").only("date", "close", "prev"))
    return {
        "symbol": inst.symbol, "ins_code": inst.ins_code,
        "requests": requests_made, "window": days,
        "rows_received": n, "rows_new": sum(1 for r in rows if r.date not in existing),
        "rows_stored": len(stored),
        "last_date": stored[-1].date.isoformat() if stored else None,
        # derived, no extra request: base-price jumps = dividend/capital actions
        "adjustment_events": len(adjustment_events(stored)),
    }


def sync_prices(client, inst: Instrument, full=False) -> int:
    return sync_prices_report(client, inst, full=full)["rows_received"]


def duplicate_instruments() -> list[dict]:
    """insCodes mapped from more than one Codal symbol, for human review.

    Same insCode is by definition one TSETMC instrument; the open question is
    whether every Codal symbol pointing at it really is that instrument.
    Safe rule: the mapping whose Codal symbol exactly equals the instrument
    symbol owns it; a core-stripped mapping («اعتماد بازار» -> «اعتماد») is
    only certainly the same fund when the instrument's full name carries the
    suffix too, otherwise it may be a second fund and must be reviewed
    before its prices are trusted.
    """
    from collections import defaultdict

    from .tsetmc import strip_fund_suffix, symbol_key
    by_code = defaultdict(list)
    for m in (SymbolMapping.objects.filter(instrument__isnull=False)
              .select_related("instrument").order_by("symbol")):
        by_code[m.instrument.ins_code].append(m)
    out = []
    for code, mappings in sorted(by_code.items()):
        if len(mappings) < 2:
            continue
        inst = mappings[0].instrument
        rows = []
        for m in mappings:
            if symbol_key(m.symbol) == symbol_key(inst.symbol):
                verdict = "exact symbol; owns this instrument"
            elif symbol_key(m.symbol) in symbol_key(inst.name):
                verdict = "full Codal symbol appears in instrument name; likely same fund"
            elif strip_fund_suffix(m.symbol) != m.symbol:
                verdict = "core-stripped match; REVIEW: may be a second fund"
            else:
                verdict = "REVIEW: no exact symbol or name evidence"
            rows.append({"symbol": m.symbol, "status": m.status, "verdict": verdict})
        out.append({"ins_code": code, "instrument_symbol": inst.symbol,
                    "instrument_name": inst.name, "mappings": rows})
    return out
