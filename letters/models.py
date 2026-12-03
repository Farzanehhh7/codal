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

    class Meta:
        ordering = ["-published_at"]
        indexes = [models.Index(fields=["symbol", "-published_at"])]

    def __str__(self):
        return f"{self.tracing_no} {self.symbol} {self.letter_code}"
