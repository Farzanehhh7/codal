from datetime import date
from decimal import Decimal
from unittest import mock

import jdatetime
from django.test import TestCase, override_settings
from django.urls import path
from rest_framework.test import APIClient

from letters.api_valuations import ValuationList
from letters.market_models import DailyPrice, Instrument, SymbolMapping
from letters.models import FinancialSnapshot
from letters.tests.test_valuation import H6, add_letter
from letters.valuation import period_age_months

urlpatterns = [path("api/valuations/", ValuationList.as_view())]
D = Decimal
TODAY = jdatetime.date(1405, 9, 27)                     # 2026-12-18
_real_age = period_age_months


def fixed_age(period_end, today=None):
    return _real_age(period_end, TODAY)


def company(symbol, no, v, close, sector_pe=None, board="بازار اول (تابلوی اصلی) بورس", price_date=date(2026, 12, 16),
            value=500_000_000_000, months=6, period_end="1405/06/31", extra=None):
    add_letter(symbol, no, months, period_end, H6, *[D(x) for x in v], extra=extra)
    inst = Instrument.objects.create(ins_code=symbol, symbol=symbol, shares=10_000_000_000, sector_pe=sector_pe, board=board)
    SymbolMapping.objects.create(symbol=symbol, instrument=inst, status="matched")
    DailyPrice.objects.create(instrument=inst, date=price_date, close=D(close), last=D(close), first=D(close), high=D(close),
                              low=D(close), prev=D(close), trades=5, volume=1, value=value)


@override_settings(ROOT_URLCONF=__name__)
class ValuationApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        company("الف", 1, (60_000_000, 20_000_000, 100_000_000), 100_000, sector_pe=12)        # ttm 140M M-rial -> eps 14,000 -> P/E 7.14
        company("ب", 2, (30_000_000, 10_000_000, 50_000_000), 140_000, sector_pe=15, value=20_000_000_000)   # eps 7,000 -> P/E 20
        company("پ", 3, (-5, 0, -1), 1000)                                                      # loss-making
        company("ت", 4, (60_000_000, 20_000_000, 100_000_000), 100_000, price_date=date(2026, 12, 1))   # price 16 days behind the market
        company("ث", 5, (60_000_000, 20_000_000, 100_000_000), 100_000, board="بازار پایه زرد فرابورس")
        company("ج", 6, (60_000_000, 20_000_000, 100_000_000), 100_000, months=12, period_end="1404/12/29")  # annual, 9 months old
        company("ص", 7, (60_000_000, 20_000_000, 100_000_000), 100_000, sector_pe=1483)         # a fund
        FinancialSnapshot.objects.filter(symbol="ص").update(entity_type="fund")
        company("ن", 8, (60_000_000, 20_000_000, 100_000_000), 100_000, sector_pe=-26, board="بازار توافقی فرابورس")

    def get(self, **params):
        with mock.patch("letters.valuation.period_age_months", fixed_age):
            return APIClient().get("/api/valuations/", params)

    def symbols(self, r):
        return [x["symbol"] for x in r.json()["results"]]

    def test_default_is_standalone_sorted_by_pe_with_missing_last(self):
        r = self.get()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["count"], 7)        # 8 symbols, the fund is left out by default
        pes = [x["pe"] for x in r.json()["results"]]
        present = [p for p in pes if p is not None]
        self.assertEqual(present, sorted(present))
        self.assertEqual(self.symbols(r)[-1], "پ")                                       # no P/E -> last
        first = r.json()["results"][0]
        self.assertAlmostEqual(first["pe"], 7.142857, places=5)
        self.assertEqual(first["eps"], 14000.0)
        self.assertIsInstance(first["market_cap"], float)

    def test_descending_and_other_orderings(self):
        r = self.get(ordering="-pe")
        self.assertEqual(self.symbols(r)[0], "ب")
        self.assertIn(self.get(ordering="market_cap").status_code, (200,))

    def test_pe_range(self):
        self.assertEqual(set(self.symbols(self.get(pe_max="10"))), {"الف", "ت", "ث", "ن"})       # P/E 7.14; ج is annual: 16.7
        self.assertEqual(self.symbols(self.get(pe_min="18")), ["ب"])

    def test_funds_are_left_out_unless_asked_for(self):
        self.assertNotIn("ص", self.symbols(self.get()))
        self.assertEqual(self.symbols(self.get(entity_type="fund")), ["ص"])
        self.assertIn("ص", self.symbols(self.get(symbol="ص")))                      # naming a symbol shows it
        row = self.get(entity_type="fund").json()["results"][0]
        self.assertIsNone(row["pe_vs_sector"])                                       # sector P/E 1483 is meaningless for a fund
        self.assertEqual(self.get(entity_type="stock").status_code, 400)

    def test_negative_sector_pe_gives_no_ratio_and_negotiated_market_is_flagged(self):
        r = {x["symbol"]: x for x in self.get().json()["results"]}
        self.assertIsNone(r["ن"]["pe_vs_sector"])
        self.assertTrue(r["ن"]["base_market"])
        self.assertNotIn("ن", self.symbols(self.get(exclude_base="true")))

    def test_quality_filter_drops_suspicious_earnings(self):
        company("ش", 9, (60_000_000, 20_000_000, 100_000_000), 100_000, extra={"سود(زیان) عملیاتی": (5_000_000, 1_000_000, 10_000_000)})
        self.assertIn("ش", self.symbols(self.get()))
        self.assertNotIn("ش", self.symbols(self.get(quality="true")))
        row = {x["symbol"]: x for x in self.get().json()["results"]}["ش"]
        self.assertTrue(row["non_operating_profit"])
        self.assertAlmostEqual(row["core_share"], 14 / 140, places=6)

    def test_below_sector(self):
        self.assertEqual(self.symbols(self.get(below_sector="true")), ["الف"])      # ب: 20 > sector 15; others have no sector P/E

    def test_min_avg_value(self):
        self.assertEqual(set(self.symbols(self.get(min_avg_value_b="100"))), {"الف", "پ", "ت", "ث", "ج", "ن"})   # ب trades only 20 B rial/day
        self.assertEqual(self.get(min_avg_value_b="100").json()["results"][0]["avg_value_b"], 500.0)

    def test_fresh_drops_stale_price_and_stale_statements(self):
        got = set(self.symbols(self.get(fresh="true")))
        self.assertNotIn("ت", got)       # price 16 days behind
        self.assertNotIn("ج", got)       # statements 9 months old
        self.assertEqual(got, {"الف", "ب", "پ", "ث", "ن"})
        row = {x["symbol"]: x for x in self.get().json()["results"]}
        self.assertTrue(row["ت"]["stale_price"])
        self.assertEqual(row["ج"]["period_age_months"], 9)
        self.assertIn("stale statements", row["ج"]["note"])

    def test_exclude_base_market(self):
        self.assertNotIn("ث", self.symbols(self.get(exclude_base="true")))
        row = {x["symbol"]: x for x in self.get().json()["results"]}
        self.assertTrue(row["ث"]["base_market"])
        self.assertIn("base/negotiated market", row["ث"]["note"])

    def test_symbol_and_audited_filters(self):
        self.assertEqual(self.symbols(self.get(symbol="ب,الف", ordering="-pe")), ["ب", "الف"])
        self.assertEqual(self.get(audited="true").json()["count"], 0)       # audit status unknown in this data

    def test_bad_parameters_are_400(self):
        for params in ({"scope": "x"}, {"ordering": "raw"}, {"pe_max": "abc"}, {"fresh": "maybe"}):
            self.assertEqual(self.get(**params).status_code, 400, params)

    def test_consolidated_scope_is_empty_here(self):
        self.assertEqual(self.get(scope="consolidated").json()["count"], 0)
