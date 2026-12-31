from datetime import timedelta

from django.db import models
from django.utils import timezone


class Letter(models.Model):
    """One Codal disclosure (نامه / اطلاعیه). Amendments are separate letters."""

    # A stage (download or parse) is retried at most this many times for ordinary
    # errors. Transient network errors (CodalUnavailable / 429) do not count.
    MAX_DETAIL_ATTEMPTS = 5

    class DetailStatus(models.TextChoices):
        PENDING = "pending", "pending"
        SKIPPED = "skipped", "skipped"   # not a letter type we download details for
        DONE = "done", "done"
        FAILED = "failed", "failed"
        EMPTY_FROM_SOURCE = "empty_from_source", "empty_from_source"

    class DownloadStatus(models.TextChoices):
        PENDING = "pending", "pending"
        SKIPPED = "skipped", "skipped"
        DOWNLOADED = "downloaded", "downloaded"
        FAILED = "failed", "failed"

    class ParseStatus(models.TextChoices):
        PENDING = "pending", "pending"
        SKIPPED = "skipped", "skipped"
        DONE = "done", "done"
        FAILED = "failed", "failed"
        EMPTY_FROM_SOURCE = "empty_from_source", "empty_from_source"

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
    # detail_status is the overall state kept for compatibility: DONE only once the
    # file is downloaded AND parsed; FAILED only once a stage has exhausted its
    # retries. The two stage statuses below say where the letter actually stands.
    detail_status = models.CharField(
        max_length=20, choices=DetailStatus.choices, default=DetailStatus.PENDING, db_index=True
    )
    download_status = models.CharField(
        max_length=20, choices=DownloadStatus.choices, default=DownloadStatus.PENDING, db_index=True
    )
    parse_status = models.CharField(
        max_length=20, choices=ParseStatus.choices, default=ParseStatus.PENDING, db_index=True
    )
    download_attempts = models.PositiveSmallIntegerField(default=0)
    parse_attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True)        # last download/parse error, for operators
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    next_retry_at = models.DateTimeField(null=True, blank=True, db_index=True)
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

    # --- download/parse state transitions ---------------------------------
    # Each method saves the letter. DONE (overall) is reached only through
    # mark_parsed(); a failure leaves the letter PENDING (retryable) until the
    # stage has used up MAX_DETAIL_ATTEMPTS ordinary attempts.

    @property
    def detail_retryable(self) -> bool:
        """True while another download/parse attempt may still be made."""
        if self.detail_status in (self.DetailStatus.DONE, self.DetailStatus.SKIPPED,
                                  self.DetailStatus.EMPTY_FROM_SOURCE):
            return False
        return (self.download_attempts < self.MAX_DETAIL_ATTEMPTS
                and self.parse_attempts < self.MAX_DETAIL_ATTEMPTS)

    def _save_state(self):
        self.save(update_fields=[
            "detail_status", "download_status", "parse_status", "download_attempts",
            "parse_attempts", "last_error", "last_attempt_at", "next_retry_at", "excel_file",
        ])

    def mark_downloaded(self):
        self.download_status = self.DownloadStatus.DOWNLOADED
        self.download_attempts = 0
        if self.parse_status != self.ParseStatus.DONE:
            self.parse_status = self.ParseStatus.PENDING
            self.detail_status = self.DetailStatus.PENDING
        self.last_error = ""
        self.next_retry_at = None
        self._save_state()

    def mark_parsed(self):
        self.download_status = self.DownloadStatus.DOWNLOADED
        self.parse_status = self.ParseStatus.DONE
        self.detail_status = self.DetailStatus.DONE
        self.parse_attempts = 0
        self.last_error = ""
        self.next_retry_at = None
        self._save_state()

    def mark_empty_from_source(self, detail=""):
        """Codal served a tiny table-less file: the report is empty at the source.

        Terminal like DONE/SKIPPED (no retry in download_latest/backfill), but
        counted separately in coverage so it is never confused with a missing
        or failed letter. reset_detail_state() revives it if Codal later
        publishes a real file (excel_url change)."""
        self.download_status = self.DownloadStatus.DOWNLOADED
        self.parse_status = self.ParseStatus.EMPTY_FROM_SOURCE
        self.detail_status = self.DetailStatus.EMPTY_FROM_SOURCE
        self.last_attempt_at = timezone.now()
        self.last_error = f"empty_from_source: {detail}"[:1000]
        self.next_retry_at = None
        self._save_state()

    def mark_skipped(self):
        self.download_status = self.DownloadStatus.SKIPPED
        self.parse_status = self.ParseStatus.SKIPPED
        self.detail_status = self.DetailStatus.SKIPPED
        self.next_retry_at = None
        self._save_state()

    def reset_detail_state(self):
        """Back to square one (e.g. Codal published an Excel file/url after we gave up)."""
        self.download_status = self.DownloadStatus.PENDING
        self.parse_status = self.ParseStatus.PENDING
        self.detail_status = self.DetailStatus.PENDING
        self.download_attempts = 0
        self.parse_attempts = 0
        self.last_error = ""
        self.next_retry_at = None
        self._save_state()

    def record_detail_failure(self, stage: str, exc: BaseException, *, transient: bool = False):
        """Record a download/parse failure.

        Transient errors (timeout, connection error, 429) keep the letter PENDING
        without consuming an attempt. Ordinary errors consume one of
        MAX_DETAIL_ATTEMPTS attempts with exponential backoff; the letter becomes
        FAILED overall only when those run out.
        """
        now = timezone.now()
        self.last_attempt_at = now
        self.last_error = f"{stage}: {type(exc).__name__}: {exc}"[:1000]
        if transient:
            if stage == "download" and self.download_status != self.DownloadStatus.DOWNLOADED:
                self.download_status = self.DownloadStatus.PENDING
            if self.detail_status != self.DetailStatus.DONE:
                self.detail_status = self.DetailStatus.PENDING
            self.next_retry_at = None  # pacing is left to the caller/scheduler
            self._save_state()
            return
        if stage == "download":
            self.download_attempts += 1
            self.download_status = self.DownloadStatus.FAILED
            attempts = self.download_attempts
        else:
            self.parse_attempts += 1
            self.parse_status = self.ParseStatus.FAILED
            attempts = self.parse_attempts
        if attempts >= self.MAX_DETAIL_ATTEMPTS:
            self.detail_status = self.DetailStatus.FAILED
            self.next_retry_at = None
        else:
            self.detail_status = self.DetailStatus.PENDING
            backoff = min(timedelta(minutes=10) * 2 ** (attempts - 1), timedelta(hours=6))
            self.next_retry_at = now + backoff
        self._save_state()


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

class SyncState(models.Model):
    """Singleton (id=1): where an interrupted sync must resume.

    When a sync hits its page cap with new letters still coming, the letters
    beyond that page are a gap. The next sync resumes near that page instead
    of starting at the newest page and stopping on already-known letters
    before ever reaching the hole.
    """

    gap_pending = models.BooleanField(default=False)
    resume_page = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)


from .market_models import DailyPrice, Instrument, SymbolMapping  # noqa: E402,F401
