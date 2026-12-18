"""DB services for market data: Codal symbol -> TSETMC instrument mapping, info refresh, daily price sync."""
import logging

from django.db.models import Max
from django.utils import timezone

from .excel_html import clean_text
from .market_models import DailyPrice, Instrument, SymbolMapping
from .tsetmc import parse_daily, parse_info, parse_search, pick_candidates

log = logging.getLogger(__name__)

INCREMENTAL_DAYS = 30
_PRICE_FIELDS = ["close", "last", "first", "high", "low", "prev", "trades", "volume", "value"]
_INFO_FIELDS = ["symbol", "name", "isin", "market", "board", "sector", "shares", "estimated_eps", "sector_pe"]


def upsert_instrument(ins_code, **fields) -> Instrument:
    inst, _ = Instrument.objects.update_or_create(ins_code=str(ins_code), defaults=fields)
    return inst


def map_symbol(client, symbol: str) -> SymbolMapping:
    """Search TSETMC for a Codal symbol; one exact non-derivative match -> matched. Manual mappings are kept."""
    key = clean_text(symbol)
    existing = SymbolMapping.objects.filter(symbol=key).first()
    if existing and existing.status == SymbolMapping.Status.MANUAL:
        return existing
    found = parse_search(client.search(key))
    cands = pick_candidates(key, found)
    inst, status = None, SymbolMapping.Status.UNMATCHED
    if len(cands) == 1:
        c = cands[0]
        inst = upsert_instrument(c["ins_code"], symbol=c["symbol"], name=c["name"])
        status = SymbolMapping.Status.MATCHED
        shown = cands
    elif len(cands) > 1:
        status, shown = SymbolMapping.Status.AMBIGUOUS, cands
    else:
        shown = [c for c in found if c["flow"] != 3][:5]   # nearest non-derivative hits, for the human reviewer
    m, _ = SymbolMapping.objects.update_or_create(
        symbol=key, defaults={"instrument": inst, "status": status, "candidates": shown}
    )
    return m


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


def sync_prices(client, inst: Instrument, full=False) -> int:
    """Idempotent. First run (or full=True) pulls the whole history; later runs pull a short window and
    fall back to the full history if that window does not reach the last stored date (gap)."""
    last = inst.prices.aggregate(m=Max("date"))["m"]
    days = 0 if (full or last is None) else INCREMENTAL_DAYS
    rows = parse_daily(client.daily_prices(inst.ins_code, days))
    if days and rows and min(r.date for r in rows) > last:
        rows = parse_daily(client.daily_prices(inst.ins_code, 0))
    n = _upsert_prices(inst, rows)
    inst.prices_synced_at = timezone.now()
    inst.save(update_fields=["prices_synced_at"])
    return n
