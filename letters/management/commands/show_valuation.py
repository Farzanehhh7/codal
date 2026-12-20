from django.core.management.base import BaseCommand

from letters.market_models import SymbolMapping
from letters.valuation import SCOPES, valuation


def f(x, nd=2):
    return "-" if x is None else f"{x:.{nd}f}"


class Command(BaseCommand):
    help = ("Print P/E, P/B and market cap from the latest Codal statements + latest TSETMC price. "
            "eps/tsetmc compares our TTM EPS with TSETMC's own (1.00 = identical).")

    def add_arguments(self, parser):
        parser.add_argument("--symbol", nargs="*", help="Codal symbols (default: all mapped)")
        parser.add_argument("--scope", choices=["both", "consolidated", "standalone"], default="both")
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **o):
        symbols = o["symbol"] or list(
            SymbolMapping.objects.filter(status__in=["matched", "manual"]).order_by("symbol").values_list("symbol", flat=True))
        scopes = list(SCOPES) if o["scope"] == "both" else [o["scope"]]
        self.stdout.write("symbol | scope | period | m | price date | close | eps(ours) | eps(tsetmc) | eps/tsetmc | P/E | P/B | mcap(B rial) | op/net | margin | note")
        shown = 0
        for sym in symbols:
            for scope in scopes:
                v = valuation(sym, SCOPES[scope])
                if v is None:
                    continue
                self.stdout.write(
                    f"{v['symbol']} | {scope[:4]} | {v['period_end']} | {v['period_months']} | {v['price_date'] or '-'} | "
                    f"{f(v['close'], 0)} | {f(v['eps'], 0)} | {f(v['tsetmc_eps'], 0)} | {f(v['eps_vs_tsetmc'])} | "
                    f"{f(v['pe'], 1)} | {f(v['pb'])} | {f(v['market_cap'] / 1000 if v['market_cap'] is not None else None, 0)} | "
                    f"{f(v['core_share'])} | {f(v['net_margin'])} | {v['note']}"
                )
                shown += 1
            if shown >= o["limit"]:
                break
