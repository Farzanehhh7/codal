from django.core.management.base import BaseCommand

from letters.client import CodalClient, CodalFlagged, CodalRateLimited, CodalUnavailable
from letters.models import Letter
from letters.services import parse_letter, sync_latest
from letters.tasks import download_pending_excels


class Command(BaseCommand):
    help = "One run of the whole pipeline: sync newest letters -> download Excel -> parse. No Celery/Redis needed."

    def add_arguments(self, parser):
        parser.add_argument("--pages", type=int, default=3)
        parser.add_argument("--limit", type=int, default=20, help="max Excel downloads / parses in this run")

    def handle(self, *args, **o):
        try:
            synced = sync_latest(CodalClient(), max_pages=o["pages"])
        except CodalFlagged:
            self.stderr.write("Codal flagged us (IsAttacker). Stop and wait before the next run.")
            return
        except CodalRateLimited:
            self.stderr.write("Codal returned 429. Wait ~10 minutes before the next run.")
            return
        except CodalUnavailable as e:
            self.stderr.write(f"Codal did not respond ({e}). Try again in a few minutes.")
            return
        self.stdout.write(f"sync: {synced}")

        try:
            downloaded = download_pending_excels(limit=o["limit"])
        except (CodalRateLimited, CodalUnavailable) as e:
            self.stderr.write(f"Codal problem during downloads ({e!r}). Wait before the next run.")
            downloaded = {"downloaded": "interrupted"}
        self.stdout.write(f"download: {downloaded}")

        parsed = failed = 0
        for letter in Letter.objects.exclude(excel_file="").filter(parsed_at__isnull=True)[: o["limit"]]:
            try:
                parse_letter(letter)
                parsed += 1
            except Exception as e:  # keep going; report at the end
                failed += 1
                letter.record_detail_failure("parse", e)
                self.stderr.write(f"parse failed for {letter.tracing_no}: {e!r}")
        self.stdout.write(self.style.SUCCESS(f"parse (leftovers): ok={parsed} failed={failed}"))
