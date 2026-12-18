from django.db import models


class Letter(models.Model):
    """One Codal disclosure (نامه / اطلاعیه). Amendments are separate letters."""

    class DetailStatus(models.TextChoices):
        PENDING = "pending", "pending"
        SKIPPED = "skipped", "skipped"   # not a letter type we download details for
        DONE = "done", "done"
        FAILED = "failed", "failed"

    tracing_no = models.BigIntegerField(unique=True)
    serial = models.CharField(max_length=256, blank=True, db_index=True)  # LetterSerial token
    symbol = models.CharField(max_length=64, db_index=True)
    company_name = models.CharField(max_length=255)
    title = models.TextField()
    letter_code = models.CharField(max_length=16, blank=True, db_index=True)  # e.g. "ن-10"
    published_at = models.DateTimeField(db_index=True)

    has_html = models.BooleanField(default=False)
    has_pdf = models.BooleanField(default=False)
    has_excel = models.BooleanField(default=False)
    has_attachment = models.BooleanField(default=False)
    url = models.TextField(blank=True)
    pdf_url = models.TextField(blank=True)
    excel_url = models.TextField(blank=True)

    # derived from the title
    is_amendment = models.BooleanField(default=False)
    is_consolidated = models.BooleanField(default=False)
    is_audited = models.BooleanField(null=True)
    period_months = models.PositiveSmallIntegerField(null=True, blank=True)
    period_end_jalali = models.CharField(max_length=10, blank=True)
    subject_company = models.CharField(max_length=255, blank=True)  # statements of ANOTHER company filed under this symbol

    raw = models.JSONField()  # original item, so we can re-parse later without refetching
    detail_status = models.CharField(
        max_length=10, choices=DetailStatus.choices, default=DetailStatus.PENDING, db_index=True
    )
    excel_file = models.FileField(upload_to="excel/", blank=True)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    parsed_at = models.DateTimeField(null=True, blank=True)  # when the Excel/HTML was parsed
    unit_text = models.CharField(max_length=40, blank=True)   # e.g. «میلیون ریال» (from the file's own note)
    unit_rials = models.BigIntegerField(null=True, blank=True)  # rials per 1 unit of the amounts; None if unknown
    unit_source = models.CharField(max_length=10, blank=True)  # 'file' = note found in the file, 'assumed' = default, '' = unknown

    class Meta:
        ordering = ["-published_at"]
        indexes = [models.Index(fields=["symbol", "-published_at"])]

    def __str__(self):
        return f"{self.tracing_no} {self.symbol} {self.letter_code}"


class StatementTable(models.Model):
    """One table from a letter's Excel/HTML file, stored raw (rows as strings) plus its detected kind."""

    class Kind(models.TextChoices):
        INCOME = "income", "income"
        COMPREHENSIVE = "comprehensive", "comprehensive"
        BALANCE = "balance", "balance"
        CASHFLOW = "cashflow", "cashflow"
        EQUITY = "equity", "equity"
        EXPLANATION = "explanation", "explanation"
        BOARD = "board", "board"                  # board members / signatories
        SUBSIDIARIES = "subsidiaries", "subsidiaries"
        SALES_STATS = "sales_stats", "sales_stats"  # production & sales quantities/values
        OTHER = "other", "other"

    letter = models.ForeignKey(Letter, on_delete=models.CASCADE, related_name="tables")
    order = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=16, choices=Kind.choices, db_index=True)
    heading = models.CharField(max_length=300, blank=True)
    is_consolidated = models.BooleanField(default=False)  # heading says «تلفیقی»; one letter can hold both
    headers = models.JSONField(default=list)
    audit = models.JSONField(default=list)  # per value column: 'audited' / 'unaudited' (as printed under the header)
    rows = models.JSONField(default=list)

    class Meta:
        ordering = ["letter_id", "order"]
        constraints = [models.UniqueConstraint(fields=["letter", "order"], name="uniq_letter_table_order")]


class StatementLine(models.Model):
    """One numeric line (e.g. درآمدهای عملیاتی) of an income/balance/cash-flow table.

    v1..v3 are the first three value columns in the file (current period, then the restated
    comparatives); their meaning is in StatementTable.headers.
    """

    table = models.ForeignKey(StatementTable, on_delete=models.CASCADE, related_name="lines")
    letter = models.ForeignKey(Letter, on_delete=models.CASCADE, related_name="lines")
    kind = models.CharField(max_length=16, db_index=True)
    is_consolidated = models.BooleanField(default=False, db_index=True)
    order = models.PositiveSmallIntegerField()
    section = models.CharField(max_length=400, blank=True)
    label = models.CharField(max_length=400)
    label_key = models.CharField(max_length=400, db_index=True)  # label without spaces/ZWNJ
    v1 = models.DecimalField(max_digits=28, decimal_places=4, null=True)
    v2 = models.DecimalField(max_digits=28, decimal_places=4, null=True)
    v3 = models.DecimalField(max_digits=28, decimal_places=4, null=True)
    pct_change = models.DecimalField(max_digits=16, decimal_places=4, null=True)

    class Meta:
        ordering = ["table_id", "order"]


class FinancialSnapshot(models.Model):
    """Key figures and ratios of one letter's statements (consolidated and standalone kept apart).

    Money fields are normalised to MILLION RIALS using the letter's unit, so companies are comparable.
    """

    class EntityType(models.TextChoices):
        OPERATING = "operating", "operating"  # has operating revenue and gross profit
        FUND = "fund", "fund"                 # investment fund (net asset statements)
        OTHER = "other", "other"              # holding / bank / insurer / investment company ...

    letter = models.ForeignKey(Letter, on_delete=models.CASCADE, related_name="snapshots")
    is_consolidated = models.BooleanField(db_index=True)
    symbol = models.CharField(max_length=64, db_index=True)
    published_at = models.DateTimeField(db_index=True)
    period_months = models.PositiveSmallIntegerField(null=True)
    period_end_jalali = models.CharField(max_length=10, blank=True)
    entity_type = models.CharField(max_length=10, choices=EntityType.choices, db_index=True)
    subject_company = models.CharField(max_length=255, blank=True, db_index=True)  # non-empty: NOT the symbol's own statements
    unit_assumed = models.BooleanField(default=False)
    current_audited = models.BooleanField(null=True)  # status printed for the current-period column (not the title)

    _m = dict(max_digits=28, decimal_places=4, null=True)
    revenue = models.DecimalField(**_m)
    cogs = models.DecimalField(**_m)
    gross_profit = models.DecimalField(**_m)
    operating_profit = models.DecimalField(**_m)
    finance_cost = models.DecimalField(**_m)
    net_income = models.DecimalField(**_m)
    total_assets = models.DecimalField(**_m)
    current_assets = models.DecimalField(**_m)
    total_liabilities = models.DecimalField(**_m)
    current_liabilities = models.DecimalField(**_m)
    equity = models.DecimalField(**_m)
    cash = models.DecimalField(**_m)
    prev_revenue = models.DecimalField(**_m)      # same period last year (column 2)
    prev_net_income = models.DecimalField(**_m)

    _r = dict(max_digits=18, decimal_places=4, null=True)
    gross_margin = models.DecimalField(**_r)
    operating_margin = models.DecimalField(**_r)
    net_margin = models.DecimalField(**_r)
    current_ratio = models.DecimalField(**_r)
    debt_ratio = models.DecimalField(**_r)        # total liabilities / total assets
    equity_ratio = models.DecimalField(**_r)      # equity / total assets
    revenue_growth = models.DecimalField(**_r)    # (v1 - v2) / |v2|, same convention as Codal's % column
    net_income_growth = models.DecimalField(**_r)

    # forecast from the interpretive report («گزارش تفسیری»); standalone snapshots only, million rials.
    # forecast_months < 12 means the forecast covers only the rest of the fiscal year (interim letters).
    forecast_period_end_jalali = models.CharField(max_length=10, blank=True)
    forecast_months = models.PositiveSmallIntegerField(null=True)
    forecast_revenue = models.DecimalField(**_m)
    forecast_full_year_revenue = models.DecimalField(**_m)   # 12-month figure: year-to-date actual + rest-of-year forecast
    forecast_cogs = models.DecimalField(**_m)
    forecast_gross_margin = models.DecimalField(**_r)
    forecast_revenue_growth = models.DecimalField(**_r)   # 12-month forecast vs the last completed fiscal year

    class Meta:
        ordering = ["-published_at", "symbol"]
        constraints = [models.UniqueConstraint(fields=["letter", "is_consolidated"], name="uniq_snapshot_letter_scope")]

from .market_models import DailyPrice, Instrument, SymbolMapping  # noqa: E402,F401
