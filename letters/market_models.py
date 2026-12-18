"""Market-data models (TSETMC). Imported from letters/models.py so Django registers them."""
from django.db import models


class Instrument(models.Model):
    """A tradable TSETMC instrument (stock / fund), keyed by TSETMC's insCode."""

    ins_code = models.CharField(max_length=32, unique=True)
    symbol = models.CharField(max_length=64, db_index=True)   # TSETMC symbol, normalised (Persian ی/ک)
    name = models.CharField(max_length=255, blank=True)
    isin = models.CharField(max_length=16, blank=True, db_index=True)
    market = models.CharField(max_length=60, blank=True)      # e.g. «بازار بورس»
    board = models.CharField(max_length=80, blank=True)       # e.g. «بازار اول (تابلوی اصلی) بورس»
    sector = models.CharField(max_length=120, blank=True)
    shares = models.BigIntegerField(null=True, blank=True)    # number of shares (zTitad)
    estimated_eps = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)  # TSETMC's own TTM EPS: for cross-checks only
    sector_pe = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    info_fetched_at = models.DateTimeField(null=True, blank=True)
    prices_synced_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["symbol"]

    def __str__(self):
        return f"{self.symbol} ({self.ins_code})"


class DailyPrice(models.Model):
    """One trading-day row. Prices are RAW (not adjusted for dividends / capital increases).

    `prev` is TSETMC's base price for the day: when it differs from the previous close, a corporate
    action happened (see tsetmc.adjustment_events).
    """

    instrument = models.ForeignKey(Instrument, on_delete=models.CASCADE, related_name="prices")
    date = models.DateField()                       # Gregorian date (TSETMC dEven)
    close = models.DecimalField(max_digits=18, decimal_places=2)   # pClosing: closing (weighted-average) price
    last = models.DecimalField(max_digits=18, decimal_places=2)    # pDrCotVal: last trade price
    first = models.DecimalField(max_digits=18, decimal_places=2)   # priceFirst
    high = models.DecimalField(max_digits=18, decimal_places=2)    # priceMax
    low = models.DecimalField(max_digits=18, decimal_places=2)     # priceMin
    prev = models.DecimalField(max_digits=18, decimal_places=2)    # priceYesterday (base price)
    trades = models.PositiveIntegerField(default=0)                # zTotTran
    volume = models.BigIntegerField(default=0)                     # qTotTran5J
    value = models.BigIntegerField(default=0)                      # qTotCap, rials

    class Meta:
        ordering = ["-date"]
        constraints = [models.UniqueConstraint(fields=["instrument", "date"], name="uniq_price_instrument_date")]

    @property
    def traded(self) -> bool:
        return self.trades > 0

    def __str__(self):
        return f"{self.instrument_id} {self.date} {self.close}"


class SymbolMapping(models.Model):
    """Codal symbol -> TSETMC instrument. Automatic when exactly one exact match exists; otherwise reviewed by hand."""

    class Status(models.TextChoices):
        MATCHED = "matched", "matched"
        AMBIGUOUS = "ambiguous", "ambiguous"   # several exact matches
        UNMATCHED = "unmatched", "unmatched"   # none
        MANUAL = "manual", "manual"            # set by hand; never overwritten

    symbol = models.CharField(max_length=64, unique=True)          # Codal symbol, cleaned
    instrument = models.ForeignKey(Instrument, null=True, blank=True, on_delete=models.SET_NULL, related_name="symbol_mappings")
    status = models.CharField(max_length=10, choices=Status.choices, db_index=True)
    candidates = models.JSONField(default=list)                    # what the search returned (for review)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.symbol} -> {self.instrument_id} [{self.status}]"
