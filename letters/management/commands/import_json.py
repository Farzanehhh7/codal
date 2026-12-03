import json

from django.core.management.base import BaseCommand

from letters.services import store_items


class Command(BaseCommand):
    help = "Import a saved Codal search response (JSON file) — handy for offline testing."

    def add_arguments(self, parser):
        parser.add_argument("path")

    def handle(self, *args, **opts):
        with open(opts["path"], encoding="utf-8") as f:
            data = json.load(f)
        n = store_items(data["Letters"])
        self.stdout.write(self.style.SUCCESS(f"imported {n} new letters"))
