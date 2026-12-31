"""Fixtures are REAL TSETMC responses for فملی (info, search, a trimmed daily list around a dividend adjustment
on 2026-07-26 and a capital increase on 2026-08-01), copied from a browser on 2026-12-17."""
import json
from datetime import date
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.test import TestCase

from letters.market import map_symbol, refresh_info, resolve_ambiguous, set_manual, sync_prices
from letters.market_models import DailyPrice, Instrument, SymbolMapping
from letters.models import Letter
from letters.tsetmc import (adjusted_closes, adjustment_events, parse_daily, parse_info, parse_search,
                            pick_candidates)

FIX = Path(__file__).resolve().parent.parent / "fixtures"
INS = "35425587644337450"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"), parse_float=Decimal)


class FakeClient:
    def __init__(self, daily=None):
        self.calls = []
        self.daily = daily if daily is not None else load("tsetmc_daily_sample.json")

    def search(self, text):
        self.calls.append(("search", text))
        return load("tsetmc_search.json")

    def instrument_info(self, ins_code):
        self.calls.append(("info", ins_code))
        return load("tsetmc_info.json")

    def daily_prices(self, ins_code, days=0):
        self.calls.append(("daily", days))
        return self.daily


def letter(no, symbol):
    return Letter.objects.create(tracing_no=no, symbol=symbol, company_name="x", title="t",
                                 published_at="2026-12-03T10:00:00Z", raw={})


class ParserTests(TestCase):
    def test_parse_info(self):
        i = parse_info(load("tsetmc_info.json"))
        self.assertEqual((i["ins_code"], i["symbol"], i["isin"]), (INS, "فملی", "IRO1MSMI0000"))
        self.assertEqual(i["name"], "ملی صنایع مس ایران")   # ZWNJ before spaces / at the end removed
        self.assertEqual(i["shares"], 1_440_000_000_000)
        self.assertEqual((i["estimated_eps"], i["sector_pe"]), (Decimal(2083), Decimal("12.65")))
        self.assertEqual(i["sector"], "فلزات اساسی")
        self.assertEqual(i["board"], "بازار اول (تابلوی اصلی) بورس")

    def test_name_has_no_dangling_zwnj(self):
        name = parse_info(load("tsetmc_info.json"))["name"]
        self.assertFalse(name.endswith("\u200c"))
        self.assertNotIn("\u200c ", name)

    def test_pe_matches_what_tsetmc_shows(self):
        # the page showed P/E 13.77 = closing price 28,690 / EPS 2,083
        rows = parse_daily(load("tsetmc_daily_sample.json"))
        eps = parse_info(load("tsetmc_info.json"))["estimated_eps"]
        self.assertEqual(round(rows[0].close / eps, 2), Decimal("13.77"))

    def test_search_excludes_derivatives_and_similar_symbols(self):
        found = parse_search(load("tsetmc_search.json"))
        self.assertEqual(len(found), 4)
        self.assertEqual([c["ins_code"] for c in pick_candidates("فملی", found)], [INS])
        self.assertEqual([c["ins_code"] for c in pick_candidates("فمليح", found)], ["8731565448647588"])  # Arabic ي in the query
        self.assertEqual(pick_candidates("ضملی1000", found), [])        # derivatives are never the stock
        self.assertEqual(pick_candidates("فم لی", found)[0]["ins_code"], INS)  # spaces ignored

    def test_parse_daily(self):
        rows = parse_daily(load("tsetmc_daily_sample.json"))
        self.assertEqual(len(rows), 11)
        r = rows[0]
        self.assertEqual(r.date, date(2026, 12, 16))
        self.assertEqual((r.close, r.last, r.first, r.high, r.low, r.prev), (28690, 28520, 28200, 28870, 28200, 28030))
        self.assertEqual((r.trades, r.volume, r.value), (41118, 586316366, 16820940972790))
        self.assertEqual(rows[-1].date, date(2026, 7, 20))

    def contiguous(self):
        """The sample skips 2026-08-03..2026-12-14, which would look like a corporate action; keep the part up to 08-02."""
        return sorted((r for r in parse_daily(load("tsetmc_daily_sample.json")) if r.date <= date(2026, 8, 2)), key=lambda r: r.date)

    def test_gaps_in_the_data_are_reported_as_events(self):
        asc = sorted(parse_daily(load("tsetmc_daily_sample.json")), key=lambda r: r.date)
        self.assertIn(date(2026, 12, 15), adjustment_events(asc))   # missing rows in between => base price != last stored close

    def test_corporate_action_detection(self):
        asc = self.contiguous()
        ev = adjustment_events(asc)
        self.assertEqual(set(ev), {date(2026, 7, 26), date(2026, 8, 1)})
        self.assertAlmostEqual(float(ev[date(2026, 7, 26)]), 20020 / 20470, places=6)    # dividend-style adjustment
        self.assertAlmostEqual(float(ev[date(2026, 8, 1)]), 14600 / 20020, places=6)     # capital-increase-style adjustment

    def test_adjusted_closes_are_continuous(self):
        adj = adjusted_closes(self.contiguous())
        self.assertEqual(adj[date(2026, 8, 2)], Decimal(15300))                 # latest stays as printed
        self.assertEqual(adj[date(2026, 8, 1)], Decimal(14860))
        self.assertAlmostEqual(float(adj[date(2026, 7, 29)]), 14600, places=4)  # == base price of 2026-08-01
        self.assertAlmostEqual(float(adj[date(2026, 7, 20)]), 14600, places=4)  # 20,470 raw before both actions


class MappingTests(TestCase):
    def test_matched(self):
        m = map_symbol(FakeClient(), "فملي")      # Arabic ي in the Codal symbol
        self.assertEqual((m.symbol, m.status, m.instrument.ins_code), ("فملی", "matched", INS))
        self.assertEqual(m.instrument.symbol, "فملی")

    def test_unmatched_keeps_candidates_for_review(self):
        m = map_symbol(FakeClient(), "فمل")
        self.assertEqual(m.status, "unmatched")
        self.assertIsNone(m.instrument)
        self.assertEqual({c["symbol"] for c in m.candidates}, {"فملی", "فمليح".replace("ي", "ی")})

    def test_manual_is_never_overwritten(self):
        c = FakeClient()
        set_manual(c, "نماد دستی", INS)
        calls = len(c.calls)
        m = map_symbol(c, "نماد دستی")
        self.assertEqual(m.status, "manual")
        self.assertEqual(len(c.calls), calls)     # no search was made

    def test_command_searches_distinct_letter_symbols_once(self):
        letter(1, "فملی"); letter(2, "فملی"); letter(3, "نامعلوم")
        fake = FakeClient()
        out = StringIO()
        with mock.patch("letters.management.commands.map_symbols.TsetmcClient", return_value=fake):
            call_command("map_symbols", "--show", stdout=out)
        self.assertEqual(sum(1 for c in fake.calls if c[0] == "search"), 2)
        self.assertEqual(SymbolMapping.objects.get(symbol="فملی").status, "matched")
        self.assertIn("[unmatched] نامعلوم", out.getvalue())
        with mock.patch("letters.management.commands.map_symbols.TsetmcClient", return_value=fake):
            call_command("map_symbols", stdout=StringIO())
        self.assertEqual(sum(1 for c in fake.calls if c[0] == "search"), 2)   # nothing searched again


class SyncTests(TestCase):
    def setUp(self):
        self.inst = Instrument.objects.create(ins_code=INS, symbol="فملی")

    def test_first_sync_is_full_and_idempotent(self):
        c = FakeClient()
        self.assertEqual(sync_prices(c, self.inst), 11)
        self.assertEqual(c.calls, [("daily", 0)])
        self.assertEqual(sync_prices(c, self.inst), 11)
        self.assertEqual(DailyPrice.objects.count(), 11)
        p = DailyPrice.objects.get(date=date(2026, 12, 16))
        self.assertEqual((p.close, p.volume, p.value, p.traded), (28690, 586316366, 16820940972790, True))
        self.assertFalse(DailyPrice.objects.get(date=date(2026, 7, 29)).traded)

    def test_incremental_window_then_gap_fallback(self):
        c = FakeClient()
        sync_prices(c, self.inst)
        c.calls.clear()
        sync_prices(c, self.inst)                       # window (30) reaches back to the stored date: one call
        self.assertEqual(c.calls, [("daily", 30)])
        c.calls.clear()
        newer = [r for r in c.daily["closingPriceDaily"] if r["dEven"] >= 20261215]   # window starts after our last stored date? no:
        c.daily = {"closingPriceDaily": newer}
        DailyPrice.objects.filter(date__gt=date(2026, 8, 2)).delete()                  # stored history ends 2026-08-02
        sync_prices(c, self.inst)                       # returned rows start 2026-12-15 > 2026-08-02: gap -> full refetch
        self.assertEqual(c.calls[1], ("daily", 0))   # window sized to the gap, still short of it -> full refetch
        self.assertGreater(c.calls[0][1], 30)

    def test_upsert_updates_intraday_row(self):
        c = FakeClient()
        sync_prices(c, self.inst)
        c.daily["closingPriceDaily"][0]["pClosing"] = Decimal(29000)
        sync_prices(c, self.inst)
        self.assertEqual(DailyPrice.objects.get(date=date(2026, 12, 16)).close, 29000)
        self.assertEqual(DailyPrice.objects.count(), 11)

    def test_refresh_info(self):
        refresh_info(FakeClient(), self.inst)
        self.inst.refresh_from_db()
        self.assertEqual((self.inst.isin, self.inst.shares, self.inst.estimated_eps), ("IRO1MSMI0000", 1_440_000_000_000, Decimal(2083)))
        self.assertIsNotNone(self.inst.info_fetched_at)

    def test_sync_command_end_to_end(self):
        letter(1, "فملی")
        fake = FakeClient()
        out = StringIO()
        with mock.patch("letters.management.commands.map_symbols.TsetmcClient", return_value=fake):
            call_command("map_symbols", stdout=StringIO())
        with mock.patch("letters.management.commands.sync_prices.TsetmcClient", return_value=fake):
            call_command("sync_prices", stdout=out)
        self.assertIn("11 rows", out.getvalue())
        inst = Instrument.objects.get(ins_code=INS)
        self.assertEqual(inst.prices.count(), 11)
        self.assertEqual(inst.isin, "IRO1MSMI0000")


class ResolveAmbiguousTests(TestCase):
    OLD, NEW = "111", "222"

    class TwoListings(FakeClient):
        """OLD stopped trading on 2026-08-02; NEW trades up to 2026-12-16."""
        def daily_prices(self, ins_code, days=0):
            self.calls.append(("daily", ins_code))
            rows = load("tsetmc_daily_sample.json")["closingPriceDaily"]
            if ins_code == "111":
                rows = [r for r in rows if r["dEven"] <= 20260802]
            return {"closingPriceDaily": rows}

    def ambiguous(self, symbol="خکاوه"):
        cands = [{"ins_code": self.OLD, "symbol": symbol, "name": "سایپا دیزل", "flow": 4},
                 {"ins_code": self.NEW, "symbol": symbol, "name": "سایپا دیزل", "flow": 1}]
        return SymbolMapping.objects.create(symbol=symbol, status="ambiguous", candidates=cands)

    def test_picks_the_instrument_that_traded_most_recently(self):
        m = resolve_ambiguous(self.TwoListings(), self.ambiguous())
        self.assertEqual((m.status, m.instrument.ins_code), ("matched", self.NEW))

    def test_tie_stays_ambiguous(self):
        m = resolve_ambiguous(FakeClient(), self.ambiguous())    # both candidates return the same rows
        self.assertEqual((m.status, m.instrument), ("ambiguous", None))

    def test_no_trades_stays_ambiguous(self):
        dead = FakeClient(daily={"closingPriceDaily": [r for r in load("tsetmc_daily_sample.json")["closingPriceDaily"] if r["zTotTran"] == 0]})
        self.assertEqual(resolve_ambiguous(dead, self.ambiguous()).status, "ambiguous")

    def test_command_resolve_flag(self):
        self.ambiguous()
        out = StringIO()
        with mock.patch("letters.management.commands.map_symbols.TsetmcClient", return_value=self.TwoListings()):
            call_command("map_symbols", "--limit", "0", "--resolve", stdout=out)
        self.assertEqual(SymbolMapping.objects.get(symbol="خکاوه").instrument.ins_code, self.NEW)
        self.assertIn("خکاوه: matched -> 222", out.getvalue())


class SmartMappingTests(TestCase):
    """Synthetic search hits shaped like the real unmatched cases."""

    def client_returning(self, by_text):
        class C:
            def __init__(self):
                self.calls = []

            def search(self, text):
                self.calls.append(text)
                return {"instrumentSearch": by_text.get(text, [])}
        return C()

    @staticmethod
    def hit(code, symbol, name, flow=1):
        return {"insCode": code, "lVal18AFC": symbol, "lVal30": name, "flow": flow}

    def test_fund_suffix_stripped_then_exact_core_matches(self):
        c = self.client_returning({
            "آشنا ثابت": [],
            "آشنا": [self.hit("111", "آشنا", "صندوق سرمایه‌گذاری آشنا")],
        })
        m = map_symbol(c, "آشنا ثابت")
        self.assertEqual((m.status, m.instrument.ins_code), ("matched", "111"))
        self.assertEqual(c.calls, ["آشنا ثابت", "آشنا"])   # one extra search, only when needed

    def test_exact_match_costs_one_search(self):
        c = self.client_returning({"آشنا": [self.hit("111", "آشنا", "صندوق آشنا")]})
        map_symbol(c, "آشنا")
        self.assertEqual(c.calls, ["آشنا"])

    def test_debt_and_filter_candidates_are_rejected(self):
        c = self.client_returning({
            "دخانیات": [self.hit("222", "فیلتر دخانیات", "فیلتر شیکونین")],
            "شهر فرش": [self.hit("333", "مرابحه شهر فرش", "اوراق مرابحه شهر فرش")],
        })
        for sym in ("دخانیات", "شهر فرش"):
            m = map_symbol(c, sym)
            self.assertEqual(m.status, "unmatched", sym)
            self.assertIsNone(m.instrument)
            self.assertTrue(any("debt/filter" in x["reason"] for x in m.candidates), sym)

    def test_fuzzy_below_threshold_stays_for_review(self):
        c = self.client_returning({
            "برلیان بازار": [],
            "برلیان": [self.hit("444", "برلیا", "صندوق برلیا")],   # similar, not identical
        })
        m = map_symbol(c, "برلیان بازار")
        self.assertNotEqual(m.status, "matched")
        self.assertIsNone(m.instrument)
        self.assertTrue(m.candidates)

    def test_two_exact_core_matches_stay_ambiguous(self):
        c = self.client_returning({
            "فراز بازار": [],
            "فراز": [self.hit("555", "فراز", "صندوق فراز"),
                     self.hit("666", "فراز", "صندوق فراز قدیم")],
        })
        m = map_symbol(c, "فراز بازار")
        self.assertEqual(m.status, "ambiguous")
        self.assertIsNone(m.instrument)
        self.assertEqual(len(m.candidates), 2)


class IncrementalSyncTests(TestCase):
    def setUp(self):
        self.inst = Instrument.objects.create(ins_code=INS, symbol="فملی")

    def test_window_sized_to_gap(self):
        from datetime import timedelta

        from django.utils import timezone

        from letters.market import incremental_window
        today = timezone.localdate()
        self.assertEqual(incremental_window(today, today), 30)          # synced today: minimum
        self.assertGreater(incremental_window(today - timedelta(days=180), today), 100)
        self.assertLessEqual(incremental_window(today - timedelta(days=5000), today), 250)

    def test_report_counts_new_rows_and_requests(self):
        from letters.market import sync_prices_report
        c = FakeClient()
        first = sync_prices_report(c, self.inst)
        self.assertEqual((first["requests"], first["rows_new"], first["rows_stored"]), (1, 11, 11))
        second = sync_prices_report(c, self.inst)
        self.assertEqual(second["rows_new"], 0)                          # nothing duplicated
        self.assertEqual(DailyPrice.objects.count(), 11)


class DuplicateMappingTests(TestCase):
    def client_returning(self, by_text):
        class C:
            def search(self, text):
                return {"instrumentSearch": by_text.get(text, [])}
        return C()

    @staticmethod
    def hit(code, symbol, name, flow=1):
        return {"insCode": code, "lVal18AFC": symbol, "lVal30": name, "flow": flow}

    def test_core_match_to_already_mapped_inscode_stays_ambiguous(self):
        c = self.client_returning({
            "اعتماد": [self.hit("777", "اعتماد", "صندوق سرمایه‌گذاری اعتماد")],
            "اعتماد بازار": [],
        })
        first = map_symbol(c, "اعتماد")
        self.assertEqual(first.status, "matched")
        second = map_symbol(c, "اعتماد بازار")   # core search finds the same insCode
        self.assertEqual(second.status, "ambiguous")
        self.assertIsNone(second.instrument)     # prices must not attach yet
        self.assertIn("already mapped", second.candidates[0]["reason"])

    def test_duplicate_listing_with_verdicts(self):
        from letters.market import duplicate_instruments
        inst = Instrument.objects.create(ins_code="777", symbol="اعتماد",
                                         name="صندوق سرمایه‌گذاری اعتماد")
        SymbolMapping.objects.create(symbol="اعتماد", instrument=inst, status="matched")
        SymbolMapping.objects.create(symbol="اعتماد بازار", instrument=inst, status="matched")
        dups = duplicate_instruments()
        self.assertEqual(len(dups), 1)
        verdicts = {r["symbol"]: r["verdict"] for r in dups[0]["mappings"]}
        self.assertIn("exact", verdicts["اعتماد"])
        self.assertIn("REVIEW", verdicts["اعتماد بازار"])


class NightlyRunTests(TestCase):
    def test_stops_on_backfill_429_and_reports_coverage(self):
        from unittest import mock
        out = StringIO()
        with mock.patch("letters.management.commands.nightly_run.download_pending_excels",
                        return_value={"rate_limited": True, "remaining": 5, "batch": 5}):
            call_command("nightly_run", "--skip-sync", "--skip-market", stdout=out)
        text = out.getvalue()
        self.assertIn("coverage:", text)

    def test_idempotent_second_run_no_new_mapping_searches(self):
        from unittest import mock
        letter(1, "فملی")
        fake = FakeClient()
        with mock.patch("letters.management.commands.nightly_run.TsetmcClient", return_value=fake):
            call_command("nightly_run", "--skip-sync", "--skip-backfill", stdout=StringIO())
            searches = sum(1 for c in fake.calls if c[0] == "search")
            call_command("nightly_run", "--skip-sync", "--skip-backfill", stdout=StringIO())
        self.assertEqual(sum(1 for c in fake.calls if c[0] == "search"), searches)
