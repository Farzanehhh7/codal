"""Breadth-first backfill: latest statement letter of every symbol first."""
import time

from django.core.management.base import BaseCommand

from letters.client import CodalFlagged, CodalRateLimited
from letters.tasks import download_latest_per_symbol, latest_pending_letters


class Command(BaseCommand):
    help = "Download+parse the latest statement letter per symbol, in batches."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=50, help="symbols per batch")
        parser.add_argument("--rounds", type=int, default=1, help="batches to run")
        parser.add_argument("--sleep", type=int, default=30, help="seconds between batches")

    def handle(self, *args, **o):
        for round_no in range(1, o["rounds"] + 1):
            remaining = len(latest_pending_letters(limit=100000))
            self.stdout.write(f"round {round_no}: symbols still missing latest statement: {remaining}")
            if not remaining:
                break
            try:
                result = download_latest_per_symbol(limit=o["limit"])
            except CodalRateLimited:
                self.stderr.write("Codal returned 429. Stopping; wait before the next run.")
                return
            except CodalFlagged:
                self.stderr.write("Codal flagged us (IsAttacker). Stopping.")
                return
            self.stdout.write(f"  {result}")
            if round_no < o["rounds"]:
                time.sleep(o["sleep"])
