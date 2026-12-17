"""Read-only JSON API. Never exposes raw JSON, raw table rows (board members' national codes) or files."""
from decimal import Decimal

from django.db.models import Count, Max, Q
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import serializers
from rest_framework.decorators import action, api_view
from rest_framework.generics import ListAPIView
from rest_framework.response import Response
from rest_framework.viewsets import ReadOnlyModelViewSet

from .api_support import ApiKeyOrOpen, Pagination  # noqa: F401  (re-exported)
from .api_serializers import LetterSerializer, LineSerializer, SnapshotSerializer, SymbolSerializer
from .excel_html import clean_text, squash
from .product_sales import extract_product_sales
from .models import FinancialSnapshot, Letter, StatementTable
from .selectors import latest_per_key

TYPED_KINDS = ("income", "comprehensive", "balance", "cashflow")


_ID_HINTS = tuple(squash(h) for h in ("کد ملی", "شماره ثبت", "شمارۀ ثبت", "شناسه ملی"))


def _has_personal_data(table):
    """True for tables that may hold national / registration codes (board members, signatories ...).

    Privacy first, so deliberately broad: the board kind, a header row mentioning such a code, or any bare
    10-11 digit cell (money in Codal files always carries thousands separators, so a bare long number is an ID).
    """
    if table.kind == "board":
        return True
    for row in table.rows:
        for cell in row:
            if cell and cell.isdigit() and len(cell) in (10, 11):
                return True
    for row in table.rows[:3]:
        for cell in row:
            key = squash(cell or "")
            if any(h in key for h in _ID_HINTS):
                return True
    return False


def _bool(value):
    if value is None:
        return None
    v = value.strip().lower()
    if v in ("1", "true", "yes", "y"):
        return True
    if v in ("0", "false", "no", "n"):
        return False
    raise serializers.ValidationError({"detail": f"invalid boolean: {value!r}"})


def _symbols(value):
    return [clean_text(x) for x in value.split(",") if x.strip()]


def _apply_ordering(qs, raw, allowed, default):
    fields = [f.strip() for f in (raw or "").split(",") if f.strip()] or default
    for f in fields:
        if f.lstrip("-") not in allowed:
            raise serializers.ValidationError({"detail": f"cannot order by {f!r}; allowed: {sorted(allowed)}"})
    return qs.order_by(*fields)


SNAPSHOT_ORDER = {
    "published_at", "symbol", "period_end_jalali", "is_consolidated", "revenue", "net_income", "total_assets", "equity",
    "gross_margin", "operating_margin", "net_margin", "current_ratio", "debt_ratio", "equity_ratio",
    "revenue_growth", "net_income_growth",
}
LETTER_ORDER = {"published_at", "symbol", "tracing_no", "letter_code"}


class SnapshotViewSet(ReadOnlyModelViewSet):
    """Key figures (million rials) and ratios per letter and scope.

    Filters: symbol (comma list), scope=consolidated|standalone, entity_type, own=true|false, audited=true|false,
    period_end (e.g. 1405/06/31), period_months, latest=true (newest per company/period/scope), ordering.
    """

    serializer_class = SnapshotSerializer
    queryset = FinancialSnapshot.objects.select_related("letter")

    def get_queryset(self):
        qs, p = super().get_queryset(), self.request.query_params
        if p.get("symbol"):
            qs = qs.filter(symbol__in=_symbols(p["symbol"]))
        scope = p.get("scope")
        if scope:
            if scope not in ("consolidated", "standalone"):
                raise serializers.ValidationError({"detail": "scope must be consolidated or standalone"})
            qs = qs.filter(is_consolidated=(scope == "consolidated"))
        if p.get("entity_type"):
            qs = qs.filter(entity_type=p["entity_type"])
        own = _bool(p.get("own"))
        if own is not None:
            qs = qs.filter(subject_company="") if own else qs.exclude(subject_company="")
        audited = _bool(p.get("audited"))
        if audited is not None:
            qs = qs.filter(current_audited=audited)
        if p.get("period_end"):
            qs = qs.filter(period_end_jalali=clean_text(p["period_end"]))
        if p.get("period_months"):
            try:
                qs = qs.filter(period_months=int(p["period_months"]))
            except ValueError:
                raise serializers.ValidationError({"detail": "period_months must be an integer"})
        if _bool(p.get("latest")):
            ids = [s.id for s in latest_per_key(list(qs.order_by("-published_at", "-id")))]
            qs = qs.filter(id__in=ids)
        return _apply_ordering(qs, p.get("ordering"), SNAPSHOT_ORDER, ["-published_at", "symbol", "-is_consolidated"])


class LetterViewSet(ReadOnlyModelViewSet):
    """Codal letters. Filters: symbol, letter_code, parsed, has_excel, amendment, q (title contains),
    published_from / published_to (YYYY-MM-DD), ordering."""

    serializer_class = LetterSerializer
    queryset = Letter.objects.all()
    lookup_field = "tracing_no"

    def get_queryset(self):
        qs, p = super().get_queryset(), self.request.query_params
        if p.get("symbol"):
            qs = qs.filter(symbol__in=_symbols(p["symbol"]))
        if p.get("letter_code"):
            qs = qs.filter(letter_code=clean_text(p["letter_code"]))
        parsed = _bool(p.get("parsed"))
        if parsed is not None:
            qs = qs.filter(parsed_at__isnull=not parsed)
        has_excel = _bool(p.get("has_excel"))
        if has_excel is not None:
            qs = qs.filter(has_excel=has_excel)
        amendment = _bool(p.get("amendment"))
        if amendment is not None:
            qs = qs.filter(is_amendment=amendment)
        if p.get("q"):
            qs = qs.filter(title__icontains=clean_text(p["q"]))
        for param, lookup in (("published_from", "published_at__date__gte"), ("published_to", "published_at__date__lte")):
            if p.get(param):
                d = parse_date(p[param])
                if d is None:
                    raise serializers.ValidationError({"detail": f"{param} must be YYYY-MM-DD"})
                qs = qs.filter(**{lookup: d})
        return _apply_ordering(qs, p.get("ordering"), LETTER_ORDER, ["-published_at"])

    @action(detail=True, methods=["get"], url_path="statements")
    def statements(self, request, tracing_no=None):
        """Numeric statement lines (income / comprehensive / balance / cashflow) of one letter.

        Optional: kind=income, consolidated=true|false. Money is in the letter's own unit (see `unit`).
        `section` is the last heading printed above a line, so a total line can still carry the heading of the
        block before it.
        """
        letter = self.get_object()
        p = request.query_params
        tables = StatementTable.objects.filter(letter=letter, kind__in=TYPED_KINDS).order_by("order")
        if p.get("kind"):
            tables = tables.filter(kind=p["kind"])
        cons = _bool(p.get("consolidated"))
        if cons is not None:
            tables = tables.filter(is_consolidated=cons)
        return Response({
            "tracing_no": letter.tracing_no,
            "symbol": letter.symbol,
            "subject_company": letter.subject_company,
            "unit": {"text": letter.unit_text, "rials_per_unit": letter.unit_rials, "source": letter.unit_source},
            "tables": [
                {
                    "kind": t.kind,
                    "is_consolidated": t.is_consolidated,
                    "heading": t.heading,
                    "columns": t.headers,
                    "audit_status": t.audit,
                    "lines": LineSerializer(t.lines.all().order_by("order"), many=True).data,
                }
                for t in tables
            ],
        })

    @action(detail=True, methods=["get"], url_path="tables")
    def tables(self, request, tracing_no=None):
        """All stored tables of one letter as raw rows (interpretive report, equity changes, ...).

        Optional: kind=other,explanation (comma list), order=<n>, rows=false (headings only).
        Tables that may hold national / registration codes are never returned; `withheld_tables` counts them.
        Money is in the letter's own unit (see `unit`).
        """
        letter = self.get_object()
        p = request.query_params
        qs = StatementTable.objects.filter(letter=letter).order_by("order")
        if p.get("kind"):
            kinds = [k.strip() for k in p["kind"].split(",") if k.strip()]
            bad = [k for k in kinds if k not in StatementTable.Kind.values]
            if bad:
                raise serializers.ValidationError({"detail": f"unknown kind {bad}; allowed: {sorted(StatementTable.Kind.values)}"})
            qs = qs.filter(kind__in=kinds)
        if p.get("order"):
            try:
                qs = qs.filter(order=int(p["order"]))
            except ValueError:
                raise serializers.ValidationError({"detail": "order must be an integer"})
        with_rows = _bool(p.get("rows"))
        with_rows = True if with_rows is None else with_rows

        out, withheld = [], 0
        for t in qs:
            if _has_personal_data(t):
                withheld += 1
                continue
            item = {
                "order": t.order,
                "kind": t.kind,
                "is_consolidated": t.is_consolidated,
                "heading": t.heading,
                "columns": t.headers,
                "row_count": len(t.rows),
            }
            if with_rows:
                item["rows"] = t.rows
            out.append(item)
        return Response({
            "tracing_no": letter.tracing_no,
            "symbol": letter.symbol,
            "subject_company": letter.subject_company,
            "unit": {"text": letter.unit_text, "rials_per_unit": letter.unit_rials, "source": letter.unit_source},
            "withheld_tables": withheld,
            "tables": out,
        })


    @action(detail=True, methods=["get"], url_path="products")
    def products(self, request, tracing_no=None):
        """Sales and cost of sales by product group (domestic / export / services) from the interpretive report.

        One row per product (or total) and period; the forecast period is flagged. Optional filters:
        kind=product|channel_total|grand_total|other, channel=domestic|export|services|other,
        forecast=true|false, period_end=YYYY/MM/DD.
        `checks` compares every printed total (sales, cost of sales, gross profit) with the sum of its rows and
        checks gross profit = sales + cost of sales on the total itself (`metric` says which); they are not narrowed
        by `kind`. `suspect_rate` marks a forecast price far
        from the last actual one (a likely unit slip in the filing itself). Money is in the letter's own unit.
        """
        letter = self.get_object()
        p = request.query_params
        kind, channel = p.get("kind"), p.get("channel")
        if kind and kind not in PRODUCT_KINDS:
            raise serializers.ValidationError({"detail": f"unknown kind {kind!r}; allowed: {sorted(PRODUCT_KINDS)}"})
        if channel and channel not in PRODUCT_CHANNELS:
            raise serializers.ValidationError({"detail": f"unknown channel {channel!r}; allowed: {sorted(PRODUCT_CHANNELS)}"})
        forecast = _bool(p.get("forecast"))
        period_end = clean_text(p["period_end"]) if p.get("period_end") else None

        found = None
        for t in StatementTable.objects.filter(letter=letter, kind__in=["other", "sales_stats"]).order_by("order"):
            if _has_personal_data(t):
                continue
            found = extract_product_sales(t.rows)
            if found:
                break
        base = {
            "tracing_no": letter.tracing_no,
            "symbol": letter.symbol,
            "subject_company": letter.subject_company,
            "unit": {"text": letter.unit_text, "rials_per_unit": letter.unit_rials, "source": letter.unit_source},
        }
        if not found:
            return Response({**base, "found": False, "periods": [], "rows": [], "checks": []})

        def keep(x):
            return (forecast is None or x["is_forecast"] == forecast) and (not period_end or x["period_end"] == period_end)

        rows = [x for x in found["rows"] if keep(x) and (not kind or x["kind"] == kind) and (not channel or x["channel"] == channel)]
        checks = [c for c in found["checks"] if keep(c) and (not channel or c["scope"] == channel)]
        return Response(_plain({**base, "found": True, "periods": found["periods"], "rows": rows, "checks": checks}))



PRODUCT_KINDS = {"product", "channel_total", "grand_total", "other"}
PRODUCT_CHANNELS = {"domestic", "export", "services", "other"}


def _plain(value):
    """Decimal -> float, recursively (DRF would otherwise render Decimal as a string)."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value



class SymbolList(ListAPIView):
    """Symbols seen so far with letter/snapshot counts. Filter: q (symbol contains)."""

    serializer_class = SymbolSerializer

    def get_queryset(self):
        qs = Letter.objects.all()
        q = self.request.query_params.get("q")
        if q:
            qs = qs.filter(symbol__icontains=clean_text(q))
        return (
            qs.values("symbol")
            .annotate(
                company_name=Max("company_name"),
                letters=Count("id", distinct=True),
                parsed_letters=Count("id", filter=Q(parsed_at__isnull=False), distinct=True),
                snapshots=Count("snapshots", distinct=True),
                latest_published_at=Max("published_at"),
            )
            .order_by("symbol")
        )


@api_view(["GET"])
def health(request):
    last = Letter.objects.aggregate(m=Max("published_at"))["m"]
    return Response({
        "letters": Letter.objects.count(),
        "parsed_letters": Letter.objects.filter(parsed_at__isnull=False).count(),
        "snapshots": FinancialSnapshot.objects.count(),
        "latest_letter_published_at": timezone.localtime(last) if last else None,
    })
