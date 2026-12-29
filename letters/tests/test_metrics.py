from decimal import Decimal

from django.test import TestCase

from letters.metrics import compute_snapshots, growth, ratio
from letters.models import FinancialSnapshot, Letter, StatementLine, StatementTable


def mk_letter(no=1, unit_rials=1_000_000, unit_source="file"):
    return Letter.objects.create(
        tracing_no=no, symbol="شنمونه", company_name="x", title="t", published_at="2026-12-03T10:00:00Z",
        raw={}, unit_rials=unit_rials, unit_source=unit_source, period_months=6, period_end_jalali="1405/06/31",
    )


def add(letter, kind, consolidated, rows):
    t = StatementTable.objects.create(letter=letter, order=StatementTable.objects.count(), kind=kind, is_consolidated=consolidated, rows=[])
    for i, (label, key, v1, v2) in enumerate(rows):
        StatementLine.objects.create(table=t, letter=letter, kind=kind, is_consolidated=consolidated, order=i,
                                     label=label, label_key=key, v1=v1, v2=v2)


INC = [
    ("درآمدهای عملیاتی", "درآمدهایعملیاتی", 1000, 800),
    ("بهای تمام شده درآمدهای عملیاتی", "بهایتمامشدهدرآمدهایعملیاتی", -600, -500),
    ("سود(زیان) ناخالص", "سود(زیان)ناخالص", 400, 300),
    ("سود(زیان) عملیاتی", "سود(زیان)عملیاتی", 250, 200),
    ("هزینه‌های مالی", "هزینههایمالی", -50, -40),
    ("سود(زیان) خالص", "سود(زیان)خالص", 100, -50),
]
BAL = [
    ("جمع دارایی‌ها", "جمعداراییها", 2000, 1900),
    ("جمع دارایی‌های جاری", "جمعداراییهایجاری", 800, 700),
    ("جمع بدهی‌ها", "جمعبدهیها", 1200, 1100),
    ("جمع بدهی‌های جاری", "جمعبدهیهایجاری", 400, 380),
    ("جمع حقوق مالکانه", "جمعحقوقمالکانه", 800, 800),
    ("موجودی نقد", "موجودینقد", 200, 150),
]


class RatioHelpers(TestCase):
    def test_ratio_and_growth(self):
        self.assertEqual(ratio(Decimal(1), Decimal(4)), Decimal("0.25"))
        self.assertIsNone(ratio(Decimal(1), Decimal(0)))
        self.assertEqual(growth(Decimal(1000), Decimal(800)), Decimal("0.25"))
        self.assertEqual(growth(Decimal(100), Decimal(-50)), Decimal(3))     # (100+50)/50, Codal convention
        self.assertIsNone(growth(Decimal(1), Decimal(0)))


class SnapshotTests(TestCase):
    def test_operating_company_ratios(self):
        l = mk_letter()
        add(l, "income", True, INC)
        add(l, "balance", True, BAL)
        self.assertEqual(compute_snapshots(l), 1)
        s = FinancialSnapshot.objects.get()
        self.assertEqual(s.entity_type, "operating")
        self.assertTrue(s.is_consolidated)
        self.assertEqual((s.revenue, s.net_income, s.total_assets), (Decimal(1000), Decimal(100), Decimal(2000)))
        self.assertEqual(s.gross_margin, Decimal("0.4"))
        self.assertEqual(s.operating_margin, Decimal("0.25"))
        self.assertEqual(s.net_margin, Decimal("0.1"))
        self.assertEqual(s.current_ratio, Decimal(2))
        self.assertEqual(s.debt_ratio, Decimal("0.6"))
        self.assertEqual(s.equity_ratio, Decimal("0.4"))
        self.assertEqual(s.revenue_growth, Decimal("0.25"))
        self.assertEqual(s.net_income_growth, Decimal(3))

    def test_unit_normalised_to_million_rials(self):
        l = mk_letter(unit_rials=1000)  # thousand rials
        add(l, "income", False, INC)
        compute_snapshots(l)
        s = FinancialSnapshot.objects.get()
        self.assertEqual(s.revenue, Decimal(1))      # 1000 thousand rials = 1 million rials
        self.assertEqual(s.gross_margin, Decimal("0.4"))  # ratios do not depend on unit

    def test_consolidated_and_standalone_kept_apart(self):
        l = mk_letter()
        add(l, "income", True, INC)
        add(l, "income", False, [("درآمدهای عملیاتی", "درآمدهایعملیاتی", 500, 400), ("سود(زیان) ناخالص", "سود(زیان)ناخالص", 100, 90)])
        self.assertEqual(compute_snapshots(l), 2)
        self.assertEqual(FinancialSnapshot.objects.get(is_consolidated=True).revenue, Decimal(1000))
        self.assertEqual(FinancialSnapshot.objects.get(is_consolidated=False).revenue, Decimal(500))

    def test_fund_and_other_entity_types(self):
        fund = mk_letter(2)
        add(fund, "income", False, [("سود(زیان) خالص", "سود(زیان)خالص", 5, 3),
                                     ("خالص دارایی‌ها (واحدهای سرمایه‌گذاری) اول دوره", "خالصداراییها(واحدهایسرمایهگذاری)اولدوره", 100, 90)])
        compute_snapshots(fund)
        self.assertEqual(FinancialSnapshot.objects.get(letter=fund).entity_type, "fund")
        other = mk_letter(3)
        add(other, "income", False, [("سود(زیان) خالص", "سود(زیان)خالص", 5, 3)])
        compute_snapshots(other)
        self.assertEqual(FinancialSnapshot.objects.get(letter=other).entity_type, "other")

    def test_bank_income_labels(self):
        # Banks (e.g. وبملت) print «جمع درآمدهای عملیاتی» instead of «درآمدهای عملیاتی»
        # and have no cost-of-sales/gross-profit lines; revenue and margins must still compute.
        l = mk_letter(4)
        add(l, "income", False, [
            ("درآمد تسهیلات اعطایی و سپرده‌گذاری و اوراق بدهی", "درآمدتسهیلاتاعطاییوسپردهگذاریواوراقبدهی", 900, 700),
            ("هزینه سود سپرده‌ها", "هزینهسودسپردهها", -500, -400),
            ("جمع درآمدهای عملیاتی", "جمعدرآمدهایعملیاتی", 1000, 800),
            ("سود(زیان) عملیاتی", "سود(زیان)عملیاتی", 300, 240),
            ("سود(زیان) خالص", "سود(زیان)خالص", 250, 200),
        ])
        add(l, "balance", False, BAL)
        compute_snapshots(l)
        s = FinancialSnapshot.objects.get()
        self.assertEqual(s.entity_type, "other")  # banks stay in the holding/bank/insurer bucket
        self.assertEqual((s.revenue, s.operating_profit, s.net_income), (Decimal(1000), Decimal(300), Decimal(250)))
        self.assertEqual(s.operating_margin, Decimal("0.3"))
        self.assertEqual(s.net_margin, Decimal("0.25"))
        self.assertEqual(s.revenue_growth, Decimal("0.25"))
        self.assertIsNone(s.gross_margin)

    def test_bank_vabmellat_income_labels(self):
        # وبملت's real statements (verified 2026-12-29) print «درآمد عملیاتی»,
        # then «هزینه سود سپرده‌ها» and a gross-profit line, with no cost of sales.
        l = mk_letter(5)
        add(l, "income", False, [
            ("درآمد تسهیلات اعطایی", "درآمدتسهیلاتاعطایی", 900, 700),
            ("درآمد عملیاتی", "درآمدعملیاتی", 1000, 800),
            ("هزینه سود سپرده‌ها", "هزینهسودسپردهها", -600, -500),
            ("سود(زیان) ناخالص", "سود(زیان)ناخالص", 400, 300),
            ("سود(زیان) عملیاتی", "سود(زیان)عملیاتی", 300, 240),
            ("سود(زیان)خالص", "سود(زیان)خالص", 250, 200),
        ])
        add(l, "balance", False, BAL)
        compute_snapshots(l)
        s = FinancialSnapshot.objects.get()
        self.assertEqual(s.entity_type, "other")
        self.assertEqual((s.revenue, s.gross_profit, s.net_income), (Decimal(1000), Decimal(400), Decimal(250)))
        self.assertEqual(s.gross_margin, Decimal("0.4"))
        self.assertEqual(s.operating_margin, Decimal("0.3"))
        self.assertEqual(s.net_margin, Decimal("0.25"))

    def test_insurer_income_labels(self):
        # البرز's real statements (verified 2026-12-30): revenue is «درآمدهای بیمه ای»
        # and gross profit «سود (زیان) ناخالص فعالیتهای بیمه ای», with no cost of sales.
        l = mk_letter(6)
        add(l, "income", False, [
            ("درآمد حق بیمه ناخالص", "درآمدحقبیمهناخالص", 900, 700),
            ("درآمدهای بیمه ای", "درآمدهایبیمهای", 1000, 800),
            ("خسارت و مزایای پرداختی خالص", "خسارتومزایایپرداختیخالص", -600, -500),
            ("سود (زیان) ناخالص فعالیتهای بیمه ای", "سود(زیان)ناخالصفعالیتهایبیمهای", 400, 300),
            ("سود (زیان) عملیاتی", "سود(زیان)عملیاتی", 300, 240),
            ("سود (زیان) خالص", "سود(زیان)خالص", 250, 200),
        ])
        add(l, "balance", False, BAL)
        compute_snapshots(l)
        s = FinancialSnapshot.objects.get()
        self.assertEqual(s.entity_type, "other")  # insurers stay in the bank/insurer bucket
        self.assertEqual((s.revenue, s.gross_profit, s.net_income), (Decimal(1000), Decimal(400), Decimal(250)))
        self.assertEqual(s.gross_margin, Decimal("0.4"))
        self.assertEqual(s.operating_margin, Decimal("0.3"))
        self.assertEqual(s.net_margin, Decimal("0.25"))
        self.assertEqual(s.debt_ratio, Decimal("0.6"))

    def test_holding_standalone_labels(self):
        # وخارزم standalone (verified 2026-12-30): revenue «جمع درآمدهای عملیاتی»,
        # no cost of sales / gross profit, so it stays in the «other» bucket.
        l = mk_letter(7)
        add(l, "income", False, [
            ("درآمد سود سهام", "درآمدسودسهام", 800, 700),
            ("جمع درآمدهای عملیاتی", "جمعدرآمدهایعملیاتی", 1000, 900),
            ("سود (زیان) عملیاتی", "سود(زیان)عملیاتی", 950, 850),
            ("سود (زیان) خالص", "سود(زیان)خالص", 900, 800),
        ])
        add(l, "balance", False, BAL)
        compute_snapshots(l)
        s = FinancialSnapshot.objects.get()
        self.assertEqual(s.entity_type, "other")
        self.assertEqual(s.revenue, Decimal(1000))
        self.assertEqual(s.operating_margin, Decimal("0.95"))
        self.assertEqual(s.net_margin, Decimal("0.9"))
        self.assertIsNone(s.gross_margin)

    def test_fund_labels(self):
        # آسام (verified 2026-12-30): revenue «جمع درآمدها», equity is «خالص دارایی‌ها»
        # on the «صورت خالص دارایی‌ها» balance sheet.
        l = mk_letter(8)
        add(l, "income", False, [
            ("جمع درآمدها", "جمعدرآمدها", 1000, 900),
            ("سود (زیان) قبل از هزینه‌های مالی", "سود(زیان)قبلازهزینههایمالی", 950, 850),
            ("سود (زیان) خالص", "سود(زیان)خالص", 900, 800),
            ("خالص دارایی‌ها (واحدهای سرمایه‌گذاری) پایان دوره", "خالصداراییها(واحدهایسرمایهگذاری)پایاندوره", 5000, 4000),
        ])
        add(l, "balance", False, [
            ("جمع دارایی‌ها", "جمعداراییها", 1100, 1000),
            ("جمع بدهی‌ها", "جمعبدهیها", 100, 90),
            ("خالص دارایی‌ها", "خالصداراییها", 1000, 910),
        ])
        compute_snapshots(l)
        s = FinancialSnapshot.objects.get()
        self.assertEqual(s.entity_type, "fund")
        self.assertEqual((s.revenue, s.equity, s.total_assets), (Decimal(1000), Decimal(1000), Decimal(1100)))
        self.assertEqual(s.net_margin, Decimal("0.9"))
        self.assertAlmostEqual(float(s.debt_ratio), 100 / 1100, places=4)

    def test_unknown_unit_gives_ratios_but_no_money(self):
        l = mk_letter(unit_rials=None, unit_source="")
        add(l, "income", True, INC)
        compute_snapshots(l)
        s = FinancialSnapshot.objects.get()
        self.assertIsNone(s.revenue)
        self.assertEqual(s.gross_margin, Decimal("0.4"))

    def test_recompute_is_idempotent(self):
        l = mk_letter()
        add(l, "income", True, INC)
        compute_snapshots(l)
        compute_snapshots(l)
        self.assertEqual(FinancialSnapshot.objects.count(), 1)


class CurrentAuditedTests(TestCase):
    def test_current_audited_from_table_status(self):
        l = mk_letter()
        add(l, "income", True, INC)
        l.tables.update(audit=["unaudited", "audited", "audited"])
        compute_snapshots(l)
        self.assertIs(FinancialSnapshot.objects.get().current_audited, False)

    def test_current_audited_unknown_without_status(self):
        l = mk_letter()
        add(l, "income", True, INC)
        compute_snapshots(l)
        self.assertIsNone(FinancialSnapshot.objects.get().current_audited)


class EntityAndSubjectTests(TestCase):
    def test_revenue_without_cost_of_sales_is_other(self):
        l = mk_letter()
        rows = [r for r in INC if r[1] != "بهایتمامشدهدرآمدهایعملیاتی"] + [("بهای تمام شده درآمدهای عملیاتی", "بهایتمامشدهدرآمدهایعملیاتی", 0, 0)]
        add(l, "income", True, rows)
        compute_snapshots(l)
        self.assertEqual(FinancialSnapshot.objects.get().entity_type, "other")

    def test_snapshot_copies_subject_company(self):
        l = mk_letter()
        l.subject_company = "شرکت زیرمجموعه"
        l.save()
        add(l, "income", False, INC)
        compute_snapshots(l)
        self.assertEqual(FinancialSnapshot.objects.get().subject_company, "شرکت زیرمجموعه")
