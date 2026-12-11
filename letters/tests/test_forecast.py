from decimal import Decimal

from django.test import TestCase

from letters.forecast import extract_forecast
from letters.metrics import compute_snapshots
from letters.models import FinancialSnapshot, StatementTable
from letters.tests.test_metrics import BAL, INC, add, mk_letter

# Rows copied from real ن-10 files (interpretive report).
FORECAST_ROWS = [  # annual letter (شپدیس): forecast column is a full year
    ['شرح', 'سال مالی 1400/06/31', 'سال مالی 1401/06/31', 'سال مالی 1402/06/31', 'سال مالی 1403/06/31', 'سال مالی 1404/06/31', 'سال مالی 1405/06/31', 'برآورد دوره 12 ماهه منتهی به 1406/06/31'],
    ['مبلغ فروش', '197,398,681', '431,582,823', '347,856,284', '424,017,802', '600,474,556', '866,967,662', '1,129,574,265'],
    ['مبلغ بهای تمام شده', '(70,710,577)', '(159,682,555)', '(137,742,585)', '(209,022,764)', '(303,172,287)', '(456,426,682)', '(573,467,016)'],
]
SIX_MONTH_ROWS = [  # interim 6-month letter (قرن): last actual column is year-to-date, forecast is the REST of the year
    ['شرح', 'سال مالی 1400/12/29', 'سال مالی 1401/12/29', 'سال مالی 1402/12/29', 'سال مالی 1403/12/30', 'سال مالی 1404/12/29', 'سال مالی 1405/06/31', 'برآورد دوره 6 ماهه منتهی به 1405/12/29'],
    ['مبلغ فروش', '23,112,181', '37,815,619', '55,622,077', '85,848,942', '165,758,321', '136,694,042', '283,441,356'],
    ['مبلغ بهای تمام شده', '(17,756,829)', '(26,469,112)', '(37,541,099)', '(57,150,840)', '(110,056,950)', '(93,366,925)', '(201,885,602)'],
]
NINE_MONTH_ROWS = [  # interim 3-month letter (قلرست), fiscal year ends in month 04
    ['شرح', 'سال مالی 1401/04/31', 'سال مالی 1402/04/31', 'سال مالی 1403/04/31', 'سال مالی 1404/04/31', 'سال مالی 1405/04/31', 'سال مالی 1405/07/30', 'برآورد دوره 9 ماهه منتهی به 1406/04/31'],
    ['مبلغ فروش', '2,958,050', '4,577,440', '5,554,510', '9,617,141', '26,963,345', '8,046,350', '34,800,741'],
    ['مبلغ بهای تمام شده', '(2,096,209)', '(2,757,441)', '(4,241,880)', '(8,231,554)', '(21,083,745)', '(4,340,252)', '(24,517,662)'],
]
COST_ROWS = [  # the cost breakdown table next to it must NOT be read as a forecast
    ['شرح', 'سال مالی منتهی به 1404/06/31 (میلیون ریال)', 'دوره 12 ماهه منتهی به 1405/06/31 (میلیون ریال)', 'برآورد دوره 12 ماهه منتهی به 1406/06/31'],
    ['مواد مستقیم مصرفی', '132,950,558', '181,530,384', '190,202,408'],
]
STAFF_ROWS = [
    ['شرح', 'سال مالی منتهی به 1404/06/31', 'دوره 12 ماهه منتهی به 1405/06/31', 'برآورد دوره 12 ماهه منتهی به 1406/06/31'],
    ['تعداد پرسنل تولیدی شرکت', '734', '737', '737'],
]


class ExtractForecastTests(TestCase):
    def test_annual_letter(self):
        fc = extract_forecast(FORECAST_ROWS)
        self.assertEqual((fc["period_end"], fc["months"]), ("1406/06/31", 12))
        self.assertEqual(fc["sales"], Decimal("1129574265"))
        self.assertEqual(fc["cogs"], Decimal("-573467016"))
        self.assertEqual(fc["full_year_sales"], Decimal("1129574265"))
        self.assertEqual(fc["last_full_year_period_end"], "1405/06/31")
        self.assertEqual(fc["last_full_year_sales"], Decimal("866967662"))

    def test_six_month_letter_forecast_is_the_rest_of_the_year(self):
        fc = extract_forecast(SIX_MONTH_ROWS)
        self.assertEqual((fc["period_end"], fc["months"]), ("1405/12/29", 6))
        self.assertEqual(fc["sales"], Decimal("283441356"))                      # second half only
        self.assertEqual(fc["full_year_sales"], Decimal("136694042") + Decimal("283441356"))   # YTD + rest
        self.assertEqual(fc["last_full_year_period_end"], "1404/12/29")          # NOT the 1405/06/31 interim column
        self.assertEqual(fc["last_full_year_sales"], Decimal("165758321"))

    def test_nine_month_forecast_with_fiscal_year_not_in_esfand(self):
        fc = extract_forecast(NINE_MONTH_ROWS)
        self.assertEqual(fc["months"], 9)
        self.assertEqual(fc["full_year_sales"], Decimal("8046350") + Decimal("34800741"))
        self.assertEqual(fc["last_full_year_period_end"], "1405/04/31")
        self.assertEqual(fc["last_full_year_sales"], Decimal("26963345"))

    def test_leap_year_esfand_30_counts_as_full_year(self):
        rows = [['شرح', 'سال مالی 1403/12/30', 'سال مالی 1404/12/29', 'برآورد دوره 12 ماهه منتهی به 1405/12/29'],
                ['مبلغ فروش', '10', '20', '30']]
        self.assertEqual(extract_forecast(rows)["last_full_year_period_end"], "1404/12/29")

    def test_interim_without_ytd_column_has_no_full_year_figure(self):
        rows = [['شرح', 'سال مالی 1404/12/29', 'برآورد دوره 6 ماهه منتهی به 1405/12/29'], ['مبلغ فروش', '100', '60']]
        fc = extract_forecast(rows)
        self.assertEqual(fc["sales"], Decimal(60))
        self.assertIsNone(fc["full_year_sales"])
        self.assertEqual(fc["last_full_year_sales"], Decimal(100))

    def test_other_tables_are_ignored(self):
        self.assertIsNone(extract_forecast(COST_ROWS))
        self.assertIsNone(extract_forecast(STAFF_ROWS))
        self.assertIsNone(extract_forecast([["x", "y"]]))
        self.assertIsNone(extract_forecast([]))

    def test_needs_an_actual_column(self):
        rows = [['شرح', 'برآورد دوره 12 ماهه منتهی به 1406/06/31'], ['مبلغ فروش', '10']]
        self.assertIsNone(extract_forecast(rows))


class SnapshotForecastTests(TestCase):
    def make(self, rows, both_scopes=True):
        l = mk_letter()
        for cons in ((True, False) if both_scopes else (False,)):
            add(l, "income", cons, INC)
            add(l, "balance", cons, BAL)
        StatementTable.objects.create(letter=l, order=99, kind="other", rows=rows)
        compute_snapshots(l)
        return FinancialSnapshot.objects.get(is_consolidated=False)

    def test_annual_forecast_only_on_standalone_snapshot(self):
        stand = self.make(FORECAST_ROWS)
        cons = FinancialSnapshot.objects.get(is_consolidated=True)
        self.assertEqual((stand.forecast_period_end_jalali, stand.forecast_months), ("1406/06/31", 12))
        self.assertEqual(stand.forecast_revenue, Decimal(1129574265))
        self.assertEqual(stand.forecast_full_year_revenue, Decimal(1129574265))
        self.assertEqual(stand.forecast_cogs, Decimal(-573467016))
        self.assertAlmostEqual(float(stand.forecast_gross_margin), 0.4923, places=3)
        self.assertAlmostEqual(float(stand.forecast_revenue_growth), 0.3029, places=3)
        self.assertEqual(cons.forecast_period_end_jalali, "")
        self.assertIsNone(cons.forecast_revenue)

    def test_interim_letter_growth_uses_full_year_forecast_and_last_full_year(self):
        s = self.make(SIX_MONTH_ROWS)
        self.assertEqual(s.forecast_months, 6)
        self.assertEqual(s.forecast_revenue, Decimal(283441356))
        self.assertEqual(s.forecast_full_year_revenue, Decimal(420135398))
        self.assertAlmostEqual(float(s.forecast_revenue_growth), 420135398 / 165758321 - 1, places=3)

    def test_no_forecast_table_leaves_fields_empty(self):
        l = mk_letter()
        add(l, "income", False, INC)
        compute_snapshots(l)
        s = FinancialSnapshot.objects.get()
        self.assertIsNone(s.forecast_revenue)
        self.assertIsNone(s.forecast_months)
        self.assertEqual(s.forecast_period_end_jalali, "")
