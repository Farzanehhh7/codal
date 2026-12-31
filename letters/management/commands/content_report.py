from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from letters.content_report import DEFAULT_MIN_REVENUE, build_content_report


class Command(BaseCommand):
    help = "Build a Persian Markdown content report from existing financial snapshots."

    def add_arguments(self, parser):
        parser.add_argument("--output", default="content-report.md",
                            help="Markdown output path (default: content-report.md)")
        parser.add_argument("--limit", type=int, default=15,
                            help="Rows per section (default: 15)")
        parser.add_argument("--min-revenue", default=str(DEFAULT_MIN_REVENUE),
                            help="Minimum revenue in million rials for the net-margin ranking")

    def handle(self, *args, **o):
        try:
            min_revenue = Decimal(o["min_revenue"])
        except InvalidOperation:
            raise CommandError("--min-revenue must be a number (million rials)")
        if o["limit"] < 1:
            raise CommandError("--limit must be at least 1")
        text = build_content_report(limit=o["limit"], min_revenue=min_revenue)
        path = Path(o["output"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        self.stdout.write(str(path.resolve()))
