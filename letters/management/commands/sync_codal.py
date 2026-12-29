from django.core.management.base import BaseCommand

from letters.client import CodalClient
from letters.services import sync_latest


class Command(BaseCommand):
    help = "Fetch the newest Codal letters (no Celery needed). Start with --pages 1."

    def add_arguments(self, parser):
        parser.add_argument("--pages", type=int, default=1)

    def handle(self, *args, **opts):
        result = sync_latest(CodalClient(), max_pages=opts["pages"])
        self.stdout.write(self.style.SUCCESS(f"done: {result}"))
        if result.get("gap_suspected"):
            self.stdout.write(self.style.ERROR(
                "WARNING: new letters were still coming at the page cap; a gap may remain — run again or backfill."
            ))
