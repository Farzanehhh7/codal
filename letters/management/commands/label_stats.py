from django.core.management.base import BaseCommand
from django.db.models import Count, Max

from letters.models import Letter, StatementLine


class Command(BaseCommand):
    help = "Show how common each statement line label is across parsed letters (to design ratios)."

    def add_arguments(self, parser):
        parser.add_argument("--kind", nargs="*", default=["income", "balance"],
                            help="income balance cashflow comprehensive")
        parser.add_argument("--top", type=int, default=30)
        parser.add_argument("--consolidated", choices=["yes", "no", "any"], default="any")

    def handle(self, *args, **o):
        for kind in o["kind"]:
            lines = StatementLine.objects.filter(kind=kind)
            if o["consolidated"] != "any":
                lines = lines.filter(is_consolidated=(o["consolidated"] == "yes"))
            total = lines.values("letter").distinct().count()
            self.stdout.write(f"\n== {kind} ({o['consolidated']}): {total} letters ==")
            rows = (
                lines.values("label_key")
                .annotate(n=Count("letter", distinct=True), sample=Max("label"))
                .order_by("-n", "label_key")[: o["top"]]
            )
            for r in rows:
                self.stdout.write(f"  {r['n']:>3}/{total}  {r['sample'][:70]}")
