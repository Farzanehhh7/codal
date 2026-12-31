"""Print the coverage audit: how complete is the extracted data, in numbers."""
import json

from django.core.management.base import BaseCommand

from letters.audit import coverage_audit


class Command(BaseCommand):
    help = "Report extraction coverage: sync gap, download/parse, snapshot completeness, unknown labels."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="machine-readable output")

    def handle(self, *args, **o):
        a = coverage_audit()
        if o["json"]:
            self.stdout.write(json.dumps(a, ensure_ascii=False, default=str, indent=2))
            return
        pct = lambda n, d: f"{100 * n / d:.1f}%" if d else "-"  # noqa: E731
        w = self.stdout.write
        w(f"letters: {a['letters_total']}  newest: {a['newest_letter_at']}")
        w(f"sync gap pending: {a['gap_pending']} (resume page {a['resume_page']})")
        w(f"selected codes {a['selected_codes']}: {a['selected_letters']} letters with Excel, "
          f"downloaded {a['selected_downloaded']} ({pct(a['selected_downloaded'], a['selected_letters'])}), "
          f"parsed {a['selected_parsed']} ({pct(a['selected_parsed'], a['selected_letters'])})")
        w(f"  detail status: {a['selected_detail_status']}")
        w(f"snapshots: {a['snapshots_total']} across {a['symbols_with_snapshots']} symbols")
        for entity, row in sorted(a["snapshots_by_entity"].items()):
            missing = ", ".join(f"{k}={v}" for k, v in row.items() if k != "total" and v)
            w(f"  {entity}: {row['total']} snapshots" + (f"  missing: {missing}" if missing else "  complete"))
        w(f"symbols whose latest own snapshot misses revenue/net income: {len(a['latest_snapshot_missing'])}")
        for row in a["latest_snapshot_missing"][:20]:
            w(f"  {row['symbol']} {row['period_end']} missing {row['missing']}")
        w("most common unknown income labels:")
        for row in a["unknown_income_labels"]:
            w(f"  {row['count']:>5}  {row['label']}")
