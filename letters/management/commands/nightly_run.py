"""One safe, idempotent nightly run; resumable after any interruption.

Order: Codal sync -> history backfill rounds -> symbol mapping -> price sync
-> coverage report. Every step is bounded, already-done work is skipped by
the underlying services, and a 429 from either source stops that step (and
the run) immediately instead of hammering; the next run resumes where this
one stopped because progress lives in the database, not in this process.
"""
import logging

from django.core.management.base import BaseCommand
from django.db.models import F
from django.utils import timezone

from letters.client import CodalClient, CodalFlagged, CodalRateLimited, CodalUnavailable
from letters.excel_html import clean_text
from letters.market import coverage_report, map_symbol, refresh_info, sync_prices_report
from letters.market_models import Instrument, SymbolMapping
from letters.models import Letter
from letters.services import sync_latest
from letters.tasks import download_pending_excels
from letters.tsetmc import TsetmcBlocked, TsetmcClient, TsetmcRateLimited

log = logging.getLogger(__name__)


class Command(BaseCommand):
    help = ("Nightly run: sync Codal, backfill history in bounded rounds, map new symbols, "
            "sync prices, print coverage. Safe to interrupt and re-run; stops on 429.")

    def add_arguments(self, parser):
        parser.add_argument("--pages", type=int, default=5, help="Codal sync pages")
        parser.add_argument("--backfill-rounds", type=int, default=10,
                            help="max backfill rounds this run")
        parser.add_argument("--backfill-limit", type=int, default=50,
                            help="letters per backfill round")
        parser.add_argument("--map-limit", type=int, default=50,
                            help="max unmapped symbols to search this run")
        parser.add_argument("--price-limit", type=int, default=100,
                            help="max instruments to price-sync this run (least recent first)")
        parser.add_argument("--skip-sync", action="store_true")
        parser.add_argument("--skip-backfill", action="store_true")
        parser.add_argument("--skip-market", action="store_true",
                            help="skip TSETMC mapping and price sync")

    def handle(self, *args, **o):
        stopped = None
        if not o["skip_sync"]:
            stopped = self._sync(o)
        if not stopped and not o["skip_backfill"]:
            stopped = self._backfill(o)
        if not stopped and not o["skip_market"]:
            stopped = self._market(o)
        self.stdout.write(f"coverage: {coverage_report()}")
        if stopped:
            self.stderr.write(f"stopped early: {stopped}. Re-run to resume; "
                              "finished work is not repeated.")
        else:
            self.stdout.write(self.style.SUCCESS("nightly run complete"))

    def _sync(self, o):
        try:
            result = sync_latest(CodalClient(), max_pages=o["pages"])
        except CodalRateLimited:
            return "Codal 429 during sync"
        except CodalFlagged:
            return "Codal flagged us (IsAttacker) during sync"
        except CodalUnavailable as e:
            return f"Codal unavailable during sync ({e})"
        self.stdout.write(f"sync: {result}")
        if result.get("gap_suspected"):
            self.stderr.write("WARNING: sync gap suspected; backfill will keep filling.")
        return None

    def _backfill(self, o):
        for round_no in range(1, o["backfill_rounds"] + 1):
            result = download_pending_excels(limit=o["backfill_limit"])
            self.stdout.write(f"backfill round {round_no}: {result}")
            if result.get("rate_limited"):
                return "Codal 429 during backfill"
            if result.get("remaining", 0) <= 0 or result.get("batch", 0) == 0:
                break
        return None

    def _market(self, o):
        client = TsetmcClient()
        all_syms = {clean_text(s) for s in
                    Letter.objects.order_by().values_list("symbol", flat=True).distinct()}
        done = set(SymbolMapping.objects.values_list("symbol", flat=True))
        todo = sorted(all_syms - done)[: o["map_limit"]]
        try:
            for sym in todo:
                m = map_symbol(client, sym)
                self.stdout.write(f"map {m.symbol}: {m.status}")
        except TsetmcRateLimited:
            return "TSETMC 429 during mapping"
        except TsetmcBlocked as e:
            return f"TSETMC blocked during mapping ({e})"

        usable = [SymbolMapping.Status.MATCHED, SymbolMapping.Status.MANUAL]
        instruments = (Instrument.objects.filter(symbol_mappings__status__in=usable)
                       .distinct()
                       .order_by(F("prices_synced_at").asc(nulls_first=True), "symbol")
                       [: o["price_limit"]])
        new_rows = 0
        for inst in instruments:
            try:
                fresh = (inst.info_fetched_at and
                         (timezone.now() - inst.info_fetched_at).days < 7)
                if not fresh:
                    refresh_info(client, inst)
                report = sync_prices_report(client, inst)
            except TsetmcRateLimited:
                self.stdout.write(f"prices: {new_rows} new rows before stop")
                return "TSETMC 429 during price sync"
            except TsetmcBlocked as e:
                return f"TSETMC blocked during price sync ({e})"
            except Exception as e:  # one bad instrument must not kill the night
                log.exception("nightly price sync failed for %s", inst)
                self.stderr.write(f"{inst.symbol}: ERROR {e!r}")
                continue
            new_rows += report["rows_new"]
        self.stdout.write(f"prices: {new_rows} new rows")
        return None
