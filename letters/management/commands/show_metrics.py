from django.core.management.base import BaseCommand

from letters.models import FinancialSnapshot


def f(x, nd=2):
    return "-" if x is None else f"{x:.{nd}f}"


class Command(BaseCommand):
    help = "Print financial snapshots (key figures in million rials and ratios)."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=40)
        parser.add_argument("--entity", choices=["operating", "fund", "other"])
        parser.add_argument("--symbol")

    def handle(self, *args, **o):
        qs = FinancialSnapshot.objects.all()
        if o["entity"]:
            qs = qs.filter(entity_type=o["entity"])
        if o["symbol"]:
            qs = qs.filter(symbol=o["symbol"])
        self.stdout.write("symbol | scope | months | entity | revenue(Mrial) | net_inc(Mrial) | gross | oper | net | current | debt | rev.growth | unit | audited(current col)")
        for s in qs[: o["limit"]]:
            self.stdout.write(
                f"{s.symbol} | {'cons' if s.is_consolidated else 'stand'}{(' SUB:' + s.subject_company) if s.subject_company else ''} | {s.period_months} | {s.entity_type} | "
                f"{f(s.revenue, 0)} | {f(s.net_income, 0)} | {f(s.gross_margin)} | {f(s.operating_margin)} | {f(s.net_margin)} | "
                f"{f(s.current_ratio)} | {f(s.debt_ratio)} | {f(s.revenue_growth)} | {'assumed' if s.unit_assumed else 'file'} | {'-' if s.current_audited is None else ('yes' if s.current_audited else 'NO')}"
            )
