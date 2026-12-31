import requests
from django.core.management.base import BaseCommand, CommandError

from letters.excel_html import clean_text
from letters.market import (coverage_report, duplicate_instruments, map_symbol,
                            resolve_ambiguous, set_manual)
from letters.market_models import SymbolMapping
from letters.models import Letter
from letters.tsetmc import TsetmcBlocked, TsetmcClient, TsetmcRateLimited


class Command(BaseCommand):
    help = ("Map Codal symbols to TSETMC instruments (exact symbol match). Unmatched / ambiguous ones are listed "
            "for review; fix them with --set SYMBOL=INSCODE (insCode is the number in tsetmc.com/instInfo/<insCode>).")

    def add_arguments(self, parser):
        parser.add_argument("--symbol", nargs="*", help="only these Codal symbols")
        parser.add_argument("--limit", type=int, default=50, help="max symbols searched in this run")
        parser.add_argument("--retry", action="store_true", help="also search again symbols that were unmatched/ambiguous")
        parser.add_argument("--set", nargs="*", metavar="SYMBOL=INSCODE", help="pin symbols by hand (never overwritten later)")
        parser.add_argument("--resolve", action="store_true",
                            help="for ambiguous symbols pick the instrument that traded most recently (ties stay ambiguous)")
        parser.add_argument("--show", action="store_true", help="print counts and the symbols that need review")
        parser.add_argument("--duplicates", action="store_true",
                            help="list insCodes mapped from several Codal symbols, with a review verdict; searches nothing")

    def handle(self, *args, **o):
        if o["duplicates"]:
            for d in duplicate_instruments():
                self.stdout.write(f"{d['ins_code']} {d['instrument_symbol']} [{d['instrument_name']}]")
                for r in d["mappings"]:
                    self.stdout.write(f"  {r['symbol']} [{r['status']}]: {r['verdict']}")
            return
        client = TsetmcClient()
        try:
            for pair in o["set"] or []:
                sym, _, code = pair.rpartition("=")
                if not sym or not code.strip().isdigit():
                    raise CommandError(f"bad --set value {pair!r}; use SYMBOL=INSCODE")
                m = set_manual(client, sym, code.strip())
                self.stdout.write(self.style.SUCCESS(f"set {m.symbol} -> {m.instrument}"))
            if not o["set"]:
                self._search(client, o)
            if o["resolve"]:
                self._resolve(client)
        except TsetmcRateLimited:
            self.stderr.write("TSETMC returned 429. Wait a few minutes before the next run.")
        except requests.HTTPError as e:
            self.stderr.write(f"TSETMC answered {e.response.status_code}: is the insCode a real number from tsetmc.com/instInfo/<insCode>? Nothing was saved.")
        except TsetmcBlocked as e:
            self.stderr.write(f"{e}. Open tsetmc.com in your browser from the same machine to check.")
        # coverage after every run, including a 429 stop: what is mapped,
        # what still needs review, and how much price data exists
        self.stdout.write(f"coverage: {coverage_report()}")
        if o["show"]:
            self._show()

    def _search(self, client, o):
        if o["symbol"]:
            symbols = [clean_text(s) for s in o["symbol"]]
        else:
            all_syms = {clean_text(s) for s in Letter.objects.order_by().values_list("symbol", flat=True).distinct()}
            done = set(SymbolMapping.objects.values_list("symbol", flat=True))
            if o["retry"]:
                done -= set(SymbolMapping.objects.filter(
                    status__in=[SymbolMapping.Status.UNMATCHED, SymbolMapping.Status.AMBIGUOUS]).values_list("symbol", flat=True))
            symbols = sorted(all_syms - done)
        for sym in symbols[: o["limit"]]:
            m = map_symbol(client, sym)
            self.stdout.write(f"{m.symbol}: {m.status}" + (f" -> {m.instrument.ins_code}" if m.instrument else ""))
        left = max(0, len(symbols) - o["limit"])
        if left:
            self.stdout.write(f"{left} more symbols not searched yet (raise --limit or run again)")

    def _resolve(self, client):
        for m in SymbolMapping.objects.filter(status=SymbolMapping.Status.AMBIGUOUS).order_by("symbol"):
            m = resolve_ambiguous(client, m)
            self.stdout.write(f"{m.symbol}: {m.status}" + (f" -> {m.instrument.ins_code}" if m.instrument else " (tie or no trades; use --set)"))

    def _show(self):
        counts = {s: SymbolMapping.objects.filter(status=s).count() for s in SymbolMapping.Status.values}
        self.stdout.write(f"mappings: {counts}")
        for m in SymbolMapping.objects.filter(status__in=["unmatched", "ambiguous"]).order_by("status", "symbol"):
            cands = "; ".join(
                f"{c['symbol']}={c['ins_code']} [{c['name']} | flow {c['flow']}"
                + (f" | {c['reason']}" if c.get("reason") else "") + "]"
                for c in m.candidates) or "-"
            self.stdout.write(f"  [{m.status}] {m.symbol}  candidates: {cands}")
