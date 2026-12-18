import logging

from django.core.management.base import BaseCommand
from django.db.models import F, Q

from letters.excel_html import clean_text
from letters.market import refresh_info, sync_prices
from letters.market_models import Instrument, SymbolMapping
from letters.tsetmc import TsetmcBlocked, TsetmcClient, TsetmcRateLimited

log = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Download TSETMC info + daily prices for mapped instruments (run map_symbols first). Idempotent."

    def add_arguments(self, parser):
        parser.add_argument("--symbol", nargs="*", help="only these symbols (Codal or TSETMC spelling)")
        parser.add_argument("--limit", type=int, default=30, help="max instruments in this run (least recently synced first)")
        parser.add_argument("--full", action="store_true", help="re-download the whole history")
        parser.add_argument("--no-info", action="store_true", help="skip the instrument info request")

    def handle(self, *args, **o):
        usable = [SymbolMapping.Status.MATCHED, SymbolMapping.Status.MANUAL]
        qs = Instrument.objects.filter(symbol_mappings__status__in=usable).distinct()
        if o["symbol"]:
            names = [clean_text(s) for s in o["symbol"]]
            qs = qs.filter(Q(symbol__in=names) | Q(symbol_mappings__symbol__in=names)).distinct()
        qs = qs.order_by(F("prices_synced_at").asc(nulls_first=True), "symbol")[: o["limit"]]   # never-synced first
        client, ok = TsetmcClient(), 0
        for inst in qs:
            try:
                if not o["no_info"]:
                    refresh_info(client, inst)
                n = sync_prices(client, inst, full=o["full"])
            except TsetmcRateLimited:
                self.stderr.write("TSETMC returned 429. Stop and wait a few minutes.")
                break
            except TsetmcBlocked as e:
                self.stderr.write(f"{e}. Check tsetmc.com in your browser from this machine.")
                break
            except Exception as e:  # keep going, report
                log.exception("price sync failed for %s", inst)
                self.stderr.write(f"{inst.symbol}: ERROR {e!r}")
                continue
            ok += 1
            self.stdout.write(f"{inst.symbol} ({inst.ins_code}): {n} rows, {inst.prices.count()} stored")
        self.stdout.write(self.style.SUCCESS(f"synced {ok} instruments"))
