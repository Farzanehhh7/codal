import logging

from django.core.management.base import BaseCommand
from django.db.models import F, Q
from django.utils import timezone

from letters.excel_html import clean_text
from letters.market import coverage_report, refresh_info, sync_prices_report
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
        parser.add_argument("--info-max-age-days", type=int, default=7,
                            help="skip the info request when info is fresher than this (default 7; 0 = always refresh)")

    def handle(self, *args, **o):
        usable = [SymbolMapping.Status.MATCHED, SymbolMapping.Status.MANUAL]
        qs = Instrument.objects.filter(symbol_mappings__status__in=usable).distinct()
        if o["symbol"]:
            names = [clean_text(s) for s in o["symbol"]]
            qs = qs.filter(Q(symbol__in=names) | Q(symbol_mappings__symbol__in=names)).distinct()
        qs = qs.order_by(F("prices_synced_at").asc(nulls_first=True), "symbol")[: o["limit"]]   # never-synced first
        client, ok, new_rows = TsetmcClient(), 0, 0
        for inst in qs:
            try:
                fresh = (inst.info_fetched_at and o["info_max_age_days"] > 0 and
                         (timezone.now() - inst.info_fetched_at).days < o["info_max_age_days"])
                if not o["no_info"] and not fresh:
                    refresh_info(client, inst)
                report = sync_prices_report(client, inst, full=o["full"])
                n, new_rows = report["rows_received"], new_rows + report["rows_new"]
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
            self.stdout.write(f"{inst.symbol} ({inst.ins_code}): {n} rows ({report['rows_new']} new), {report['rows_stored']} stored, last {report['last_date']}")
        self.stdout.write(self.style.SUCCESS(f"synced {ok} instruments, {new_rows} new price rows"))
        self.stdout.write(f"coverage: {coverage_report()}")
