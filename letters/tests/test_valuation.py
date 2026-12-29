"""Numbers and headers below are REAL values from parsed Codal files (قرن consolidated 6 months, قلرست 3 months
with a fiscal year ending 1405/04/31)."""
from datetime import date
from decimal import Decimal

import jdatetime
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from letters.excel_html import squash
from letters.market_models import DailyPrice, Instrument, SymbolMapping
from letters.metrics import compute_snapshots
from letters.models import Letter, StatementLine, StatementTable
from letters.valuation import UNVERIFIED, header_dates, ttm_value, valuation

H6 = ["شرح", "دوره منتهی به 1405/06/31", "تجدید ارائه شده دوره منتهی به 1404/06/31",
      "تجدید ارائه شده دوره منتهی به 1404/12/29", "درصد تغییر"]
H3_TIR = ["شرح", "دوره منتهی به 1405/07/30", "تجدید ارائه شده دوره منتهی به 1404/07/30",
          "تجدید ارائه شده دوره منتهی به 1405/04/31"]
D = Decimal


class HeaderAndTtmTests(TestCase):
    def test_header_dates_skip_pct_column(self):
        self.assertEqual(header_dates(H6), [(1405, 6, 31), (1404, 6, 31), (1404, 12, 29)])
        self.assertEqual(header_dates(["شرح", "x", "y"]), [None, None])

    def test_six_month_ttm_real_numbers(self):
        v, why = ttm_value(D(35621095), D(13261517), D(36532403), 6, header_dates(H6))
        self.assertEqual((v, why), (D(58891981), ""))                      # 35,621,095 + 36,532,403 - 13,261,517

    def test_fiscal_year_not_ending_in_esfand(self):
        v, _ = ttm_value(D(3026616), D(1709922), D(7119558), 3, header_dates(H3_TIR))
        self.assertEqual(v, D(8436252))

    def test_annual_is_just_the_current_value(self):
        self.assertEqual(ttm_value(D(100), None, None, 12, [])[0], D(100))

    def test_refuses_when_headers_do_not_prove_the_columns(self):
        ok = [(1405, 6, 31), (1404, 6, 31), (1404, 12, 29)]
        self.assertIsNone(ttm_value(D(1), D(1), D(1), 6, [(1405, 6, 31), (1404, 6, 31), (1405, 3, 31)])[0])    # col 3 is a quarter, not a year end
        self.assertIsNone(ttm_value(D(1), D(1), D(1), 6, [(1405, 6, 31), None, (1404, 12, 29)])[0])
        self.assertIsNone(ttm_value(D(1), None, D(1), 6, ok)[0])
        self.assertIsNone(ttm_value(D(1), D(1), D(1), 1, ok)[0])
        self.assertIsNone(ttm_value(None, D(1), D(1), 6, ok)[0])


def build(symbol="قرن", shares=10_000_000_000, close=28690, consolidated=True, eps=None):
    letter = Letter.objects.create(
        tracing_no=1, symbol=symbol, company_name="x", title="t", published_at="2026-12-03T10:00:00Z", raw={},
        unit_rials=1_000_000, unit_source="file", period_months=6, period_end_jalali="1405/06/31")
    inc = StatementTable.objects.create(letter=letter, order=0, kind="income", is_consolidated=consolidated, headers=H6, rows=[])
    StatementLine.objects.create(table=inc, letter=letter, kind="income", is_consolidated=consolidated, order=0,
                                 label="سود(زیان) خالص", label_key=squash("سود(زیان) خالص"),
                                 v1=D(35621095), v2=D(13261517), v3=D(36532403))
    bal = StatementTable.objects.create(letter=letter, order=1, kind="balance", is_consolidated=consolidated, headers=H6, rows=[])
    StatementLine.objects.create(table=bal, letter=letter, kind="balance", is_consolidated=consolidated, order=0,
                                 label="جمع حقوق مالکانه", label_key=squash("جمع حقوق مالکانه"), v1=D(100_000_000), v2=D(90_000_000))
    compute_snapshots(letter)
    inst = Instrument.objects.create(ins_code="1", symbol=symbol, shares=shares, estimated_eps=eps, board="بازار اول (تابلوی اصلی) بورس")
    SymbolMapping.objects.create(symbol=symbol, instrument=inst, status="matched")
    DailyPrice.objects.create(instrument=inst, date=date(2026, 12, 16), close=D(close), last=D(close), first=D(close),
                              high=D(close), low=D(close), prev=D(close), trades=10, volume=1, value=1)
    # a newer row without trades (halted day) must not be used as "the price"
    DailyPrice.objects.create(instrument=inst, date=date(2026, 12, 17), close=D(1), last=D(1), first=D(0), high=D(0),
                              low=D(0), prev=D(1), trades=0, volume=0, value=0)
    return inst


class ValuationTests(TestCase):
    def test_pe_pb_marketcap(self):
        build(eps=D(5889))
        v = valuation("قرن", True, today=jdatetime.date(1405, 9, 27))
        self.assertEqual(v["ttm_net_income"], D(58891981))                       # million rials
        self.assertEqual(v["eps"], D(58891981) * 1_000_000 / D(10_000_000_000))  # 5,889.1981 rials
        self.assertEqual(v["close"], D(28690))                                   # the halted row is ignored
        self.assertAlmostEqual(float(v["pe"]), 28690 / 5889.1981, places=6)
        self.assertEqual(v["market_cap"], D(286_900_000))                        # million rials
        self.assertAlmostEqual(float(v["pb"]), 2.869, places=6)                  # 286.9 B / 100 B (equity 100,000,000 M)
        self.assertAlmostEqual(float(v["eps_vs_tsetmc"]), 1.0, places=3)
        self.assertEqual(v["note"], "")

    def _add_capital(self, million_rials):
        bal = StatementTable.objects.get(kind="balance")
        StatementLine.objects.create(table=bal, letter=bal.letter, kind="balance", is_consolidated=True, order=1,
                                     label="سرمایه", label_key=squash("سرمایه"), v1=D(million_rials))

    def test_capital_increase_since_period_end_is_flagged(self):
        build()   # 10B shares today
        self._add_capital(5_000_000)   # statement capital = 5B shares at 1,000 rials nominal
        v = valuation("قرن", True, today=jdatetime.date(1405, 9, 27))
        self.assertTrue(v["capital_changed"])
        self.assertEqual(v["shares_at_period_end"], 5_000_000_000)
        self.assertIn("capital changed since period end", v["note"])
        # EPS on today's shares is half the period-end-share EPS; P/E is market cap / TTM either way.
        self.assertEqual(v["eps_period_shares"], v["eps"] * 2)
        # P/B on pre-increase equity vs equity topped up by a cash increase of 5,000,000M rials.
        self.assertAlmostEqual(float(v["pb"]), 2.869, places=6)
        self.assertAlmostEqual(float(v["pb_if_cash_increase"]), 286_900_000 / 105_000_000, places=6)

    def test_unchanged_capital_is_not_flagged(self):
        build()
        self._add_capital(10_000_000)   # exactly today's 10B shares
        v = valuation("قرن", True, today=jdatetime.date(1405, 9, 27))
        self.assertFalse(v["capital_changed"])
        self.assertEqual(v["shares_at_period_end"], 10_000_000_000)
        self.assertIsNone(v["pb_if_cash_increase"])
        self.assertEqual(v["note"], "")

    def test_implausible_share_mismatch_is_a_caveat_not_a_flag(self):
        build()
        self._add_capital(100_000_000)   # implies 100B shares: different nominal value or stale statement
        v = valuation("قرن", True, today=jdatetime.date(1405, 9, 27))
        self.assertFalse(v["capital_changed"])
        self.assertIn("does not match statement capital", v["note"])

    def test_loss_has_no_pe(self):
        build()
        StatementLine.objects.filter(label="سود(زیان) خالص").update(v1=D(-5), v3=D(-1), v2=D(0))
        v = valuation("قرن", True)
        self.assertIsNone(v["pe"])
        self.assertIn("loss-making", v["note"])

    def test_unproven_columns_give_reason_not_number(self):
        build()
        StatementTable.objects.filter(kind="income").update(headers=["شرح", "دوره", "دوره", "دوره"])
        v = valuation("قرن", True)
        self.assertIsNone(v["pe"])
        self.assertIn("no dates", v["note"])

    def test_other_scope_and_unmapped_symbol_return_none(self):
        build()
        self.assertIsNone(valuation("قرن", False))
        self.assertIsNone(valuation("نامعلوم", True))

    def test_command_prints_a_row(self):
        build(eps=D(5889))
        out = StringIO()
        call_command("show_valuation", stdout=out)
        text = out.getvalue()
        self.assertIn("قرن | cons | 1405/06/31 | 6 | 2026-12-16 | 28690", text)
        self.assertIn("| 1.00 |", text)


H_UNDATED = ["شرح", "دوره منتهی به", "تجدید ارائه شده دوره مالی منتهی به", "تجدید ارائه شده سال مالی منتهی به", "درصد تغییر"]
H_BANK = ["شرح", "دوره منتهی به 1405/06/31", "تجدید ارائه شده 1404/06/31", "درصد تغییرات"]


def add_letter(symbol, no, months, period_end, headers, v1, v2, v3, consolidated=False, equity=100_000_000, extra=None):
    letter = Letter.objects.create(
        tracing_no=no, symbol=symbol, company_name="x", title="t", published_at=f"2026-12-{no % 28 + 1:02d}T10:00:00Z", raw={},
        unit_rials=1_000_000, unit_source="file", period_months=months, period_end_jalali=period_end)
    t = StatementTable.objects.create(letter=letter, order=0, kind="income", is_consolidated=consolidated, headers=headers, rows=[])
    StatementLine.objects.create(table=t, letter=letter, kind="income", is_consolidated=consolidated, order=0,
                                 label="سود(زیان) خالص", label_key=squash("سود(زیان) خالص"), v1=v1, v2=v2, v3=v3)
    for i, (label, vals) in enumerate((extra or {}).items(), start=1):
        StatementLine.objects.create(table=t, letter=letter, kind="income", is_consolidated=consolidated, order=i, label=label,
                                     label_key=squash(label), v1=D(vals[0]), v2=D(vals[1]), v3=D(vals[2]) if vals[2] is not None else None)
    b = StatementTable.objects.create(letter=letter, order=1, kind="balance", is_consolidated=consolidated, headers=headers, rows=[])
    StatementLine.objects.create(table=b, letter=letter, kind="balance", is_consolidated=consolidated, order=0,
                                 label="جمع حقوق مالکانه", label_key=squash("جمع حقوق مالکانه"), v1=D(equity), v2=D(equity))
    compute_snapshots(letter)
    return letter


def map_with_price(symbol, shares=10_000_000_000, close=1000):
    inst = Instrument.objects.create(ins_code=symbol, symbol=symbol, shares=shares)
    SymbolMapping.objects.create(symbol=symbol, instrument=inst, status="matched")
    DailyPrice.objects.create(instrument=inst, date=date(2026, 12, 16), close=D(close), last=D(close), first=D(close),
                              high=D(close), low=D(close), prev=D(close), trades=5, volume=1, value=1)
    return inst


class RealWorldVariantsTests(TestCase):
    def test_prior_year_end(self):
        from letters.valuation import prior_year_end
        self.assertEqual(prior_year_end((1405, 6, 31), 6), (1404, 12))
        self.assertEqual(prior_year_end((1405, 7, 30), 3), (1405, 4))      # fiscal year ending in Tir
        self.assertEqual(prior_year_end((1405, 9, 30), 9), (1404, 12))

    def test_undated_headers_use_wording(self):
        # وصندوق consolidated, real values
        v, note = ttm_value(D(442206487), D(65042660), D(76955425), 6, header_dates(H_UNDATED), H_UNDATED[1:4])
        self.assertEqual(v, D(454119252))
        self.assertIn("undated", note)

    def test_undated_headers_without_year_wording_are_refused(self):
        v, note = ttm_value(D(1), D(1), D(1), 6, [None, None, None], ["دوره", "دوره", "دوره"])
        self.assertIsNone(v)

    def test_bank_with_two_columns_uses_the_annual_statement(self):
        add_letter("سامان", 1, 12, "1404/12/29", ["شرح", "سال مالی منتهی به 1404/12/29", "سال مالی منتهی به 1403/12/30"],
                   D(150_000_000), D(100_000_000), None)
        add_letter("سامان", 2, 6, "1405/06/31", H_BANK, D(106457138), D(31248229), None)
        map_with_price("سامان")
        v = valuation("سامان", False)
        self.assertEqual(v["period_end"], "1405/06/31")
        self.assertEqual(v["ttm_net_income"], D(225208909))        # 106,457,138 - 31,248,229 + 150,000,000
        self.assertIn("annual letter 1", v["note"])
        self.assertIsNotNone(v["pe"])

    def test_bank_without_parsed_annual_statement_says_so(self):
        add_letter("سامان", 2, 6, "1405/06/31", H_BANK, D(106457138), D(31248229), None)
        map_with_price("سامان")
        v = valuation("سامان", False)
        self.assertIsNone(v["pe"])
        self.assertIn("no parsed annual statement", v["note"])


H_ANNUAL = ["شرح", "دوره منتهی به", "تجدید ارائه شده سال مالی منتهی به", "درصد تغییر"]


class AnnualSupersedesInterimTests(TestCase):
    """Real case (زکوثر): the 6-month letter printed FY1404 as 38,290,714; the annual letter published LATER says 12,448,859."""

    def interim(self, no):
        return add_letter("زکوثر", no, 6, "1405/06/31", H_UNDATED, D(-3497008), D(-486650), D(38290714))

    def annual(self, no):
        return add_letter("زکوثر", no, 12, "1404/12/29", H_ANNUAL, D(12448859), D(17601616), None)

    def test_newer_annual_replaces_the_interim_fiscal_year_column(self):
        self.interim(1)
        self.annual(2)                       # published later
        map_with_price("زکوثر")
        v = valuation("زکوثر", False, today=jdatetime.date(1405, 9, 27))
        self.assertEqual(v["period_months"], 6)
        self.assertEqual(v["ttm_net_income"], D(9438501))          # -3,497,008 + 486,650 + 12,448,859
        self.assertIn("newer annual letter 2", v["note"])

    def test_older_annual_does_not_override_the_interim_column(self):
        self.annual(1)                       # published BEFORE the interim: the interim's column is the restated one
        self.interim(2)
        map_with_price("زکوثر")
        v = valuation("زکوثر", False, today=jdatetime.date(1405, 9, 27))
        self.assertEqual(v["ttm_net_income"], D(35280356))          # -3,497,008 + 486,650 + 38,290,714
        self.assertNotIn("newer annual", v["note"])


OP, REV = "سود(زیان) عملیاتی", "درآمدهای عملیاتی"


class EarningsQualityTests(TestCase):
    def setUp(self):
        self.n = 0

    def company(self, ni=(60_000_000, 20_000_000, 100_000_000), op=(80_000_000, 30_000_000, 120_000_000),
                rev=(600_000_000, 400_000_000, 900_000_000), growth=None, symbol="ک"):
        extra = {}
        if op:
            extra[OP] = op
        if rev:
            extra[REV] = rev
        self.n += 1
        add_letter(symbol, self.n, 6, "1405/06/31", H6, *[D(x) for x in ni], extra=extra)
        if growth is not None:
            from letters.models import FinancialSnapshot
            FinancialSnapshot.objects.filter(symbol=symbol).update(net_income_growth=D(growth[0]),
                                                                    revenue_growth=None if growth[1] is None else D(growth[1]))
        map_with_price(symbol)
        return valuation(symbol, False, today=jdatetime.date(1405, 9, 27))

    def test_core_profit_and_margin(self):
        v = self.company()
        self.assertEqual((v["ttm_net_income"], v["ttm_operating_profit"], v["ttm_revenue"]), (D(140_000_000), D(170_000_000), D(1_100_000_000)))
        self.assertAlmostEqual(float(v["core_share"]), 170 / 140, places=6)
        self.assertAlmostEqual(float(v["net_margin"]), 140 / 1100, places=6)
        self.assertFalse(v["non_operating_profit"])
        self.assertNotIn("non-operating", v["note"])

    def test_net_income_far_above_operating_profit_is_flagged(self):
        v = self.company(op=(20_000_000, 5_000_000, 40_000_000))          # ttm operating profit 55M vs net income 140M
        self.assertTrue(v["non_operating_profit"])
        self.assertIn("more than 2x operating profit", v["note"])

    def test_profit_with_an_operating_loss_is_flagged(self):
        v = self.company(op=(-10_000_000, -5_000_000, -20_000_000))
        self.assertTrue(v["non_operating_profit"])
        self.assertIn("despite an operating loss", v["note"])

    def test_missing_operating_line_means_unknown_not_false(self):
        v = self.company(op=None)
        self.assertIsNone(v["non_operating_profit"])
        self.assertIsNone(v["core_share"])

    def test_profit_jump_needs_weak_revenue_growth(self):
        self.assertTrue(self.company(growth=(5, 0.1))["profit_jump"])
        self.assertIn("profit up 500%", self.company(growth=(5, 0.1), symbol="ل")["note"])
        self.assertFalse(self.company(growth=(5, 1.0), symbol="م")["profit_jump"])      # revenue doubled: a real jump
        self.assertFalse(self.company(growth=(1, 0.0), symbol="ن")["profit_jump"])      # +100% is not flagged

    def test_unknown_revenue_growth_never_flags_a_jump(self):
        v = self.company(growth=(8, None), symbol="هـ")
        self.assertIsNone(v["profit_jump"])
        self.assertNotIn("profit up", v["note"])

    def test_net_income_above_revenue_is_noted(self):
        v = self.company(rev=(50_000_000, 30_000_000, 80_000_000), symbol="و")          # ttm revenue 100M, net income 140M
        self.assertAlmostEqual(float(v["net_margin"]), 1.4, places=6)
        self.assertIn("net income exceeds revenue", v["note"])


class FilerTypoTests(TestCase):
    """کگل (real): the 9-month letter labels column 2 «1403/09/30» although the numbers are the same period last year."""
    H_KAGOL = ["شرح", "دوره منتهی به 1405/06/31", "تجدید ارائه شده دوره منتهی به 1403/09/30",
               "تجدید ارائه شده دوره منتهی به 1404/09/30", "درصد تغییر"]

    def test_wrong_column_2_label_gives_an_unverified_number(self):
        v, note = ttm_value(D(122191150), D(95514665), D(153304023), 9, header_dates(self.H_KAGOL))
        self.assertEqual((v, note), (D(179980508), UNVERIFIED))

    def test_column_3_must_still_be_a_fiscal_year_end(self):
        v, _ = ttm_value(D(1), D(1), D(1), 9, [(1405, 6, 31), (1403, 9, 30), (1405, 3, 31)])      # a quarter, not a year end
        self.assertIsNone(v)
        v, _ = ttm_value(D(1), D(1), D(1), 6, [(1405, 6, 31), (1403, 6, 31), (1404, 12, 29)])     # col 2 two years back, col 3 fine
        self.assertEqual(v, D(1))

    def test_valuation_marks_it(self):
        add_letter("ک", 1, 9, "1405/06/31", self.H_KAGOL, D(122191150), D(95514665), D(153304023))
        map_with_price("ک")
        v = valuation("ک", False, today=jdatetime.date(1405, 9, 27))
        self.assertTrue(v["unverified"])
        self.assertEqual(v["ttm_net_income"], D(179980508))
        self.assertIn("UNVERIFIED", v["note"])
