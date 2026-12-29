"""Remove national / registration codes from already-stored table rows.

New parses redact at storage time (letters.privacy); this cleans rows stored
before that. The downloaded Excel files themselves are left untouched.
"""
from django.core.management.base import BaseCommand

from letters.models import StatementTable
from letters.privacy import redact_rows


class Command(BaseCommand):
    help = "Redact personal ID codes (کد ملی / شناسه ملی / شماره ثبت) from stored table rows."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="only count what would be redacted")

    def handle(self, *args, **o):
        tables = cells = 0
        for t in StatementTable.objects.all().iterator():
            rows, n = redact_rows(t.rows or [])
            headers, nh = redact_rows([t.headers]) if t.headers else (None, 0)
            if n + nh == 0:
                continue
            tables += 1
            cells += n + nh
            if not o["dry_run"]:
                t.rows = rows
                if headers:
                    t.headers = headers[0]
                t.save(update_fields=["rows", "headers"])
        verb = "would redact" if o["dry_run"] else "redacted"
        self.stdout.write(f"{verb} {cells} ID cells in {tables} tables")
