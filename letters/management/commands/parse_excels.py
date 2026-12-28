from django.core.management.base import BaseCommand

from letters.models import Letter
from letters.services import parse_letter


class Command(BaseCommand):
    help = "Parse downloaded Excel/HTML files into tables and lines. Use --show to print a summary."

    def add_arguments(self, parser):
        parser.add_argument("--tracing-no", type=int, nargs="*", help="only these letters (re-parses them)")
        parser.add_argument("--limit", type=int, default=50)
        parser.add_argument("--reparse", action="store_true", help="also re-parse already parsed letters")
        parser.add_argument("--show", action="store_true", help="print tables and first lines")
        parser.add_argument("--raw", action="store_true", help="with --show: also print raw rows of other/explanation tables")

    def handle(self, *args, **o):
        qs = Letter.objects.exclude(excel_file="")
        if o["tracing_no"]:
            qs = qs.filter(tracing_no__in=o["tracing_no"])
        elif not o["reparse"]:
            qs = qs.filter(parsed_at__isnull=True)
        for letter in qs.order_by("-published_at")[: o["limit"]]:
            try:
                res = parse_letter(letter)
            except Exception as e:
                letter.record_detail_failure("parse", e)
                self.stderr.write(f"{letter.tracing_no} {letter.symbol}: ERROR {e!r}")
                continue
            self.stdout.write(f"{letter.tracing_no} {letter.symbol} {letter.letter_code}: {res}")
            if o["show"]:
                for t in letter.tables.all():
                    self.stdout.write(f"  [{t.order}] kind={t.kind} consolidated={t.is_consolidated} heading={t.heading!r} rows={len(t.rows)} lines={t.lines.count()}")
                    if t.headers:
                        self.stdout.write(f"      headers: {t.headers}")
                    for ln in t.lines.all()[:4]:
                        self.stdout.write(f"      {ln.label[:40]} | {ln.v1} | {ln.v2} | {ln.v3} | {ln.pct_change}")
                    if o["raw"] and t.kind in ("other", "explanation"):
                        for r in t.rows[:6]:
                            self.stdout.write("      RAW: " + " | ".join(c[:60] for c in r if c))
