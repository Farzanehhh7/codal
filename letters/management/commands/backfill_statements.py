from collections import Counter

from django.core.management.base import BaseCommand

from letters import backfill
from letters.client import CodalClient, CodalFlagged, CodalRateLimited, CodalUnavailable
from letters.excel_html import clean_text
from letters.market_models import SymbolMapping
from letters.parsing import norm


class Command(BaseCommand):
    help = ("Fetch the financial-statement letters (ن-10) of the mapped symbols from Codal, then download and parse the "
            "newest few per symbol. Start with --dry-run --symbol سامان to check that Codal's filter works.")

    def add_arguments(self, parser):
        parser.add_argument("--symbol", nargs="*", help="Codal symbols (default: mapped symbols that still lack statements)")
        parser.add_argument("--all", action="store_true", help="include symbols that already have enough parsed statements")
        parser.add_argument("--limit", type=int, default=10, help="max symbols in this run")
        parser.add_argument("--per-symbol", type=int, default=6, help="newest statement PERIODS to download per symbol (own statements only); the newest annual one is always added")
        parser.add_argument("--since-days", type=int, default=800)
        parser.add_argument("--pages", type=int, default=5, help="max search pages per symbol")
        parser.add_argument("--letter-type", default=backfill.LETTER_TYPE, help="Codal LetterType filter (6 = financial statements ن-10); '' to omit it")
        parser.add_argument("--reporting-type", default=backfill.REPORTING_TYPE, help="Codal ReportingType filter (omitted by default: it did not filter anything)")
        parser.add_argument("--no-download", action="store_true", help="only store the letter list")
        parser.add_argument("--dry-run", action="store_true", help="fetch page 1 for the first symbol and print what came back; writes nothing")

    def handle(self, *args, **o):
        since = backfill.since_days(o["since_days"])
        mapped = list(SymbolMapping.objects.filter(status__in=["matched", "manual"]).order_by("symbol").values_list("symbol", flat=True))
        symbols = [clean_text(s) for s in o["symbol"]] if o["symbol"] else mapped
        if not o["symbol"] and not o["all"]:
            symbols = backfill.symbols_needing_statements(symbols, since, o["per_symbol"])
        symbols = symbols[: o["limit"]]
        if not symbols:
            self.stdout.write("nothing to do")
            return
        client = CodalClient()
        try:
            if o["dry_run"]:
                return self._dry_run(client, symbols[0], o)
            for sym in symbols:
                try:
                    res = backfill.backfill_symbol(client, sym, since, o["letter_type"], o["reporting_type"], o["pages"])
                    done = parsed = 0
                    if not o["no_download"]:
                        for letter in backfill.pending_letters(sym, since, o["per_symbol"]):
                            done += 1
                            parsed += backfill.download_and_parse(client, letter)
                except CodalUnavailable as e:
                    # Transient: this symbol's letters stay PENDING for the next
                    # run; the remaining symbols still get their chance.
                    self.stderr.write(f"{sym}: Codal unavailable ({e}); skipped for now, will retry next run.")
                    continue
                self.stdout.write(
                    f"{sym}: pages={res['pages']} found={res['found']} new={res['new']} downloaded={done} parsed={parsed} "
                    f"updated={res['updated']} skipped={res['skipped']} failed={res['failed']}"
                )
        except CodalFlagged:
            self.stderr.write("Codal flagged us (IsAttacker). Stop and wait before the next run.")
        except CodalRateLimited:
            self.stderr.write("Codal returned 429. Wait ~10 minutes, then run again (finished symbols are skipped).")
        except CodalUnavailable as e:
            self.stderr.write(f"Codal unavailable ({e}). Try again in a few minutes.")

    def _dry_run(self, client, symbol, o):
        extra = backfill.search_params(symbol, o["letter_type"], o["reporting_type"])
        data = client.fetch_page(1, **extra)
        items = data.get("Letters", [])
        self.stdout.write(f"params: {extra}\nTotal={data.get('Total')} letters, {data.get('Page')} pages; page 1 holds {len(items)}")
        self.stdout.write(f"symbols in result: {dict(Counter(norm(i.get('Symbol')) for i in items))}")
        self.stdout.write(f"letter codes: {dict(Counter(norm(i.get('LetterCode')) for i in items))}")
        good = all(norm(i.get("LetterCode")) == backfill.STATEMENT_CODE for i in items) and items
        self.stdout.write("FILTER OK: every letter is ن-10" if good else "FILTER NOT RESTRICTING to ن-10: send me this output")
        for i in items[:6]:
            self.stdout.write(f"  {i.get('TracingNo')} {norm(i.get('LetterCode'))} {norm(i.get('PublishDateTime'))} {norm(i.get('Title'))[:90]}")
