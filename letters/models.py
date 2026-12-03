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

    raw = models.JSONField()  # original item, so we can re-parse later without refetching
    detail_status = models.CharField(
        max_length=10, choices=DetailStatus.choices, default=DetailStatus.PENDING, db_index=True
    )
    excel_file = models.FileField(upload_to="excel/", blank=True)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    parsed_at = models.DateTimeField(null=True, blank=True)  # when the Excel/HTML was parsed
    unit_text = models.CharField(max_length=40, blank=True)   # e.g. «میلیون ریال» (from the file's own note)
    unit_rials = models.BigIntegerField(null=True, blank=True)  # rials per 1 unit of the amounts; None if the note was not found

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
